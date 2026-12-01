"""Public social content via Apify: Instagram profiles and Facebook public groups.

Apify serves only these two platforms (one token); X and Reddit come from the licensed social
providers. Public content only, read-only, each run capped in dollars and the month capped per
platform.

Searching posts for "need a website" mostly finds designers advertising themselves, so both
sources look for the people who need us instead:

- Instagram: recent posts on local niche hashtags (#londonbakery, #austinphotographer) name
  small businesses, creators and influencers; their profiles are read in one batch and turned
  into leads by `profile_leads` (no website, or a broken/outdated one; sellers dropped).
- Facebook: posts in PUBLIC local business and community groups, where owners ask for
  recommendations. Groups are found through the licensed search API and dropped when the
  scraper keeps returning nothing (private or dead).

The old request searches (request hashtags, Facebook keyword search) remain as options.
"""

from __future__ import annotations

import hashlib
import logging
import random
import re
from datetime import UTC, datetime
from typing import Any, ClassVar

from app.adapters.apify import ApifyClient, ApifyRunError
from app.adapters.social import parse_time
from app.agents.discovery.base import (
    RawLead,
    SourceContext,
    SourceDegradedError,
    industry_keywords,
)
from app.agents.discovery.freshness import is_fresh_post, max_post_age
from app.agents.discovery.profile_leads import expand_link_hub, profile_lead
from app.agents.scout import parsers
from app.agents.scout.client import ScoutClient
from app.db.models import EvidenceKind, TriggerType
from app.orchestrator.quota import FreeQuotaExceededError
from app.services.locale import COUNTRY_DEFAULT_LANGUAGE

logger = logging.getLogger(__name__)

INTENT_PHRASES = [
    "need a website",
    "looking for a web designer",
    "need a logo",
    "website redesign",
    "recommend a web designer",
    "need help with SEO",
    "who can build a website",
]
IG_HASHTAGS = [
    "needawebsite",
    "needalogo",
    "websiteneeded",
    "lookingforwebdesigner",
    "smallbusinessowner",
    "newbusiness",
]
# Owners who often have no site of their own, as hashtag suffixes (#<city><niche>).
IG_NICHES = [
    "bakery", "cakes", "barber", "hairstylist", "makeupartist", "nailtech", "lashtech",
    "photographer", "personaltrainer", "fitnesscoach", "tattoo", "florist", "catering",
    "foodtruck", "boutique", "interiordesigner", "weddingplanner", "dj", "influencer",
    "contentcreator", "blogger", "coach", "yogateacher", "doggroomer", "cleaningservice",
    "handyman", "plumber", "electrician", "landscaping", "smallbusiness",
]  # fmt: skip
# Big cities per market: their hashtags and groups are busy enough to find someone each run.
BIG_CITIES: dict[str, list[str]] = {
    "GB": ["London", "Manchester", "Birmingham", "Leeds", "Glasgow", "Liverpool", "Bristol"],
    "US": ["New York", "Los Angeles", "Chicago", "Houston", "Miami", "Dallas", "Atlanta",
           "Austin", "Phoenix", "Denver"],
    "IE": ["Dublin", "Cork"],
    "DE": ["Berlin", "Munich", "Hamburg"],
    "FR": ["Paris", "Lyon"],
    "NL": ["Amsterdam", "Rotterdam"],
    "ES": ["Madrid", "Barcelona"],
    "IT": ["Milan", "Rome"],
    "SE": ["Stockholm"], "DK": ["Copenhagen"], "NO": ["Oslo"], "FI": ["Helsinki"],
    "PT": ["Lisbon"], "PL": ["Warsaw"], "AT": ["Vienna"], "CH": ["Zurich"], "BE": ["Brussels"],
}  # fmt: skip
GROUP_QUERIES = [
    '"{city}" small business owners',
    '"{city}" business network',
    '"{city}" community recommendations',
    '"{city}" local businesses',
]
_GROUP_URL = re.compile(r"facebook\.com/groups/([A-Za-z0-9._-]{3,80})", re.I)
_NOT_A_GROUP = {"feed", "discover", "joins", "search", "create", "categories", "your_groups"}
MAX_KNOWN_GROUPS = 80
MAX_GROUP_MISSES = 3  # empty runs in a row: private, closed or dead
MAX_SEEN = 3000


