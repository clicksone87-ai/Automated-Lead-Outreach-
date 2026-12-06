"""Groq (OpenAI-compatible chat API) as the LLM fallback for text work.

Used for scoring and drafting when Gemini's daily cap is used up or Gemini is unavailable.
Logos and vision stay on Gemini. Same contract as the other LLM adapters: untrusted content
wrapped, JSON output validated by Pydantic (one repair attempt), usage counted before each call.

Groq's free plan limits tokens per minute (8,000) far below what parallel leads ask for, so
requests are spaced by the limit Groq reports, a short "try again" is waited out, and a
refused request is not counted against the daily cap.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any, ClassVar, TypeVar

import httpx
from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.llm import LLMOutputError, LLMRequest, build_messages
from app.orchestrator import quota
from app.orchestrator.errors import TransientAgentError
from app.orchestrator.quota import FreeQuotaExceededError

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
# Used when GROQ_MODEL is empty: a production model on the free plan with JSON output support.
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
# The longest a lead waits for its turn; beyond that it is deferred and retried later, so a
# pipeline step never runs out of time while queueing.
MAX_WAIT_S = 90.0
MAX_RATE_RETRIES = 2


class GroqUnavailableError(TransientAgentError):
    pass


class _TokenPacer:
    """Gives each request its turn so the per-minute token limit is not exceeded. The limit
    comes from Groq's own response headers; until one is seen, nothing is delayed."""

    def __init__(self, clock: Callable[[], float], sleep: Callable[[float], Awaitable[Any]]):
        self._clock, self._sleep = clock, sleep
        self._next = 0.0
        self.tokens_per_minute = 0

    async def turn(self, tokens: int) -> None:
        now = self._clock()
        start = max(now, self._next)
        if start - now > MAX_WAIT_S:
            raise GroqUnavailableError("groq rate limited: queue full, retrying later")
        if self.tokens_per_minute:
            self._next = start + tokens * 60.0 / self.tokens_per_minute
        if start > now:
            await self._sleep(start - now)

    def pause(self, seconds: float) -> None:
        self._next = max(self._next, self._clock() + seconds)

    def learn(self, headers: httpx.Headers) -> None:
        limit = headers.get("x-ratelimit-limit-tokens", "")
        if limit.isdigit():
            self.tokens_per_minute = int(limit)


def _retry_after(headers: httpx.Headers) -> float:
    try:
        return max(0.0, float(headers.get("retry-after", "")))
    except ValueError:
        return MAX_WAIT_S + 1  # unknown: let the lead be retried later


class GroqLLM:
    name: ClassVar[str] = "groq"
    is_mock: ClassVar[bool] = False

    def __init__(
        self, api_key: str, model: str = "", client: httpx.AsyncClient | None = None,
        *, clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ):  # fmt: skip
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self.model = model or DEFAULT_GROQ_MODEL
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(90, connect=15))
        self._pacer = _TokenPacer(clock, sleep)

    async def _post(
        self, session: AsyncSession, body: dict[str, Any], request: LLMRequest, label: str
    ) -> httpx.Response:
        """One accepted request: waits its turn, counts it, and gives the count back when
        Groq refuses it."""
        # About four characters a token, plus the room reserved for the answer.
        tokens = len(json.dumps(body["messages"])) // 4 + int(body["max_completion_tokens"])
        for attempt in range(MAX_RATE_RETRIES + 1):
            await self._pacer.turn(tokens)
            counted = await quota.consume(session, "groq", agent=request.agent,
                                          lead_id=request.lead_id, description=label)  # fmt: skip
            resp = await self._client.post(ENDPOINT, json=body, headers=self._headers)
            self._pacer.learn(resp.headers)
            if resp.status_code != 429 and resp.status_code < 500:
                return resp
            await quota.refund(counted)
            if resp.status_code >= 500:
                raise GroqUnavailableError(f"groq HTTP {resp.status_code}")
            wait = _retry_after(resp.headers)
            self._pacer.pause(min(wait, MAX_WAIT_S))
            if wait > MAX_WAIT_S or attempt == MAX_RATE_RETRIES:
                break
        raise GroqUnavailableError("groq rate limited")

    async def structured(self, session: AsyncSession, request: LLMRequest, schema: type[T]) -> T:
        if request.images:
            raise LLMOutputError("groq fallback handles text requests only")
        messages = build_messages(request, schema)
        last: Exception | None = None
        for _attempt in range(2):
            body: dict[str, Any] = {
                "model": self.model,
                "messages": messages,
                "response_format": {"type": "json_object"},
                "temperature": 0.2,
                # reasoning models spend part of this budget before the answer
                "max_completion_tokens": max(request.max_output_tokens, 2048),
            }
            resp = await self._post(session, body, request, f"{self.model} {schema.__name__}")
            if resp.status_code >= 400:
                raise LLMOutputError(f"groq HTTP {resp.status_code}: {resp.text[:200]}")
            raw = str(resp.json()["choices"][0]["message"].get("content") or "")
            try:
                return schema.model_validate_json(raw)
            except ValidationError as exc:
                last = exc
                messages = [*messages, {"role": "assistant", "content": raw},
                            {"role": "user", "content": f"Invalid output: {exc.errors()[:5]}. "
                             "Return corrected JSON only."}]  # fmt: skip
        raise LLMOutputError(f"invalid structured output for {schema.__name__}: {last}")


class FallbackLLM:
    """Use configured free text providers in order when Gemini is exhausted or unavailable.

    Logo and vision requests never leave the primary.
    """

    is_mock: ClassVar[bool] = False

    def __init__(self, primary: Any, *fallbacks: Any) -> None:
        self.primary = primary
        self.fallbacks = fallbacks
        self.fallback = fallbacks[0] if fallbacks else None
        self.name = "+".join([primary.name, *(x.name for x in fallbacks)])

    async def structured(self, session: AsyncSession, request: LLMRequest, schema: type[T]) -> T:
        try:
            result: T = await self.primary.structured(session, request, schema)
            return result
        except (FreeQuotaExceededError, TransientAgentError) as exc:
            if request.kind != "text" or request.images:
                raise
            await quota.record_provider_error(self.primary.name, f"{type(exc).__name__}: {exc}")
            last: Exception = exc
            for provider in self.fallbacks:
                logger.info("LLM fallback to %s for %s: %s", provider.name, request.agent, last)
                try:
                    return await provider.structured(session, request, schema)
                except (FreeQuotaExceededError, TransientAgentError, LLMOutputError) as fallback_exc:
                    last = fallback_exc
                    await quota.record_provider_error(
                        provider.name, f"{type(fallback_exc).__name__}: {fallback_exc}"
                    )
            raise last
