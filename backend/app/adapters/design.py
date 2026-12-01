"""The design model: the configured providers in DESIGN_PROVIDER_ORDER, each tried in turn.

A provider that is unreachable, rejects its key or gives unusable output hands over to the next.
A budget cap stops the chain (the next provider would spend from the same budget); callers then
fall back to the in-house logo designer and the website templates.
"""

from __future__ import annotations

import logging
from typing import Any, ClassVar, Protocol, TypeVar

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.claude import DesignUnavailableError
from app.adapters.llm import LLMOutputError, LLMRequest
from app.orchestrator import quota

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class Designer(Protocol):
    name: ClassVar[str]

    async def structured(
        self, session: AsyncSession, request: LLMRequest, schema: type[T]
    ) -> T: ...

    async def write(self, session: AsyncSession, request: LLMRequest) -> str: ...


class DesignLLM:
    is_mock: ClassVar[bool] = False

    def __init__(self, providers: list[Any]) -> None:
        if not providers:
            raise ValueError("at least one design provider is required")
        self.providers = providers
        self.name = "+".join(p.name for p in providers)

    async def _each(self, call: Any) -> Any:
        last: Exception | None = None
        for provider in self.providers:
            try:
                return await call(provider)
            except (DesignUnavailableError, LLMOutputError) as exc:
                logger.warning("design model %s failed: %s", provider.name, exc)
                await quota.record_provider_error(provider.name, f"{type(exc).__name__}: {exc}")
                last = exc
        if isinstance(last, LLMOutputError):
            raise last
        raise DesignUnavailableError(f"no design model available: {last}")

    async def structured(self, session: AsyncSession, request: LLMRequest, schema: type[T]) -> T:
        result: T = await self._each(lambda p: p.structured(session, request, schema))
        return result

    async def write(self, session: AsyncSession, request: LLMRequest) -> str:
        text: str = await self._each(lambda p: p.write(session, request))
        return text