def _rotate(ctx: SourceContext, key: str, items: list[Any], n: int = 1) -> list[Any]:
    """Pick the next `n` items (round robin, persisted in source state)."""
    if not items:
        return []
    i = int(ctx.state.get(key, 0)) % len(items)
    ctx.state[key] = (i + n) % len(items)
    return [items[(i + k) % len(items)] for k in range(min(n, len(items)))]


def _markets(ctx: SourceContext) -> list[tuple[str, str]]:
    """(country, city) pairs for the active target markets."""
    targets = ctx.runtime.target_countries or ["GB", "US"]
    return [(c, city) for c in targets for city in BIG_CITIES.get(c, [])]


async def _run(
    ctx: SourceContext,
    actor: str,
    actor_input: dict[str, Any],
    *,
    source: str,
    max_items: int | None = None,
    max_charge_usd: float | None = None,
) -> list[dict[str, Any]]:
    token = ctx.settings.apify_api_token
    assert token is not None  # the runner only calls sources whose integration is ready
    try:
        run = await ApifyClient(token.get_secret_value()).run_actor(
            ctx.session,
            actor,
            actor_input,
            source=source,
            max_items=max_items or int(ctx.config.get("max_items", 10)),
            max_charge_usd=max_charge_usd or float(ctx.config.get("max_charge_usd", 0.1)),
        )
    except FreeQuotaExceededError as exc:
        if not exc.scope.startswith("apify:account"):
            raise  # our own monthly cap: paused, not degraded
        raise SourceDegradedError(str(exc)) from exc
    except ApifyRunError as exc:
        raise SourceDegradedError(str(exc)) from exc
    return run.items


def _lead(
    platform: str,
    item_id: str,
    url: str,
    text: str,
    *,
    handle: str | None = None,
    posted: datetime | None = None,
    extra: dict[str, Any] | None = None,
) -> RawLead:
    return RawLead(
        source_item_id=f"{platform}:{item_id}"[:300],
        source_url=url,
        trigger_type=TriggerType.EXPLICIT_REQUEST,
        title=text[:140],
        text=text[:8000],
        author=handle,
        posted_at=posted,
        evidence_kind=EvidenceKind.POST,
        evidence_data={
            "platform": platform,
            "handle": handle,
            "posted_at": posted.isoformat() if posted else None,
            "provider": "apify",
            **(extra or {}),
        },
    )


class _ApifySource:
    integration: ClassVar[str] = "apify"
    default_enabled: ClassVar[bool] = True


