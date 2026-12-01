"""Leads from a public profile, shared by Scout (search-found profiles) and Instagram (Apify).

A profile with no website of its own is a `profile_without_site` lead. A profile that links its
own website gets that site checked at once (homepage only, through the safe fetcher): a broken
or outdated site is a `broken_or_outdated_site` lead with the site as the contact route, and a
working site is skipped. Accounts selling design, web or marketing services are competitors,
never leads.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from app.adapters.fetcher import FetchError
from app.agents.discovery.base import RawBusiness, RawLead, SourceContext
from app.agents.discovery.proactive_triggers.signals import (
    SiteHealth,
    classify_site,
    domain_candidates,
    page_mentions_business,
)
from app.agents.scout import parsers
from app.agents.scout.client import ScoutClient
from app.agents.scout.parsers import Profile
from app.db.models import EvidenceKind, TriggerType

SELLER = re.compile(
    r"\b(web ?design(er|ers|s)?|web ?develop(er|ers|ment)|websites? (design|built|for)|"
    r"logo ?design(er|ers|s)?|graphic ?design(er|ers)?|brand(ing)? (agency|studio|designer)|"
    r"seo (expert|agency|services|specialist|consultant)|digital marketing|marketing agency|"
    r"social media (manager|marketing|agency)|wordpress (developer|expert)|"
    r"shopify (expert|developer)|ui ?/? ?ux)\b",
    re.I,
)
# Only these site states are a need we can show; "unreachable" may be our own network.
NEEDS_WORK = ("broken", "outdated")


def is_seller(p: Profile) -> bool:
    """The account offers what we offer (a designer, developer or marketer)."""
    handle = p.username.replace(".", " ").replace("_", " ")
    category = str(p.extra.get("business_category") or "")
    return bool(SELLER.search(" ".join((p.bio, p.full_name, handle, category))))


def lead_text(p: Profile, query: str, site: SiteHealth | None = None) -> str:
    label = parsers.LABELS.get(p.platform, p.platform)
    found = f"{label} profile @{p.username} ({p.follower_count:,} followers), found for '{query}'."
    if site:
        status = f"Website {p.website}: {site.status} ({', '.join(site.signals) or 'no details'})."
    elif p.via == "search":
        status = "Profile page not readable; no website found for the business name."
    else:
        status = "No website linked."
    parts = [
        f"{found} {status}",
        f"Bio: {p.bio.strip()}" if p.bio.strip() else "",
        f"Email in bio: {p.email}" if p.email else "",
        f"Phone in bio: {p.phone}" if p.phone else "",
        ("Links: " + ", ".join(p.links[:8])) if p.links else "",
    ]
    return "\n".join(x for x in parts if x)


async def expand_link_hub(client: ScoutClient, p: Profile) -> None:
    """A bio pointing at bio.link / lnk.bio / ... often holds the email and website."""
    hub = next((lk for lk in p.links if parsers.is_link_hub(lk)), None)
    if not hub or (p.email and p.website):
        return
    page = await client.link_hub(hub)
    if page is None:
        return
    p.email = p.email or page.email
    p.phone = p.phone or page.phone
    p.website = p.website or page.website
    p.links = list(dict.fromkeys([*p.links, *page.links]))[:20]


async def find_own_site(ctx: SourceContext, name: str, country: str | None) -> str:
    """A site under a likely domain for the name that names the business, or "". Used when only
    a search snippet was seen: snippets rarely show the profile's website link."""
    for domain in domain_candidates(name, country):
        try:
            page = await ctx.adapters.fetcher.get(f"https://{domain}/")
        except FetchError:
            continue
        if page.ok and page_mentions_business(page.text, name):
            return f"https://{domain}/"
    return ""


async def check_site(ctx: SourceContext, website: str) -> SiteHealth | None:
    """The homepage's state, or None when it may not or could not be read."""
    url = website if website.startswith(("http://", "https://")) else f"https://{website}"
    try:
        page = await ctx.adapters.fetcher.get(url)
    except FetchError:  # includes a robots.txt refusal
        return None
    return classify_site(page.status_code, page.text, page.final_url)


async def profile_lead(
    ctx: SourceContext,
    p: Profile,
    *,
    prefix: str,
    query: str,
    country: str | None,
    lang: str | None,
    city: str = "",
    extra: dict[str, Any] | None = None,
) -> RawLead | None:
    """The lead this profile is, or None (a seller, or a working website)."""
    if is_seller(p):
        return None
    if not p.website and p.via == "search":
        # Only the search snippet was seen (the page may not be read), so "no website" is not
        # known yet: look for the business's own site before claiming it has none.
        p.website = await find_own_site(ctx, p.full_name or p.username, country)
        p.extra["domain_check"] = "found" if p.website else "none found"
    site: SiteHealth | None = None
    if p.website:
        site = await check_site(ctx, p.website)
        if site is None or site.status not in NEEDS_WORK:
            return None
    name = p.full_name or p.username
    label = parsers.LABELS.get(p.platform, p.platform)
    evidence: dict[str, Any] = {
        "platform": p.platform,
        "handle": p.username,
        "followers": p.follower_count,
        "links": p.links[:20],
        "via": p.via,
        **{k: v for k, v in p.extra.items() if isinstance(v, str | int | bool)},
        **(extra or {}),
    }
    if site is not None:
        evidence |= {"website": p.website, "site_status": site.status, "signals": site.signals}
        host = (urlparse(p.website).hostname or p.website).removeprefix("www.")
        title = f"{name} — website {site.status} ({host}), found on {label}"
    else:
        title = f"{name} — {label} profile, no website"
    return RawLead(
        source_item_id=f"{prefix}:{p.platform}:{p.username.lower()}"[:300],
        source_url=p.profile_url,
        trigger_type=(
            TriggerType.BROKEN_OR_OUTDATED_SITE if site else TriggerType.PROFILE_WITHOUT_SITE
        ),
        title=title,
        text=lead_text(p, query, site),
        author=p.username,
        business=RawBusiness(
            name=name[:200],
            website=p.website or None,
            email=p.email or None,
            phone=p.phone or None,
            address=city or None,
            country_hint=country,
            industry=ctx.runtime.active_industry,
            has_website=site is not None,
        ),
        evidence_kind=EvidenceKind.PAGE,
        evidence_data=evidence,
        language_hint=lang,
    )
