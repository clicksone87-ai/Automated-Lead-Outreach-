"""Scout: creator and business profiles that need a website.

Finds TikTok, YouTube, Instagram and Linktree profiles of local businesses through the
licensed search API ("site:tiktok.com plumber Leeds"), reads each profile within the platform
rules (see `app.agents.scout.client`), and turns it into a lead through `profile_leads`: no
website of its own → `profile_without_site`; a linked site that is broken or outdated →
`broken_or_outdated_site`; a working site → skipped. Bio emails, phones and links travel with
the lead; Contact Enrichment verifies the email or falls back to a DM draft.

Its leads are profiles, not posts: a business account with no website is a standing need with
no post time, so the 8-hour post rule does not apply to them; any post URL that reaches the
runner is still held to it. Coverage: every 6 hours, 2 searches per run, rotating platform
fastest.
"""

from __future__ import annotations

import logging
from typing import Any, ClassVar

from app.agents.discovery.base import RawLead, SourceContext, industry_keywords
from app.agents.discovery.proactive_triggers.local_sites import (
    CITIES,
    TRADE_KEYWORDS_BY_LANG,
)
from app.agents.discovery.profile_leads import expand_link_hub, lead_text, profile_lead
from app.agents.scout import parsers
from app.agents.scout.client import ScoutClient
from app.agents.scout.parsers import Profile
from app.services.locale import COUNTRY_DEFAULT_LANGUAGE

__all__ = ["ScoutProfilesSource", "lead_text", "relevant"]

logger = logging.getLogger(__name__)

SITE_FILTER = {
    "tiktok": "site:tiktok.com/@",
    "youtube": "site:youtube.com/@",
    "instagram": "site:instagram.com",
    "linktree": "site:linktr.ee",
}
DEFAULT_PLATFORMS = ["tiktok", "youtube", "instagram", "linktree"]


def _stem(trade: str) -> str:
    """'plumber' → 'plum', 'roofing contractor' → 'roof', 'rørlegger' → 'rørl'."""
    word = (trade.split() or [""])[0].casefold()
    return word[:4] if len(word) >= 4 else word


def relevant(p: Profile, trade: str) -> bool:
    """The account itself must look like the trade: in its handle, its name, or a real bio.

    Drops news, schools and fans that merely posted about the trade. A bio that came from a
    post's search snippet (`from_post`) describes the post, so it does not count.
    """
    stem = _stem(trade)
    if not stem:
        return True
    texts = [p.username.replace(".", " ").replace("_", " "), p.full_name]
    if not p.extra.get("from_post"):
        texts.append(p.bio)
    return any(stem in t.casefold() for t in texts if t)


class ScoutProfilesSource:
    key: ClassVar[str] = "scout_profiles"
    label: ClassVar[str] = "Scout: creator & business profiles"
    description: ClassVar[str] = (
        "TikTok, YouTube, Instagram and Linktree profiles of local businesses with no website "
        "or a broken/outdated one; bio emails, phones and links extracted."
    )
    integration: ClassVar[str] = "serper"
    default_enabled: ClassVar[bool] = True
    default_schedule_minutes: ClassVar[int] = 360
    constraints: ClassVar[str] = (
        "Profiles found via the licensed search API. Pages read only where robots.txt allows "
        "(TikTok, YouTube, open link-in-bio hosts); Apify for Instagram; Linktree from the "
        "search snippet only; a linked website's homepage through the safe fetcher. No proxies, "
        "no user-agent rotation, no LinkedIn cookie, no email guessing or SMTP probing."
    )
    default_config: ClassVar[dict[str, Any]] = {
        "platforms": DEFAULT_PLATFORMS,
        "queries_per_run": 2,
        "max_profiles": 8,
        "min_followers": 0,
    }

    def queries(self, ctx: SourceContext) -> list[tuple[str, str, str, str, str]]:
        """(platform, query, country, language, trade), rotating platform fastest."""
        wanted = set(ctx.settings.social_platform_list)
        platforms = [
            p
            for p in ctx.config.get("platforms") or DEFAULT_PLATFORMS
            if p in SITE_FILTER and p in wanted
        ]
        industry = ctx.runtime.active_industry
        countries = [c for c in (ctx.runtime.target_countries or ["GB", "US"]) if c in CITIES]
        out: list[tuple[str, str, str, str, str]] = []
        for c in countries:
            lang = COUNTRY_DEFAULT_LANGUAGE.get(c, "en")
            if industry == "home_services":
                trades = TRADE_KEYWORDS_BY_LANG.get(lang, TRADE_KEYWORDS_BY_LANG["en"])
            else:
                trades = industry_keywords(industry)[:8]
            for city in CITIES[c]:
                for t in trades:
                    for p in platforms:
                        out.append((p, f"{SITE_FILTER[p]} {t} {city}", c, lang, t))
        return out

    async def fetch(self, ctx: SourceContext) -> list[RawLead]:
        queries = self.queries(ctx)
        if not queries:
            return []
        per_run = int(ctx.config.get("queries_per_run", 2))
        cursor = int(ctx.state.get("cursor", 0)) % len(queries)
        ctx.state["cursor"] = cursor + per_run
        client = ScoutClient(ctx.session, ctx.adapters, ctx.settings)
        max_profiles = int(ctx.config.get("max_profiles", 8))
        min_followers = int(ctx.config.get("min_followers", 0))
        stats = ctx.state.setdefault("stats", {})
        leads: list[RawLead] = []
        seen: set[tuple[str, str]] = set()
        for i in range(per_run):
            platform, query, country, lang, trade = queries[(cursor + i) % len(queries)]
            results = await ctx.adapters.search.search(
                ctx.session, query, agent="discovery", country=country, language=lang, count=10
            )
            for r in results:
                if len(seen) >= max_profiles:
                    break
                username = parsers.username_from_url(platform, r.url)
                if not username or (platform, username.lower()) in seen:
                    continue
                seen.add((platform, username.lower()))
                profile = await client.profile(platform, username, hint=r)
                if profile is None:
                    continue
                await expand_link_hub(client, profile)
                stats[platform] = int(stats.get(platform, 0)) + 1
                if not relevant(profile, trade):
                    continue
                if profile.follower_count < min_followers:
                    continue
                city = next((c for c in CITIES.get(country, []) if query.endswith(c)), "")
                lead = await profile_lead(
                    ctx, profile, prefix="scout", query=query, country=country, lang=lang,
                    city=city, extra={"search_title": r.title, "provider": "scout"},
                )  # fmt: skip
                if lead is not None:
                    leads.append(lead)
        return leads
