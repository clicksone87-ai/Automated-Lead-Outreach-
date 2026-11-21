"""Licensed social-data providers for PUBLIC posts: EnsembleData, ScrapeCreators, SocialCrawl
and HikerAPI. Read-only keyword/hashtag search; nothing is ever posted.

Every call is counted against the provider's daily cap (SOCIAL_PROVIDER_DAILY_CAP credits,
costs table) before it is made. `SocialRouter` tries the providers that serve a platform in
order and moves to the next one when a provider is out of quota or fails. Field paths were
checked against live responses on 2026-11-21, except where a parser says UNVERIFIED.
LinkedIn is read only through the providers' LinkedIn endpoints, never from linkedin.com.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any, ClassVar

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.orchestrator import quota
from app.orchestrator.budget import BudgetExceededError

logger = logging.getLogger(__name__)
# The connect phase covers DNS + TCP + TLS. ScrapeCreators sits behind AWS API Gateway in
# us-west-2 with dual-stack DNS; from the containers its first connect has exceeded the old
# 10 s limit (a live Reddit search failed with ConnectTimeout while the next call worked).
TIMEOUT = httpx.Timeout(60, connect=20)
# Connection failures happen before a request is sent, so they are safe to retry and are
# never charged by the provider.
CONNECT_RETRIES = 2


def make_client() -> httpx.AsyncClient:
    """HTTP client for the providers: IPv4 only (one A lookup, no stalls on an unroutable
    IPv6 address) and retried connects."""
    # The source address of outgoing connections (picks the IPv4 family), not a listener.
    ipv4 = "0.0.0.0"  # noqa: S104
    transport = httpx.AsyncHTTPTransport(local_address=ipv4, retries=CONNECT_RETRIES)
    return httpx.AsyncClient(timeout=TIMEOUT, transport=transport)


@dataclass(slots=True)
class SocialPost:
    platform: str
    id: str
    url: str
    text: str
    author: str | None
    posted_at: datetime | None
    provider: str
    extra: dict[str, Any] = field(default_factory=dict)


class SocialProviderError(Exception):
    pass


class SocialOutOfCreditsError(SocialProviderError):
    """The provider's own balance is used up (HTTP 402 or its reported balance): not a fault,
    nothing to retry until it is topped up or resets."""


def _out_of_credits(exc: Exception) -> bool:
    return isinstance(exc, SocialOutOfCreditsError) or (
        isinstance(exc, quota.FreeQuotaExceededError) and str(exc.scope).endswith(":live")
    )


def parse_time(value: Any) -> datetime | None:
    """Unix seconds (int or digit string), ISO 8601, or X's RFC 2822-like dates."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdigit()):
        return datetime.fromtimestamp(float(value), UTC)
    s = str(value)
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(s)
    except (TypeError, ValueError):
        pass
    try:
        return datetime.strptime(s, "%a %b %d %H:%M:%S %z %Y")
    except ValueError:
        return None


def _get(d: Any, *path: str) -> Any:
    for p in path:
        if not isinstance(d, dict):
            return None
        d = d.get(p)
    return d


def _aweme(item: dict[str, Any], provider: str) -> SocialPost | None:
    """TikTok `aweme_info` (EnsembleData keyword search; ScrapeCreators uses the same object)."""
    inner = item.get("aweme_info")
    a: dict[str, Any] = inner if isinstance(inner, dict) else item
    vid, author = a.get("aweme_id"), _get(a, "author", "unique_id")
    if not vid:
        return None
    url = (
        str(a.get("share_url") or "").split("?")[0]
        or f"https://www.tiktok.com/@{author}/video/{vid}"
    )
    return SocialPost("tiktok", str(vid), url, str(a.get("desc") or ""), author,
                      parse_time(a.get("create_time")), provider, {"region": a.get("region")})  # fmt: skip


