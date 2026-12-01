"""Profile leads (Scout and Instagram) and Facebook public groups, with recorded responses."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.adapters.fetcher import SafeFetcher
from app.adapters.search import SearchResult
from app.agents.discovery.base import SourceContext
from app.agents.discovery.profile_leads import is_seller, profile_lead
from app.agents.discovery.sources import social_apify
from app.agents.discovery.sources.social_apify import ApifyFacebookSource, ApifyInstagramSource
from app.agents.scout.parsers import Profile
from app.config import Settings
from app.db.models import TriggerType
from app.db.session import session_scope
from app.services import runtime_settings

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("db")]

MODERN = (
    '<html><head><meta name="viewport" content="width=device-width, initial-scale=1">'
    "<title>Bloom</title></head><body><h1>Bloom Florist</h1></body></html>"
)
OLD = (
    "<html><head><title>Cakes</title></head><body><table width=600><tr><td><table><tr><td>"
    "Welcome</td></tr></table></td></tr></table><table width=600><tr><td>x</td></tr></table>"
    "<marquee>Copyright 2009</marquee></body></html>"
)
PAGES = {
    "https://bloomflorist.example/": (200, MODERN),
    "http://oldcakes.example/": (200, OLD),
    "https://gone.example/": (500, "error"),
}


def _fetcher() -> SafeFetcher:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        status, body = PAGES.get(str(request.url), (404, "nope"))
        return httpx.Response(status, text=body, headers={"content-type": "text/html"})

    return SafeFetcher("TestBot/1.0", transport=httpx.MockTransport(handler), min_interval_s=0)


class FakeSearch:
    name = "fake"

    def __init__(self, results: list[SearchResult]) -> None:
        self.results, self.queries = results, []

    async def search(self, session: Any, query: str, **kw: Any) -> list[SearchResult]:
        self.queries.append(query)
        return self.results


class FakeAdapters:
    def __init__(self, search: FakeSearch | None = None) -> None:
        self.fetcher = _fetcher()
        self.search = search or FakeSearch([])


async def _ctx(s: Any, config: dict[str, Any], adapters: Any = None) -> SourceContext:
    rs = await runtime_settings.load(s)
    rs.target_countries, rs.active_industry = ["GB"], "home_services"
    settings = Settings(_env_file=None, data_dir=Path("./.test-data"))  # type: ignore[call-arg]
    return SourceContext(s, adapters or FakeAdapters(), settings, rs, config)


def _profile(**kw: Any) -> Profile:
    base = {"platform": "instagram", "username": "bloom", "profile_url": "https://www.instagram.com/bloom/",
            "full_name": "Bloom Florist", "bio": "Flowers for every day", "follower_count": 900}  # fmt: skip
    return Profile(**(base | kw))


@pytest.mark.parametrize(
    ("website", "expected"),
    [
        ("", TriggerType.PROFILE_WITHOUT_SITE),
        ("https://bloomflorist.example/", None),  # a working site: no need to show
        ("http://oldcakes.example/", TriggerType.BROKEN_OR_OUTDATED_SITE),
        ("https://gone.example/", TriggerType.BROKEN_OR_OUTDATED_SITE),
    ],
)
async def test_profile_with_a_website_is_judged_by_that_site(
    website: str, expected: TriggerType | None
) -> None:
    async with session_scope() as s:
        lead = await profile_lead(
            await _ctx(s, {}), _profile(website=website), prefix="instagram",
            query="#londonflorist", country="GB", lang="en", city="London",
        )  # fmt: skip
    if expected is None:
        assert lead is None
        return
    assert lead is not None and lead.trigger_type == expected
    assert lead.business is not None and lead.business.country_hint == "GB"
    assert lead.business.address == "London"
    if expected == TriggerType.BROKEN_OR_OUTDATED_SITE:
        assert lead.business.website == website and lead.business.has_website is True
        assert lead.evidence_data["site_status"] in ("broken", "outdated")


async def test_snippet_only_profile_is_not_called_siteless_without_a_domain_check() -> None:
    """A page that could not be read (only a search snippet) says nothing about a website:
    the business's own domain is checked first."""
    PAGES["https://bloomflorist.co.uk/"] = (200, MODERN)  # names "Bloom Florist"
    async with session_scope() as s:
        ctx = await _ctx(s, {})
        has_site = await profile_lead(
            ctx, _profile(via="search"), prefix="scout", query="q", country="GB", lang="en"
        )
        none = await profile_lead(
            ctx, _profile(via="search", username="nosite", full_name="Zed Quill Cakes"),
            prefix="scout", query="q", country="GB", lang="en",
        )  # fmt: skip
    assert has_site is None  # its own working site was found
    assert none is not None and none.trigger_type == TriggerType.PROFILE_WITHOUT_SITE
    assert none.evidence_data["domain_check"] == "none found"
    assert "no website found for the business name" in (none.text or "")