class ApifyInstagramSource(_ApifySource):
    key: ClassVar[str] = "social_instagram"
    label: ClassVar[str] = "Instagram (via Apify)"
    description: ClassVar[str] = (
        "Small businesses, creators and influencers found on local niche hashtags whose "
        "profile has no website, or a broken or outdated one."
    )
    default_schedule_minutes: ClassVar[int] = 480
    constraints: ClassVar[str] = (
        "Licensed provider (apify/instagram-hashtag-scraper, instagram-profile-scraper); "
        "public posts and public profiles only; read-only; capped per run and per month."
    )
    default_config: ClassVar[dict[str, Any]] = {
        "actor": "apify/instagram-hashtag-scraper",
        "profile_actor": "apify/instagram-profile-scraper",
        "niches": IG_NICHES,
        "posts_per_run": 10,
        "profiles_per_run": 8,
        "min_followers": 100,
        "request_hashtags": [],
        "max_items": 10,
        "max_charge_usd": 0.03,
    }

    def hashtags(self, ctx: SourceContext) -> list[tuple[str, str, str]]:
        """(hashtag, country, city) for every market city × niche, in a fixed mixed order."""
        niches = list(ctx.config.get("niches") or IG_NICHES)
        tags = [
            (re.sub(r"[^\w]", "", f"{city}{niche}".casefold()), country, city)
            for country, city in _markets(ctx)
            for niche in niches
        ]
        random.Random(7).shuffle(tags)  # noqa: S311 - an ordering, not security
        return tags

    async def fetch(self, ctx: SourceContext) -> list[RawLead]:
        leads = await self._requests(ctx)
        if int(ctx.config.get("profiles_per_run", 8)) > 0:
            leads += await self._profiles(ctx)
        return leads

    async def _profiles(self, ctx: SourceContext) -> list[RawLead]:
        picked = _rotate(ctx, "tag", self.hashtags(ctx), 1)
        if not picked:
            return []
        tag, country, city = picked[0]
        n_posts = int(ctx.config.get("posts_per_run", 10))
        charge = float(ctx.config.get("max_charge_usd", 0.03))
        posts = await _run(
            ctx,
            str(ctx.config.get("actor", self.default_config["actor"])),
            {"hashtags": [tag], "resultsType": "posts", "resultsLimit": n_posts},
            source=self.key,
            max_items=n_posts,
            max_charge_usd=charge,
        )
        seen = list(ctx.state.get("seen") or [])
        known = set(seen)
        owners: list[str] = []
        for p in posts:
            owner = str(p.get("ownerUsername") or "").strip().lower()
            if owner and owner not in known and owner not in owners:
                owners.append(owner)
        owners = owners[: int(ctx.config.get("profiles_per_run", 8))]
        ctx.state["seen"] = [*seen, *owners][-MAX_SEEN:]
        stats = ctx.state.setdefault("stats", {})
        stats.update({"hashtag": tag, "posts": len(posts), "new_owners": len(owners)})
        if not owners:
            if not posts:
                ctx.state["_degraded"] = f"no posts for #{tag}"
            return []
        items = await _run(
            ctx,
            str(ctx.config.get("profile_actor", self.default_config["profile_actor"])),
            {"usernames": owners},
            source=self.key,
            max_items=len(owners),
            max_charge_usd=charge,
        )
        client = ScoutClient(ctx.session, ctx.adapters, ctx.settings)
        min_followers = int(ctx.config.get("min_followers", 100))
        lang = COUNTRY_DEFAULT_LANGUAGE.get(country, "en")
        leads: list[RawLead] = []
        for item in items:
            if item.get("private"):
                continue
            profile = parsers.parse_instagram_apify(item, str(item.get("username") or ""))
            if profile is None or profile.follower_count < min_followers:
                continue
            await expand_link_hub(client, profile)
            lead = await profile_lead(
                ctx, profile, prefix="profile", query=f"#{tag}", country=country, lang=lang,
                city=city, extra={"hashtag": tag, "provider": "apify"},
            )  # fmt: skip
            if lead is not None:
                leads.append(lead)
        stats["leads"] = len(leads)
        return leads

    async def _requests(self, ctx: SourceContext) -> list[RawLead]:
        """Optional: posts on request hashtags (#needawebsite), held to the 8-hour rule."""
        tags = _rotate(ctx, "req", list(ctx.config.get("request_hashtags") or []), 1)
        if not tags:
            return []
        items = await _run(
            ctx,
            str(ctx.config.get("actor", self.default_config["actor"])),
            {
                "hashtags": tags,
                "resultsType": "posts",
                "resultsLimit": int(ctx.config.get("max_items", 10)),
            },
            source=self.key,
        )
        leads = []
        for p in items:
            if not p.get("id") or not p.get("url"):
                continue
            posted = parse_time(p.get("timestamp"))
            if not is_fresh_post(posted, ctx.settings):
                continue
            leads.append(
                _lead(
                    "instagram",
                    str(p["id"]),
                    str(p["url"]),
                    str(p.get("caption") or ""),
                    handle=p.get("ownerUsername"),
                    posted=posted,
                    extra={"hashtag": tags[0], "owner_name": p.get("ownerFullName")},
                )
            )
        return leads