class _Provider:
    name: ClassVar[str]
    platforms: ClassVar[frozenset[str]]

    def __init__(self, api_key: str, client: httpx.AsyncClient | None = None) -> None:
        self._key = api_key
        self._client = client or make_client()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _get_json(
        self, session: AsyncSession, url: str, *, params: dict[str, Any], headers: dict[str, str],
        agent: str, what: str, credits: int = 1,
    ) -> dict[str, Any]:  # fmt: skip
        await quota.consume(session, self.name, agent=agent, units=credits, description=what[:200])
        resp = await self._client.get(url, params=params, headers=headers)
        if resp.status_code == 404:
            return {}  # "no posts found" (not charged by the providers)
        if resp.status_code == 402:  # payment required: the credits are used up
            await quota.save_balance(self.name, remaining=0, note="HTTP 402: out of credits")
            raise SocialOutOfCreditsError(f"{self.name}: out of credits (HTTP 402)")
        if resp.status_code >= 400:
            raise SocialProviderError(f"{self.name} HTTP {resp.status_code}: {resp.text[:160]}")
        body = resp.json()
        if isinstance(body, dict) and body.get("success") is False:
            raise SocialProviderError(f"{self.name}: {str(body.get('message'))[:160]}")
        return body if isinstance(body, dict) else {"items": body}

    async def search(
        self, session: AsyncSession, platform: str, query: str, *, agent: str
    ) -> list[SocialPost]:
        raise NotImplementedError


class EnsembleData(_Provider):
    """ensembledata.com: `token` query parameter; free trial 50 units/day, 1 unit per search."""

    name: ClassVar[str] = "ensembledata"
    platforms: ClassVar[frozenset[str]] = frozenset({"tiktok"})
    BASE = "https://ensembledata.com/apis"

    async def search(
        self, session: AsyncSession, platform: str, query: str, *, agent: str
    ) -> list[SocialPost]:
        body = await self._get_json(
            session, f"{self.BASE}/tt/keyword/search",
            params={"name": query, "period": "1", "sorting": "2", "token": self._key},
            headers={}, agent=agent, what=f"tiktok: {query}",
        )  # fmt: skip
        items = _get(body, "data", "data") or []
        return [p for i in items if isinstance(i, dict) and (p := _aweme(i, self.name))]


_LI_ACTIVITY = re.compile(r"activity[:-](\d{10,})")


class ScrapeCreators(_Provider):
    """scrapecreators.com: `x-api-key` header, 1 credit per search.

    Its X search reads Google-indexed posts with no date or "latest" option (live: 10 posts,
    none from the last 8 hours), so X goes to SocialCrawl instead. LinkedIn post search is
    Google-indexed too and filtered to the last day.
    """

    name: ClassVar[str] = "scrapecreators"
    platforms: ClassVar[frozenset[str]] = frozenset(
        {"tiktok", "reddit", "threads", "youtube", "instagram", "linkedin"}
    )
    BASE = "https://api.scrapecreators.com/v1"
    PATHS: ClassVar[dict[str, tuple[str, str, dict[str, str]]]] = {
        "tiktok": ("/tiktok/search/keyword", "query", {"trim": "true"}),
        "reddit": ("/reddit/search", "query", {"sort": "new", "timeframe": "day"}),
        "threads": ("/threads/search", "query", {}),
        "youtube": ("/youtube/search", "query", {"uploadDate": "today"}),
        "instagram": ("/instagram/search/hashtag", "hashtag", {"date_posted": "last-day"}),
        "linkedin": ("/linkedin/search/posts", "query", {"date_posted": "last-day"}),
    }

    async def search(
        self, session: AsyncSession, platform: str, query: str, *, agent: str
    ) -> list[SocialPost]:
        path, param, extra = self.PATHS[platform]
        q = query.replace(" ", "").lstrip("#") if platform == "instagram" else query
        body = await self._get_json(
            session, f"{self.BASE}{path}", params={param: q, **extra},
            headers={"x-api-key": self._key}, agent=agent, what=f"{platform}: {query}",
        )  # fmt: skip
        parse = getattr(self, f"_{platform}")
        return [p for i in self._items(body, platform) if isinstance(i, dict) and (p := parse(i))]

    @staticmethod
    def _items(body: dict[str, Any], platform: str) -> list[Any]:
        key = {"tiktok": "search_item_list", "youtube": "videos"}.get(platform, "posts")
        return list(body.get(key) or [])

    def _tiktok(self, i: dict[str, Any]) -> SocialPost | None:
        return _aweme(i, self.name)  # UNVERIFIED for this provider: same aweme object assumed

    def _reddit(self, i: dict[str, Any]) -> SocialPost | None:
        if not i.get("id"):
            return None
        text = "\n\n".join(x for x in (i.get("title"), i.get("selftext")) if x)
        url = str(i.get("url") or f"https://www.reddit.com{i.get('permalink', '')}")
        return SocialPost("reddit", str(i["id"]), url, text, i.get("author"),
                          parse_time(i.get("created_utc")), self.name,
                          {"subreddit": i.get("subreddit")})  # fmt: skip

    def _threads(self, i: dict[str, Any]) -> SocialPost | None:
        code, user = i.get("code"), _get(i, "user", "username")
        if not code:
            return None
        return SocialPost("threads", str(i.get("pk") or code),
                          f"https://www.threads.net/@{user}/post/{code}",
                          str(_get(i, "caption", "text") or ""), user,
                          parse_time(i.get("taken_at")), self.name)  # fmt: skip

    def _youtube(self, i: dict[str, Any]) -> SocialPost | None:
        if not i.get("id"):
            return None
        channel = i.get("channel") or {}
        return SocialPost("youtube", str(i["id"]),
                          str(i.get("url") or f"https://www.youtube.com/watch?v={i['id']}"),
                          str(i.get("title") or ""), channel.get("handle") or channel.get("title"),
                          parse_time(i.get("publishedTime")), self.name)  # fmt: skip

    def _instagram(self, i: dict[str, Any]) -> SocialPost | None:
        # Fields from the provider's documented sample; no live post seen yet (404 "No posts").
        code = i.get("shortcode")
        if not code and not i.get("id"):
            return None
        caption = i.get("caption")
        text = caption.get("text") if isinstance(caption, dict) else caption
        return SocialPost("instagram", str(i.get("id") or code),
                          str(i.get("url") or f"https://www.instagram.com/p/{code}/"),
                          str(text or ""), _get(i, "owner", "username"),
                          parse_time(i.get("taken_at")), self.name)  # fmt: skip

    def _linkedin(self, i: dict[str, Any]) -> SocialPost | None:
        url = str(i.get("url") or "")
        m = _LI_ACTIVITY.search(str(i.get("activityUrn") or "")) or _LI_ACTIVITY.search(url)
        if not url or not m:
            return None
        author = i.get("author") or {}
        return SocialPost("linkedin", m.group(1), url, str(i.get("description") or ""),
                          author.get("name"), parse_time(i.get("datePublished")), self.name,
                          {"author_url": author.get("url")})  # fmt: skip


