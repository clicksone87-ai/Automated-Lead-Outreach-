"""Gemini adapter: the default LLM for text, structured output and vision.

Same contract as the OpenAI adapter (validated structured output, wrapped untrusted input, no
tools). Requests are counted against the free-tier quota before they are sent, rate limited
client-side, retried on 429 using RetryInfo, and fall back to the next model on 503 or timeout.
"""

from __future__ import annotations

import asyncio
import base64
import copy
import json
import logging
import re
import time
from dataclasses import replace
from datetime import date, datetime
from typing import Any, ClassVar, TypeVar
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.claude import DesignUnavailableError
from app.adapters.llm import LLMOutputError, LLMRequest
from app.orchestrator import quota
from app.orchestrator.budget import BudgetExceededError
from app.orchestrator.errors import TransientAgentError
from app.orchestrator.quota import FreeQuotaExceededError
from app.policy.untrusted import wrap

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)
BASE = "https://generativelanguage.googleapis.com/v1beta"
MAX_RETRY_WAIT_S = 65.0
REQUEST_DEADLINE_S = 90.0
LOGO_DEADLINE_S = 240.0  # an SVG logo concept takes the larger model one to two minutes
PAGE_DEADLINE_S = 360.0  # a whole website page is several thousand tokens
PAGE_MAX_TOKENS = 60_000
DEADLINES = {"logo": LOGO_DEADLINE_S, "page": PAGE_DEADLINE_S}


class GeminiUnavailableError(TransientAgentError):
    """All configured models failed with transient errors (503 / timeouts). Transient: the
    orchestrator records the run as retrying and the worker retries it with backoff."""


def inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """Pydantic JSON Schema → self-contained schema (no $ref/$defs) for responseJsonSchema."""
    defs = schema.get("$defs", {})

    def resolve(node: Any, depth: int = 0) -> Any:
        if depth > 20:
            return {}
        if isinstance(node, dict):
            if "$ref" in node:
                name = node["$ref"].split("/")[-1]
                merged = {
                    **copy.deepcopy(defs.get(name, {})),
                    **{k: v for k, v in node.items() if k != "$ref"},
                }
                return resolve(merged, depth + 1)
            return {k: resolve(v, depth + 1) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [resolve(v, depth + 1) for v in node]
        return node

    out: dict[str, Any] = resolve(schema)
    return out


def _retry_delay(err: dict[str, Any]) -> float | None:
    for d in err.get("details", []) or []:
        if str(d.get("@type", "")).endswith("RetryInfo"):
            m = re.match(r"([\d.]+)s", str(d.get("retryDelay", "")))
            if m:
                return float(m.group(1))
    return None


def _daily_limit(err: dict[str, Any]) -> float | None:
    """quotaValue of a per-day violation in a 429 (the model's real free daily limit)."""
    for d in err.get("details", []) or []:
        for v in d.get("violations", []) or []:
            qid = str(v.get("quotaId", "")) + str(v.get("quotaMetric", ""))
            if ("PerDay" in qid or "per_day" in qid.lower()) and v.get("quotaValue") is not None:
                try:
                    return float(v["quotaValue"])
                except (TypeError, ValueError):
                    return None
    return None


class GeminiModelExhaustedError(GeminiUnavailableError):
    """One model's own daily limit is used up; the next model may still answer."""


PACIFIC = ZoneInfo("America/Los_Angeles")  # Google's free daily limits reset at its midnight


def _bad_key(err: dict[str, Any]) -> bool:
    """Google rejected the key itself (invalid, expired or the API disabled for it)."""
    text = f"{err.get('status', '')} {err.get('message', '')}".lower()
    reasons = {str(d.get("reason", "")) for d in err.get("details", []) or []}
    # A model the account may not use is also PERMISSION_DENIED: that is not the key's fault.
    return (
        bool(reasons & {"API_KEY_INVALID", "API_KEY_SERVICE_BLOCKED", "SERVICE_DISABLED"})
        or ("api key" in text and ("invalid" in text or "expired" in text or "not valid" in text))
        # seen live: a key whose whole project has no free tier ("... not available for this
        # project"); the other keys still work
        or "not available for this project" in text
    )


def _is_daily_quota(err: dict[str, Any]) -> bool:
    for d in err.get("details", []) or []:
        for v in d.get("violations", []) or []:
            qid = str(v.get("quotaId", "")) + str(v.get("quotaMetric", ""))
            if "PerDay" in qid or "per_day" in qid.lower():
                return True
    return False


class _RateLimiter:
    """Process-wide minimum spacing between requests (free tier RPM)."""

    def __init__(self, rpm: int) -> None:
        self._interval = 60.0 / max(1, rpm)
        self._lock = asyncio.Lock()
        self._last = 0.0

    async def wait(self) -> None:
        async with self._lock:
            delay = self._last + self._interval - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            self._last = time.monotonic()


class GeminiLLM:
    name: ClassVar[str] = "gemini"
    is_mock: ClassVar[bool] = False

    def __init__(
        self,
        api_key: str,
        *,
        text_model: str,
        vision_model: str,
        logo_model: str,
        fallback_models: list[str],
        rpm: int = 10,
        client: httpx.AsyncClient | None = None,
        sleep: Any = asyncio.sleep,
        extra_keys: list[str] | None = None,
    ) -> None:
        # The main key first, then the owner's extra keys (GEMINI_API_KEYS): when Google says a
        # key's daily limit for a model is used up, the same request goes out with the next key.
        self._keys = list(dict.fromkeys(k for k in [api_key, *(extra_keys or [])] if k))
        self._spent: dict[tuple[int, str], date] = {}  # (key, model) -> Pacific day used up
        self._bad: set[int] = set()  # keys Google rejected (invalid or disabled)
        self._models = {
            "text": text_model,
            "vision": vision_model or text_model,
            "logo": logo_model or text_model,
            "page": logo_model or text_model,  # design work goes to the stronger model
        }
        self._fallbacks = fallback_models
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(120, connect=15))
        self._limiter = _RateLimiter(rpm)
        self._sleep = sleep

    # ── request building ─────────────────────────────────────────────────

    @staticmethod
    def build_body(
        request: LLMRequest, schema: type[BaseModel], *, with_schema: bool = True
    ) -> dict[str, Any]:
        wrapped = wrap(request.untrusted) if request.untrusted else None
        system_parts = [request.system.strip()] if request.system else []
        if wrapped:
            system_parts.append(wrapped.rules)
        json_schema = schema.model_json_schema()
        if not with_schema:
            system_parts.append(
                "Return a single JSON object matching this JSON Schema:\n"
                + json.dumps(json_schema, separators=(",", ":"))
            )
        user_text = request.task.strip()
        if wrapped:
            user_text += "\n\nDATA:\n" + wrapped.blocks
        parts: list[dict[str, Any]] = [{"text": user_text}]
        for img in request.images:
            mime = "image/png" if img[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
            parts.append(
                {"inline_data": {"mime_type": mime, "data": base64.b64encode(img).decode()}}
            )
        gen: dict[str, Any] = {
            "responseMimeType": "application/json",
            "maxOutputTokens": max(request.max_output_tokens, 256),
            "temperature": 0.9 if request.kind == "logo" else 0.2,
        }
        if with_schema:
            gen["responseJsonSchema"] = inline_refs(json_schema)
        body: dict[str, Any] = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": gen,
        }
        if system_parts:
            body["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
        return body

    @staticmethod
    def extract_text(payload: dict[str, Any]) -> str:
        cands = payload.get("candidates") or []
        if not cands:
            reason = (payload.get("promptFeedback") or {}).get("blockReason", "no candidates")
            raise LLMOutputError(f"gemini returned no candidates ({reason})")
        cand = cands[0]
        parts = (cand.get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        if not text.strip():
            raise LLMOutputError(f"gemini empty output (finishReason={cand.get('finishReason')})")
        return text

    # ── transport ────────────────────────────────────────────────────────

    def _key_for(self, model: str) -> int | None:
        """The first key that still has `model` today (Google's day ends at Pacific midnight)."""
        today = datetime.now(PACIFIC).date()
        return next(
            (i for i in range(len(self._keys))
             if i not in self._bad and self._spent.get((i, model)) != today),
            None,
        )  # fmt: skip

    async def _used_up(self, idx: int, model: str, err: dict[str, Any]) -> None:
        """Key `idx` has used `model` up today: the next key takes over, or, when none is left,
        the model is recorded as used up (shared with the other workers) and skipped."""
        self._spent[(idx, model)] = datetime.now(PACIFIC).date()
        if self._key_for(model) is not None:
            logger.info("gemini key %d of %d used up %s today; next key", idx + 1,
                        len(self._keys), model)  # fmt: skip
            return
        limit = _daily_limit(err)
        await quota.save_balance(
            f"gemini:{model}", remaining=0, limit=limit, unit="requests", period="day_pacific",
            note="learned from Google's 429", raw={"error": err},
        )  # fmt: skip
        raise GeminiModelExhaustedError(f"{model}: daily limit {limit or '?'} reached")

    async def _post(
        self, session: AsyncSession, model: str, body: dict[str, Any], request: LLMRequest
    ) -> dict[str, Any]:
        """One logical call to `model`, retrying 429s (server RetryInfo) and brief 503s
        within the free tier. Raises on failure."""
        overloaded = 0
        attempt = 0
        while attempt < 5:
            idx = self._key_for(model)
            if idx is None:
                raise GeminiModelExhaustedError(f"{model}: every key's daily limit is used up")
            counted = await quota.consume(
                session,
                "gemini",
                agent=request.agent,
                scope=quota.gemini_scope(request.agent, request.lane),
                lead_id=request.lead_id,
                description=f"{model} {request.kind}",
            )
            await self._limiter.wait()
            # httpx limits each phase (connect, each read), not the whole call: a response
            # that trickles in or a stalled connection could otherwise hold a lead forever.
            deadline = DEADLINES.get(request.kind, REQUEST_DEADLINE_S)
            try:
                resp = await asyncio.wait_for(
                    self._client.post(
                        f"{BASE}/models/{model}:generateContent",
                        headers={"x-goog-api-key": self._keys[idx]},
                        json=body,
                        # the whole answer arrives at once: no read may time out before it
                        timeout=httpx.Timeout(deadline, connect=15),
                    ),
                    timeout=deadline,
                )
            except TimeoutError as exc:
                raise GeminiUnavailableError(
                    f"{model}: no response within {deadline:.0f}s"
                ) from exc
            if resp.status_code == 200:
                data: dict[str, Any] = resp.json()
                return data
            try:
                err = resp.json().get("error", {})
            except ValueError:
                err = {"message": resp.text[:300]}
            if resp.status_code in (400, 401, 403, 429, 500, 502, 503, 504):
                await quota.refund(counted)  # refused: Google did not count it either
            if resp.status_code in (400, 401, 403) and _bad_key(err):
                self._bad.add(idx)  # this key is invalid or disabled: never used again
                logger.warning("gemini key %d of %d rejected: %s", idx + 1, len(self._keys),
                               str(err.get("message", ""))[:120])  # fmt: skip
                continue
            if resp.status_code == 429:
                if _is_daily_quota(err):
                    await self._used_up(idx, model, err)  # raises when no key is left
                    continue
                wait = min(_retry_delay(err) or 2.0 * (2**attempt), MAX_RETRY_WAIT_S)
                logger.info(
                    "gemini 429 on %s, waiting %.0fs (attempt %d)", model, wait, attempt + 1
                )
                await self._sleep(wait)
                attempt += 1
                continue
            if resp.status_code == 400 and "responseJsonSchema" in body.get("generationConfig", {}):
                raise _SchemaRejectedError(str(err.get("message", ""))[:300])
            if resp.status_code in (500, 502, 503, 504):
                overloaded += 1
                if overloaded <= 2:  # "high demand" spikes are usually short
                    await self._sleep(2.0 if overloaded == 1 else 6.0)
                    attempt += 1
                    continue
                raise GeminiUnavailableError(f"{model}: {resp.status_code} {err.get('status')}")
            raise LLMOutputError(
                f"gemini {model} HTTP {resp.status_code}: {str(err.get('message', ''))[:300]}"
            )
        raise GeminiUnavailableError(f"{model}: still rate limited after retries")

    async def _generate(
        self,
        session: AsyncSession,
        request: LLMRequest,
        schema: type[BaseModel] | None,
        body: dict[str, Any],
        skip: frozenset[str] = frozenset(),
    ) -> dict[str, Any]:
        """The first model that answers; the answer carries the model's name in "_model"."""
        # Primary model for this kind, configured fallbacks, then the fast text model last.
        models = [self._models[request.kind], *self._fallbacks, self._models["text"]]
        seen: list[str] = list(skip)
        last: Exception | None = None
        exhausted = 0
        for model in models:
            if model in seen:
                continue
            seen.append(model)
            if await quota.model_exhausted(model):
                exhausted += 1
                continue
            try:
                data = await self._post(session, model, body, request)
            except _SchemaRejectedError:
                # Older/other models may reject the JSON-Schema field: put the schema in the prompt.
                assert schema is not None  # only structured bodies carry a schema
                body = self.build_body(request, schema, with_schema=False)
                data = await self._post(session, model, body, request)
            except (GeminiUnavailableError, httpx.TimeoutException, httpx.TransportError) as exc:
                logger.warning("gemini %s unavailable (%s); trying next model", model, exc)
                exhausted += isinstance(exc, GeminiModelExhaustedError)
                last = exc
                continue
            return {**data, "_model": model}
        if exhausted == len(seen) - len(skip):
            # Every model is at Google's own daily limit: the LLM fallback (Groq) takes text.
            raise FreeQuotaExceededError("gemini:daily(server)", 0, 0, 1)
        raise GeminiUnavailableError(f"all Gemini models failed: {last}")

    async def structured(self, session: AsyncSession, request: LLMRequest, schema: type[T]) -> T:
        body = self.build_body(request, schema)
        # Deterministic calls are cached (saves free-tier quota on re-runs); creative logo
        # concepts never are. Untrusted blocks use random delimiters, so the key is built
        # from the stable parts of the request.
        cache_key = None
        if request.kind != "logo":
            from app.services import cache  # noqa: PLC0415

            cache_key = cache.make_key(
                "gemini",
                {"models": self._models[request.kind], "schema": schema.__name__, "system": request.system,
                 "task": request.task, "untrusted": request.untrusted, "images": [len(i) for i in request.images]},
            )  # fmt: skip
            hit = await cache.get(session, cache_key)
            if hit is not None:
                try:
                    return schema.model_validate(hit)
                except ValidationError:
                    pass
        last_error: Exception | None = None
        for _attempt in range(2):
            payload = await self._generate(session, request, schema, body)
            raw = self.extract_text(payload)
            try:
                result = schema.model_validate_json(_strip_fences(raw))
            except ValidationError as exc:
                last_error = exc
                body = copy.deepcopy(body)
                body["contents"] += [
                    {"role": "model", "parts": [{"text": raw[:20_000]}]},
                    {
                        "role": "user",
                        "parts": [
                            {
                                "text": f"Invalid output: {exc.errors()[:5]}. "
                                "Return corrected JSON only."
                            }
                        ],
                    },
                ]
                continue
            if cache_key is not None:
                from datetime import timedelta  # noqa: PLC0415

                from app.services import cache  # noqa: PLC0415

                await cache.put(
                    session,
                    cache_key,
                    "gemini",
                    result.model_dump(mode="json"),
                    ttl=timedelta(days=14),
                )
            return result
        raise LLMOutputError(f"invalid structured output for {schema.__name__}: {last_error}")

    async def write(self, session: AsyncSession, request: LLMRequest) -> str:
        """Free-form text (the website page as HTML), never cached: each design is new."""
        wrapped = wrap(request.untrusted) if request.untrusted else None
        system = "\n\n".join(
            p for p in (request.system.strip(), wrapped.rules if wrapped else "") if p
        )
        task = request.task.strip() + (f"\n\nDATA:\n{wrapped.blocks}" if wrapped else "")
        parts: list[dict[str, Any]] = [{"text": task}]
        for img in request.images:  # design references from our own past work
            mime = "image/png" if img[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
            parts.append(
                {"inline_data": {"mime_type": mime, "data": base64.b64encode(img).decode()}}
            )
        body: dict[str, Any] = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "responseMimeType": "text/plain",
                "maxOutputTokens": min(max(request.max_output_tokens, 256), PAGE_MAX_TOKENS),
                "temperature": 0.8,
                # Long thinking before a whole page ran past six minutes in a live test; with
                # low thinking a page took under a minute.
                "thinkingConfig": {"thinkingLevel": "low"},
            },
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        tried: set[str] = set()
        last: LLMOutputError | None = None
        for _attempt in range(3):
            # A model that returns nothing (it happens on the free tier) or runs out of room
            # is skipped and the next one designs the page.
            payload = await self._generate(session, request, None, body, frozenset(tried))
            tried.add(str(payload.get("_model", "")))
            cand = (payload.get("candidates") or [{}])[0]
            try:
                if cand.get("finishReason") == "MAX_TOKENS":
                    raise LLMOutputError("gemini ran out of output tokens")
                return self.extract_text(payload)
            except LLMOutputError as exc:
                logger.warning("gemini %s gave no usable page: %s", payload.get("_model"), exc)
                last = exc
        raise last or LLMOutputError("gemini gave no usable page")


class GeminiDesigner:
    """Gemini as the free design model (logo concepts and the website page). Its limits come
    from the free daily quota: when that is used up the next designer, or the in-house logos
    and the templates, take over."""

    name: ClassVar[str] = "gemini"
    is_mock: ClassVar[bool] = False

    def __init__(self, llm: GeminiLLM) -> None:
        self._llm = llm

    async def structured(self, session: AsyncSession, request: LLMRequest, schema: type[T]) -> T:
        try:
            return await self._llm.structured(session, request, schema)
        except (TransientAgentError, BudgetExceededError) as exc:
            raise DesignUnavailableError(f"gemini: {exc}") from exc

    async def write(self, session: AsyncSession, request: LLMRequest) -> str:
        try:
            return await self._llm.write(session, replace(request, kind="page"))
        except (TransientAgentError, BudgetExceededError, httpx.HTTPError) as exc:
            raise DesignUnavailableError(f"gemini: {exc}") from exc


class _SchemaRejectedError(Exception):
    pass


def _strip_fences(raw: str) -> str:
    s = raw.strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s)
    return s
