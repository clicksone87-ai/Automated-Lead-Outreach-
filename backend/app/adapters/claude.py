"""Claude (Anthropic Messages API) as the design model: logo concepts as SVG and the AI-designed
website page. Paid: every call reserves its worst-case cost against the budget caps first and
is settled to the real usage afterwards.
"""

from __future__ import annotations

import base64
import json
import logging
from typing import Any, ClassVar, Literal, TypeVar, cast

import anthropic
from anthropic.types.beta import BetaMessageParam, BetaOutputConfigParam
from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.llm import LLMOutputError, LLMRequest
from app.orchestrator import budget
from app.orchestrator.errors import TransientAgentError
from app.policy.untrusted import wrap
from app.services.runtime_settings import ModelPrice

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)
Effort = Literal["low", "medium", "high", "xhigh", "max"]

# Anthropic's list prices (USD per 1M tokens), used unless Settings → model prices sets one.
PRICES = {
    "claude-opus-5-5": ModelPrice(input_per_mtok=4.0, output_per_mtok=20.0),
    "claude-sonnet-5-5": ModelPrice(input_per_mtok=2.0, output_per_mtok=10.0),
    "claude-haiku-5-5": ModelPrice(input_per_mtok=0.10, output_per_mtok=0.50),
}
CONSERVATIVE = ModelPrice(input_per_mtok=10.0, output_per_mtok=50.0)
STRUCTURED_MAX_TOKENS = 16_000
PAGE_MAX_TOKENS = 48_000


class DesignUnavailableError(TransientAgentError):
    pass


def _cost(price: ModelPrice, in_tokens: float, out_tokens: float) -> float:
    return (in_tokens * price.input_per_mtok + out_tokens * price.output_per_mtok) / 1_000_000


def _prompt(request: LLMRequest) -> tuple[str, str]:
    wrapped = wrap(request.untrusted) if request.untrusted else None
    system = "\n\n".join(p for p in (request.system.strip(), wrapped.rules if wrapped else "") if p)
    task = request.task.strip() + (f"\n\nDATA:\n{wrapped.blocks}" if wrapped else "")
    return system, task


def _content(request: LLMRequest, task: str) -> Any:
    """The user turn: the reference images (our own past work) first, then the task."""
    if not request.images:
        return task
    blocks: list[dict[str, Any]] = [
        {"type": "image", "source": {
            "type": "base64",
            "media_type": "image/png" if img[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg",
            "data": base64.b64encode(img).decode(),
        }}
        for img in request.images
    ]  # fmt: skip
    return [*blocks, {"type": "text", "text": task}]


class ClaudeDesigner:
    name: ClassVar[str] = "claude"
    is_mock: ClassVar[bool] = False

    def __init__(
        self, api_key: str, model: str, *, effort: str = "medium",
        prices: dict[str, ModelPrice] | None = None, client: Any = None,
    ) -> None:  # fmt: skip
        self.model = model
        self._effort = effort
        self._prices = prices or {}
        self._client = client or anthropic.AsyncAnthropic(api_key=api_key, max_retries=2)

    def _price(self) -> ModelPrice:
        return self._prices.get(self.model) or PRICES.get(self.model) or CONSERVATIVE

    async def _reserve(
        self, session: AsyncSession, request: LLMRequest, prompt_chars: int, max_tokens: int
    ) -> Any:
        estimate = _cost(self._price(), prompt_chars / 3.0, max_tokens)
        return await budget.charge(
            session, provider="anthropic", agent=request.agent, amount_usd=round(estimate, 6),
            lead_id=request.lead_id, description=f"{self.model} {request.kind}",
        )  # fmt: skip

    async def _settle(self, session: AsyncSession, reserved: Any, usage: Any) -> None:
        actual = (
            _cost(self._price(), usage.input_tokens, usage.output_tokens)
            if usage is not None
            else 0
        )
        await budget.settle(session, reserved, round(actual, 6))

    async def _create(self, session: AsyncSession, request: LLMRequest, *, system: str,
                      messages: list[BetaMessageParam], max_tokens: int) -> Any:  # fmt: skip
        # An image costs about 1,600 input tokens whatever its base64 length (~4,800 chars here).
        text = [m for m in messages if isinstance(m.get("content"), str)]
        chars = len(system) + len(json.dumps(text)) + sum(
            4_800 if b.get("type") == "image" else len(str(b.get("text", "")))
            for m in messages if isinstance(m.get("content"), list)
            for b in m["content"] if isinstance(b, dict)
        )  # fmt: skip
        reserved = await self._reserve(session, request, chars, max_tokens)
        config: BetaOutputConfigParam = {"effort": cast(Effort, self._effort)}
        try:
            # A request declined by the model's safety checks is re-run on the fallback model
            # Anthropic picks for that kind of decline, inside the same call.
            async with self._client.beta.messages.stream(
                model=self.model,
                max_tokens=max_tokens,
                system=system,
                messages=messages,
                output_config=config,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            ) as stream:
                message = await stream.get_final_message()
        except anthropic.APIStatusError as exc:
            await self._settle(session, reserved, None)
            if exc.status_code in (401, 403):
                raise DesignUnavailableError(
                    f"claude rejected the API key ({exc.status_code})"
                ) from exc
            raise DesignUnavailableError(
                f"claude HTTP {exc.status_code}: {str(exc)[:200]}"
            ) from exc
        except anthropic.APIConnectionError as exc:
            await self._settle(session, reserved, None)
            raise DesignUnavailableError(f"claude unreachable: {exc}") from exc
        await self._settle(session, reserved, message.usage)
        if message.stop_reason == "refusal":
            raise LLMOutputError("claude declined the request")
        if message.stop_reason == "max_tokens":
            raise LLMOutputError("claude ran out of output tokens")
        return message

    @staticmethod
    def _text(message: Any) -> str:
        return "".join(b.text for b in message.content if getattr(b, "type", "") == "text")

    async def structured(self, session: AsyncSession, request: LLMRequest, schema: type[T]) -> T:
        system, task = _prompt(request)
        system += (
            "\n\nReturn a single JSON object matching this JSON Schema, with no other text:\n"
            + json.dumps(schema.model_json_schema(), separators=(",", ":"))
        )
        messages: list[BetaMessageParam] = [{"role": "user", "content": _content(request, task)}]
        last: Exception | None = None
        for _attempt in range(2):
            message = await self._create(
                session, request, system=system, messages=messages,
                max_tokens=max(request.max_output_tokens, STRUCTURED_MAX_TOKENS),
            )  # fmt: skip
            raw = self._text(message).strip()
            raw = raw.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
            try:
                return schema.model_validate_json(raw)
            except ValidationError as exc:
                last = exc
                messages = [*messages, {"role": "assistant", "content": raw or "{}"},
                            {"role": "user", "content": f"Invalid output: {exc.errors()[:5]}. "
                             "Return corrected JSON only."}]  # fmt: skip
        raise LLMOutputError(f"invalid structured output for {schema.__name__}: {last}")

    async def write(self, session: AsyncSession, request: LLMRequest) -> str:
        """Free-form text (the website page as HTML)."""
        system, task = _prompt(request)
        message = await self._create(
            session, request, system=system,
            messages=[{"role": "user", "content": _content(request, task)}],
            max_tokens=max(request.max_output_tokens, PAGE_MAX_TOKENS),
        )  # fmt: skip
        text = self._text(message)
        if not text.strip():
            raise LLMOutputError("claude returned no text")
        return text