def test_designers_and_marketers_are_never_leads() -> None:
    assert is_seller(_profile(bio="Web designer helping small brands grow"))
    assert is_seller(_profile(username="studio_logo_design", bio=""))
    assert is_seller(_profile(bio="", extra={"business_category": "Digital marketing agency"}))
    assert not is_seller(_profile(bio="Wedding cakes in Leeds. DM to order"))


async def test_instagram_reads_new_owners_profiles_once(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_run(ctx: Any, actor: str, actor_input: dict[str, Any], **kw: Any) -> Any:
        calls.append((actor, actor_input))
        if "hashtag" in actor:
            return [{"ownerUsername": "Bloom"}, {"ownerUsername": "bloom"}, {"ownerUsername": "tiny"},
                    {"ownerUsername": "webby"}, {"ownerUsername": "secret"}]  # fmt: skip
        return [
            {"username": "bloom", "fullName": "Bloom Florist", "biography": "Flowers, London",
             "followersCount": 900, "externalUrl": ""},
            {"username": "tiny", "biography": "hi", "followersCount": 12},
            {"username": "webby", "biography": "Web designer for small brands", "followersCount": 5000},
            {"username": "secret", "private": True, "followersCount": 5000},
        ]  # fmt: skip

    monkeypatch.setattr(social_apify, "_run", fake_run)
    async with session_scope() as s:
        ctx = await _ctx(s, {"niches": ["florist"], "profiles_per_run": 8})
        leads = await ApifyInstagramSource().fetch(ctx)
        assert calls[0][1]["hashtags"][0].endswith("florist")
        assert calls[1][1] == {"usernames": ["bloom", "tiny", "webby", "secret"]}
        assert [x.source_item_id for x in leads] == ["profile:instagram:bloom"]
        assert leads[0].trigger_type == TriggerType.PROFILE_WITHOUT_SITE
        # the same owners are not paid for twice
        calls.clear()
        assert await ApifyInstagramSource().fetch(ctx) == []
        assert len(calls) == 1  # hashtag run only; no profile run for known owners


async def test_facebook_finds_public_groups_and_drops_silent_ones(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fresh = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    runs: list[str] = []

    async def fake_run(ctx: Any, actor: str, actor_input: dict[str, Any], **kw: Any) -> Any:
        url = actor_input["startUrls"][0]["url"]
        runs.append(url)
        if "leedsbiz" in url:
            return [{"postId": "p1", "url": "https://www.facebook.com/groups/leedsbiz/posts/p1",
                     "text": "Can anyone recommend someone to build a website for my salon?",
                     "time": fresh, "groupTitle": "Leeds Small Business"}]  # fmt: skip
        return []

    monkeypatch.setattr(social_apify, "_run", fake_run)
    search = FakeSearch(
        [
            SearchResult(
                title="Leeds Small Business", url="https://www.facebook.com/groups/leedsbiz/"
            ),
            SearchResult(title="Quiet", url="https://m.facebook.com/groups/quietgroup/posts/9"),
            SearchResult(title="Feed", url="https://www.facebook.com/groups/feed/"),
            SearchResult(title="Page", url="https://www.facebook.com/somepage"),
        ]
    )
    async with session_scope() as s:
        ctx = await _ctx(s, {"max_items": 7}, FakeAdapters(search))
        source = ApifyFacebookSource()
        leads = []
        for _ in range(8):
            leads += await source.fetch(ctx)
    assert search.queries[0].startswith("site:facebook.com/groups ")
    assert [x.source_item_id for x in leads].count("facebook:p1") >= 1
    lead = next(x for x in leads if x.source_item_id == "facebook:p1")
    assert "Leeds Small Business" in (lead.text or "")
    groups = ctx.state["groups"]
    assert "https://www.facebook.com/groups/leedsbiz/" in groups
    assert "https://www.facebook.com/groups/feed/" not in groups
    # three empty runs in a row: the quiet (private or dead) group is no longer scraped
    assert "https://www.facebook.com/groups/quietgroup/" not in groups
    assert runs.count("https://www.facebook.com/groups/quietgroup/") == 3