def _reddit_since() -> dict[str, str]:
    # `since` makes SocialCrawl's Reddit search newest-first and stops at older posts.
    since = datetime.now(UTC) - timedelta(hours=get_settings().social_max_post_age_hours)
    return {"since": since.strftime("%Y-%m-%dT%H:%M:%SZ")}


class SocialCrawl(_Provider):
    """socialcrawl.dev: `x-api-key` header, unified post schema, 1 credit per search page
    (LinkedIn post search: 5 credits per page)."""

    name: ClassVar[str] = "socialcrawl"
    platforms: ClassVar[frozenset[str]] = frozenset(
        {"tiktok", "facebook", "x", "reddit", "linkedin"}
    )
    BASE = "https://www.socialcrawl.dev/v1"
    #: platform -> (path, fixed params, credits per call)
    PATHS: ClassVar[dict[str, tuple[str, dict[str, str], int]]] = {
        "tiktok": ("/tiktok/search", {"sort_by": "date-posted"}, 1),
        "facebook": ("/facebook/search/posts", {}, 1),
        # Latest tweets first; rows older than a day are dropped by the provider.
        "x": ("/twitter/search/tweets", {"sort": "latest", "max_age_days": "1"}, 1),
        "reddit": ("/reddit/search", {}, 1),
        "linkedin": (
            "/linkedin/search/posts", {"sort_by": "date_posted", "date_posted": "past_24h"}, 5,
        ),
    }  # fmt: skip
    DYNAMIC: ClassVar[dict[str, Callable[[], dict[str, str]]]] = {"reddit": _reddit_since}

    async def search(
        self, session: AsyncSession, platform: str, query: str, *, agent: str
    ) -> list[SocialPost]:
        path, extra, credits = self.PATHS[platform]
        dynamic = self.DYNAMIC.get(platform)
        params = {"query": query, **extra, **(dynamic() if dynamic else {})}
        body = await self._get_json(
            session, f"{self.BASE}{path}", params=params, headers={"x-api-key": self._key},
            agent=agent, what=f"{platform}: {query}", credits=credits,
        )  # fmt: skip
        out = []
        for row in _get(body, "data", "items") or []:
            post = row.get("post") if isinstance(row, dict) else None
            if not isinstance(post, dict) or not post.get("id") or not post.get("url"):
                continue
            if _get(post, "flags", "deleted"):
                continue
            author = _get(post, "author", "username") or _get(post, "author", "display_name")
            extra_out: dict[str, Any] = {"language": _get(row, "computed", "language")}
            if platform == "reddit":
                extra_out["subreddit"] = _get(post, "ext", "subreddit")
            out.append(SocialPost(platform, str(post["id"]), str(post["url"]),
                                  str(_get(post, "content", "text") or ""), author,
                                  parse_time(post.get("published_at")), self.name,
                                  extra_out))  # fmt: skip
        return out


