"""Search adapter for the Brave Search API."""

from __future__ import annotations

import hashlib
from typing import ClassVar, Protocol

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.base import AdapterUnavailableError


class SearchResult(BaseModel):
    title: str
    url: str
    description: str = ""
    age: str | None = None


class SearchAdapter(Protocol):
    name: ClassVar[str]
    is_mock: ClassVar[bool]

    async def search(
        self,
        session: AsyncSession,
        query: str,
        *,
        agent: str,
        country: str | None = None,
        language: str | None = None,
        count: int = 20,
        freshness: str | None = None,
        page: int = 1,
    ) -> list[SearchResult]: ...


class MockSearch:
    name: ClassVar[str] = "mock_search"
    is_mock: ClassVar[bool] = True

    async def search(
        self,
        session: AsyncSession,
        query: str,
        *,
        agent: str,
        country: str | None = None,
        language: str | None = None,
        count: int = 20,
        freshness: str | None = None,
        page: int = 1,
    ) -> list[SearchResult]:
        seed = hashlib.sha1(query.encode(), usedforsecurity=False).hexdigest()[:6]
        return [
            SearchResult(
                title=f"Need a new website for my plumbing business ({seed}-{i})",
                url=f"https://example.com/forum/{seed}-{i}",
                description="Looking for someone to build a simple website with booking. "
                "Budget around $1500.",
            )
            for i in range(min(count, 3))
        ]


class DisabledSearch:
    name: ClassVar[str] = "search_disabled"
    is_mock: ClassVar[bool] = False

    async def search(
        self,
        session: AsyncSession,
        query: str,
        *,
        agent: str,
        country: str | None = None,
        language: str | None = None,
        count: int = 20,
        freshness: str | None = None,
        page: int = 1,
    ) -> list[SearchResult]:
        raise AdapterUnavailableError("Brave Search", ("BRAVE_SEARCH_API_KEY",))