class ApifyFacebookSource(_ApifySource):
    key: ClassVar[str] = "social_facebook"
    label: ClassVar[str] = "Facebook (via Apify)"
    description: ClassVar[str] = (
        "Posts in PUBLIC local business and community groups (found automatically per city), "
        "plus any configured public groups and pages."
    )
    default_schedule_minutes: ClassVar[int] = 360
    constraints: ClassVar[str] = (
        "Licensed provider (apify/facebook-groups-scraper, facebook-search-scraper, "
        "facebook-posts-scraper); public pages and PUBLIC groups only — never private groups "
        "or profiles behind a login; read-only. Groups found through the licensed search API."
    )
    default_config: ClassVar[dict[str, Any]] = {
        "search_actor": "apify/facebook-search-scraper",
        "groups_actor": "apify/facebook-groups-scraper",
        "pages_actor": "apify/facebook-posts-scraper",
        "public_group_urls": [],
        "public_page_urls": [],
        "discover_groups": True,
        "keyword_search": False,
        "max_items": 7,
        "max_charge_usd": 0.04,
    }

    def keywords(self, ctx: SourceContext) -> list[str]:
        trades = industry_keywords(ctx.runtime.active_industry)[:6]
        base = [
            "looking for web designer",
            "need a website for my business",
            "need a logo for my business",
            "recommend a website designer",
        ]
        return base + [f"website for my {t} business" for t in trades[:3]]

    @staticmethod
    def _map(p: dict[str, Any], origin: str, where: dict[str, Any] | None = None) -> RawLead | None:
        url = p.get("url") or p.get("postUrl") or p.get("facebookUrl")
        text = str(p.get("text") or p.get("postText") or p.get("message") or "")
        pid = (
            p.get("postId")
            or p.get("id")
            or (hashlib.sha256(str(url).encode()).hexdigest()[:32] if url else None)
        )
        if not url or not pid or not text.strip():
            return None
        user = p.get("user") if isinstance(p.get("user"), dict) else {}
        handle = (user or {}).get("name") or (
            p.get("pageName") if isinstance(p.get("pageName"), str) else None
        )
        group = p.get("groupTitle") or (where or {}).get("title")
        city = (where or {}).get("city")
        if group:
            # Where it was posted helps Requirements place the lead; it is not the post's text.
            text += (
                f'\n\n[Posted in the public Facebook group "{group}"{f" ({city})" if city else ""}]'
            )
        return _lead(
            "facebook",
            str(pid),
            str(url),
            text,
            handle=handle,
            posted=parse_time(p.get("time") or p.get("timestamp")),
            extra={"origin": origin, "group": group, "city": city,
                   "country_hint": (where or {}).get("country")},
        )  # fmt: skip

    async def fetch(self, ctx: SourceContext) -> list[RawLead]:
        leads: list[RawLead] = []
        if ctx.config.get("keyword_search"):
            leads += await self._keyword_posts(ctx)
        if ctx.config.get("discover_groups", True):
            await self._discover_groups(ctx)
        leads += await self._group_posts(ctx)
        leads += await self._page_posts(ctx)
        return leads

    async def _keyword_posts(self, ctx: SourceContext) -> list[RawLead]:
        n = int(ctx.config.get("max_items", 7))
        kw = _rotate(ctx, "kw", self.keywords(ctx), 1)
        items = await _run(
            ctx,
            str(ctx.config.get("search_actor")),
            {"categories": kw, "searchType": "posts", "resultsLimit": n},
            source=self.key,
        )
        return [
            x
            for p in items
            if (x := self._map(p, "search")) and is_fresh_post(x.posted_at, ctx.settings)
        ]

    async def _discover_groups(self, ctx: SourceContext) -> None:
        """One search per run for public groups in a market city (no Apify cost)."""
        groups: dict[str, Any] = dict(ctx.state.get("groups") or {})
        if len(groups) >= MAX_KNOWN_GROUPS:
            return
        queries = [
            (q.format(city=city), country, city)
            for country, city in _markets(ctx)
            for q in GROUP_QUERIES
        ]
        picked = _rotate(ctx, "gq", queries, 1)
        if not picked:
            return
        query, country, city = picked[0]
        try:
            results = await ctx.adapters.search.search(
                ctx.session, f"site:facebook.com/groups {query}", agent="discovery",
                country=country, language=COUNTRY_DEFAULT_LANGUAGE.get(country, "en"), count=10,
            )  # fmt: skip
        except Exception as exc:  # a used-up search quota must not stop the group posts
            logger.info("facebook group search skipped: %s", exc)
            return
        dropped = set(ctx.state.get("dropped_groups") or [])
        for r in results:
            m = _GROUP_URL.search(r.url or "")
            if not m or m.group(1).lower() in _NOT_A_GROUP:
                continue
            url = f"https://www.facebook.com/groups/{m.group(1)}/"
            if url in dropped:
                continue
            groups.setdefault(
                url, {"country": country, "city": city, "title": (r.title or "")[:120], "misses": 0}
            )
        ctx.state["groups"] = dict(list(groups.items())[:MAX_KNOWN_GROUPS])

    async def _group_posts(self, ctx: SourceContext) -> list[RawLead]:
        found: dict[str, Any] = dict(ctx.state.get("groups") or {})
        manual = [g for g in ctx.config.get("public_group_urls") or [] if "/groups/" in str(g)]
        candidates = list(dict.fromkeys([*manual, *found]))
        g = _rotate(ctx, "group", candidates, 1)
        if not g:
            return []
        url = g[0]
        where = found.get(url, {})
        since = (datetime.now(UTC) - max_post_age(ctx.settings)).strftime(
            "%Y-%m-%d"
        )  # day precision; filtered below
        n = int(ctx.config.get("max_items", 7))
        try:
            items = await _run(
                ctx,
                str(ctx.config.get("groups_actor")),
                {
                    "startUrls": [{"url": url}],
                    "resultsLimit": n,
                    "viewOption": "CHRONOLOGICAL",
                    "onlyPostsNewerThan": since,
                },
                source=self.key,
            )
        except SourceDegradedError as exc:
            ctx.state["_degraded"] = f"group run failed: {exc}"
            return []
        if url in found:
            entry = dict(found[url])
            entry["misses"] = 0 if items else int(entry.get("misses", 0)) + 1
            if entry["misses"] >= MAX_GROUP_MISSES:
                found.pop(url)  # private, closed or silent: stop paying for it
                dropped = list(ctx.state.get("dropped_groups") or [])
                ctx.state["dropped_groups"] = [*dropped, url][-500:]
            else:
                found[url] = entry
            ctx.state["groups"] = found
        return [
            x
            for p in items
            if (x := self._map(p, "public_group", where))
            and is_fresh_post(x.posted_at, ctx.settings)
        ]

    async def _page_posts(self, ctx: SourceContext) -> list[RawLead]:
        pages = list(ctx.config.get("public_page_urls") or [])
        pg = _rotate(ctx, "page", pages, 1)
        if not pg:
            return []
        try:
            items = await _run(
                ctx,
                str(ctx.config.get("pages_actor")),
                {"startUrls": [{"url": u} for u in pg],
                 "resultsLimit": int(ctx.config.get("max_items", 7))},
                source=self.key,
            )  # fmt: skip
        except SourceDegradedError as exc:
            ctx.state["_degraded"] = f"page run failed: {exc}"
            return []
        return [
            x
            for p in items
            if (x := self._map(p, "public_page")) and is_fresh_post(x.posted_at, ctx.settings)
        ]