class HikerApi(_Provider):
    """HikerAPI (Instagram): `x-access-key` header; /g2/hashtag/medias (relevance-ranked).
    UNVERIFIED: no key yet, so the response shape is from the provider's docs only."""

    name: ClassVar[str] = "hikerapi"
    platforms: ClassVar[frozenset[str]] = frozenset({"instagram"})

    def __init__(
        self, api_key: str, base_url: str = "https://api.hikerapi.com",
        client: httpx.AsyncClient | None = None,
    ) -> None:  # fmt: skip
        super().__init__(api_key, client)
        self._base = base_url.rstrip("/")

    async def search(
        self, session: AsyncSession, platform: str, query: str, *, agent: str
    ) -> list[SocialPost]:
        tag = query.replace(" ", "").lstrip("#")
        body = await self._get_json(
            session, f"{self._base}/g2/hashtag/medias", params={"name": tag},
            headers={"x-access-key": self._key}, agent=agent, what=f"instagram: #{tag}",
        )  # fmt: skip
        items = body.get("items") or body.get("medias") or _get(body, "response", "items") or []
        out = []
        for m in items:
            if not isinstance(m, dict) or not m.get("code"):
                continue
            caption = m.get("caption")
            text = caption.get("text") if isinstance(caption, dict) else m.get("caption_text")
            out.append(SocialPost("instagram", str(m.get("pk") or m["code"]),
                                  f"https://www.instagram.com/p/{m['code']}/", str(text or ""),
                                  _get(m, "user", "username"), parse_time(m.get("taken_at")),
                                  self.name))  # fmt: skip
        return out


# Which providers serve each platform, best first (free daily units and the large one-time
# ScrapeCreators balance before SocialCrawl's small one; SocialCrawl alone has latest-first X).
PLATFORM_ORDER: dict[str, tuple[str, ...]] = {
    "tiktok": ("ensembledata", "socialcrawl", "scrapecreators"),
    "reddit": ("scrapecreators", "socialcrawl"),
    "x": ("socialcrawl",),
    "threads": ("scrapecreators",),
    "youtube": ("scrapecreators",),
    "instagram": ("hikerapi", "scrapecreators"),
    "facebook": ("socialcrawl",),
    "linkedin": ("scrapecreators", "socialcrawl"),
}


class SocialRouter:
    """Per-platform provider chain: the next provider takes over on a cap or an error."""

    def __init__(self, providers: list[_Provider]) -> None:
        self.providers = {p.name: p for p in providers}

    def platforms(self) -> list[str]:
        return [
            pl for pl, order in PLATFORM_ORDER.items() if any(n in self.providers for n in order)
        ]

    async def aclose(self) -> None:
        for p in self.providers.values():
            await p.aclose()

    async def search(
        self, session: AsyncSession, platform: str, query: str, *, agent: str
    ) -> list[SocialPost]:
        last: Exception | None = None
        out_of_credits: list[str] = []
        for name in PLATFORM_ORDER.get(platform, ()):
            provider = self.providers.get(name)
            if provider is None:
                continue
            try:
                async with session.begin_nested():
                    return await provider.search(session, platform, query, agent=agent)
            except (SocialProviderError, BudgetExceededError, httpx.HTTPError, ValueError) as exc:
                if _out_of_credits(exc):
                    logger.info("social %s: %s is out of credits; trying the next", platform, name)
                    out_of_credits.append(name)
                    continue
                logger.warning("social %s via %s failed (%s); trying the next", platform, name, exc)
                await quota.record_provider_error(name, f"{type(exc).__name__}: {exc}")
                last = exc
        if last is not None:
            raise SocialProviderError(f"every provider failed for {platform}: {last}")
        if out_of_credits:
            raise SocialOutOfCreditsError(
                f"{platform}: out of credits ({', '.join(out_of_credits)})"
            )
        return []
