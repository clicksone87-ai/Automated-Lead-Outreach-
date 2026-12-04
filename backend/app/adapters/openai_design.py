"""OpenAI as the backup design model (Chat Completions): same contract and budget handling as
the Claude designer."""

from __future__ import annotations

import base64
import json
import logging
from typing import Any, ClassVar, TypeVar

import openai
from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.claude import DesignUnavailableError
from app.adapters.llm import FALLBACK_PRICE, LLMOutputError, LLMRequest, build_messages
from app.orchestrator import budget
from app.services.runtime_settings import ModelPrice

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

# OpenAI list prices (USD per 1M tokens) — verify on openai.com/api/pricing; Settings → model
# prices overrides them. Unknown models are charged at the conservative fallback.
PRICES = {"gpt-5": ModelPrice(input_per_mtok=1.25, output_per_mtok=10.0)}
STRUCTURED_MAX_TOKENS = 16_000
PAGE_MAX_TOKENS = 48_000


def _cost(price: ModelPrice, in_tokens: float, out_tokens: float) -> float:
    return (in_tokens * price.input_per_mtok + out_tokens * price.output_per_mtok) / 1_000_000


def _prompt_chars(messages: list[dict[str, Any]]) -> int:
    """Prompt size for the cost estimate; an image counts as about 1,600 tokens, not its base64."""
    total = 0
    for m in messages:
        content = m.get("content")
        if isinstance(content, str):
            total += len(content)
            continue
        for part in content or []:
            total += 4_800 if part.get("type") == "image_url" else len(json.dumps(part))
    return total


def _user(request: LLMRequest) -> Any:
    """The user turn: the reference images (our own past work) and the task."""
    task = request.task.strip()
    if not request.images:
        return task
    parts: list[dict[str, Any]] = [{"type": "text", "text": task}]
    for img in request.images:
        mime = "image/png" if img[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
        url = f"data:{mime};base64,{base64.b64encode(img).decode()}"
        parts.append({"type": "image_url", "image_url": {"url": url}})
    return parts


class OpenAIDesigner:
    name: ClassVar[str] = "openai"
    is_mock: ClassVar[bool] = False
    page_tokens: ClassVar[int] = PAGE_MAX_TOKENS

    def __init__(
        self, api_key: str, model: str, *, prices: dict[str, ModelPrice] | None = None,
        client: Any = None, base_url: str | None = None,
    ) -> None:  # fmt: skip
        self.model = model
        self._prices = prices or {}
        self._client = client or openai.AsyncOpenAI(
            api_key=api_key, base_url=base_url, max_retries=2, timeout=600
        )

    def _price(self) -> ModelPrice:
        return self._prices.get(self.model) or PRICES.get(self.model) or FALLBACK_PRICE

    async def _complete(
        self, session: AsyncSession, request: LLMRequest, messages: list[dict[str, Any]],
        *, max_tokens: int, json_mode: bool,
    ) -> str:  # fmt: skip
        estimate = _cost(self._price(), _prompt_chars(messages) / 3.0, max_tokens)
        reserved = await budget.charge(
            session, provider=self.name, agent=request.agent, amount_usd=round(estimate, 6),
            lead_id=request.lead_id, description=f"{self.model} {request.kind}",
        )  # fmt: skip
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_completion_tokens": max_tokens,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        try:
            resp = await self._client.chat.completions.create(**body)
        except openai.APIStatusError as exc:
            await budget.settle(session, reserved, 0.0)
            raise DesignUnavailableError(
                f"openai HTTP {exc.status_code}: {str(exc)[:200]}"
            ) from exc
        except openai.APIConnectionError as exc:
            await budget.settle(session, reserved, 0.0)
            raise DesignUnavailableError(f"openai unreachable: {exc}") from exc
        usage = resp.usage
        actual = _cost(self._price(), usage.prompt_tokens, usage.completion_tokens) if usage else 0
        await budget.settle(session, reserved, round(actual, 6))
        choice = resp.choices[0]
        if choice.finish_reason == "length":
            raise LLMOutputError("openai ran out of output tokens")
        text = str(choice.message.content or "")
        if not text.strip():
            raise LLMOutputError("openai returned no text")
        return text

    async def structured(self, session: AsyncSession, request: LLMRequest, schema: type[T]) -> T:
        messages = build_messages(request, schema)
        last: Exception | None = None
        for _attempt in range(2):
            raw = await self._complete(
                session, request, messages,
                max_tokens=max(request.max_output_tokens, STRUCTURED_MAX_TOKENS), json_mode=True,
            )  # fmt: skip
            try:
                return schema.model_validate_json(raw)
            except ValidationError as exc:
                last = exc
                messages = [*messages, {"role": "assistant", "content": raw},
                            {"role": "user", "content": f"Invalid output: {exc.errors()[:5]}. "
                             "Return corrected JSON only."}]  # fmt: skip
        raise LLMOutputError(f"invalid structured output for {schema.__name__}: {last}")

    async def write(self, session: AsyncSession, request: LLMRequest) -> str:
        system = request.system.strip()
        messages: list[dict[str, Any]] = [
            *([{"role": "system", "content": system}] if system else []),
            {"role": "user", "content": _user(request)},
        ]
        return await self._complete(
            session, request, messages,
            max_tokens=self.page_tokens, json_mode=False,
        )  # fmt: skip


OPENROUTER_BASE = "https://openrouter.ai/api/v1"


class OpenRouterDesigner(OpenAIDesigner):
    """OpenRouter's free models through its OpenAI-compatible API: no cost, so the zero budget
    never blocks it; free models have smaller output limits than the paid designers."""

    name: ClassVar[str] = "openrouter"
    page_tokens: ClassVar[int] = 16_000

    def __init__(self, api_key: str, model: str, *, client: Any = None) -> None:
        free = ModelPrice(input_per_mtok=0.0, output_per_mtok=0.0)
        super().__init__(api_key, model, prices={model: free}, client=client,
                         base_url=OPENROUTER_BASE)  # fmt: skip
