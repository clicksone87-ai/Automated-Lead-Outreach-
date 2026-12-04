"""AI-designed website page: everything active or external is removed, the real logo goes in,
and a page showing facts we do not have is rejected. No live calls."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.adapters.claude import DesignUnavailableError
from app.adapters.design import DesignLLM
from app.adapters.llm import LLMOutputError, LLMRequest
from app.agents.website_builder import ai_design
from app.agents.website_builder.agent import WebsiteBuilderAgent
from app.agents.website_builder.content import SiteCopy, SiteFacts, SiteService
from app.orchestrator.budget import BudgetExceededError

FACTS = SiteFacts(
    name="Big Tree", trade="clothes", city="Ordu", country="TR", language="en",
    services_hint=["website"], phone="+90 555 066 2434", email="info@bigtree.example",
    address="15/55 Ordu Caddesi",
)  # fmt: skip
COPY = SiteCopy(
    headline="Big Tree – Quality Clothing in Ordu", subheadline="Stylish apparel for families.",
    cta="Call us", services=[SiteService(title="Family wear", description="Clothes for all.")],
    about="Big Tree sells clothing on Ordu Caddesi.", areas=["Ordu"], seo_title="Big Tree",
    seo_description="Clothing in Ordu.",
)  # fmt: skip
LOGO = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10"/></svg>'


def _page(body: str, head: str = "") -> str:
    return f"<!doctype html><html><head>{head}</head><body>{body}</body></html>"


GOOD = _page(
    "<header><!--LOGO--><a href='#contact'>Contact</a></header>"
    "<h1>Big Tree – Quality Clothing in Ordu</h1><section id='process'><b>01</b> Call "
    "<b>02</b> Visit <b>03</b> Wear</section>"
    "<a href='tel:+905550662434'>+90 555 066 2434</a> <a href='mailto:info@bigtree.example'>"
    "info@bigtree.example</a><footer>© 2026 Big Tree</footer>",
    "<style>.hero{background:linear-gradient(#fff,#eee)}</style>",
)


def test_everything_active_or_external_is_removed() -> None:
    raw = _page(
        "<!--LOGO--><h1 onclick='x()'>Big Tree</h1><script>alert(1)</script>"
        "<iframe src='https://evil.example'></iframe><img src='https://cdn.example/a.png'>"
        "<a href='https://evil.example'>out</a><a href='javascript:alert(1)'>js</a>"
        "<form action='https://evil.example'><input></form>"
        "<div style=\"background:url('https://cdn.example/b.png')\">x</div>"
        "<svg><foreignObject><p>hi</p></foreignObject><use href='#a'/></svg>",
        "<link rel='stylesheet' href='https://fonts.example/c.css'>"
        "<style>@import url('https://fonts.example/d.css'); .a{background:url(https://x/y.png)}"
        "</style><meta http-equiv='refresh' content='0;url=https://evil.example'>",
    )
    out = ai_design.sanitize_page(raw, logo_svg=LOGO, title="Big Tree", banner="<div>Preview</div>")
    low = out.lower()
    for bad in ("<script", "<iframe", "<img", "<form", "<input", "onclick", "javascript:",
                "https://", "@import", "foreignobject", "http-equiv"):  # fmt: skip
        assert bad not in low, bad
    assert 'href="#a"' in out  # an in-document SVG reference stays
    assert "<rect" in out and 'content="noindex, nofollow"' in out
    assert "<div>Preview</div>" in out


def test_a_page_with_only_verified_facts_passes() -> None:
    page = ai_design.build_page(GOOD, facts=FACTS, copy=COPY, logo_svg=LOGO, notice="Preview",
                                agency="Clicksone", designs=["ai", "classic"])  # fmt: skip
    assert page.problems == []
    assert 'href="tel:+905550662434"' in page.html


@pytest.mark.parametrize(
    ("extra", "problem"),
    [
        ("<p>Serving Ordu since 1998</p>", "unverified number: 1998"),
        ("<p>Open 24/7</p>", "unverified number: 24/7"),
        ("<p>Over 500 happy customers</p>", "unverified number: 500"),
        ("<a href='mailto:sales@other.example'>sales@other.example</a>", "unverified email"),
    ],
)
def test_invented_facts_reject_the_page(extra: str, problem: str) -> None:
    raw = GOOD.replace("</body>", extra + "</body>")
    page = ai_design.build_page(raw, facts=FACTS, copy=COPY, logo_svg=LOGO, notice="Preview",
                                agency="Clicksone", designs=["ai"])  # fmt: skip
    assert any(p.startswith(problem) for p in page.problems), page.problems


def test_template_switchers_are_renumbered(tmp_path: Path) -> None:
    ribbon = ('<div role="note"><nav aria-label="Design"><a href="/">1</a>'
              '<a href="/design/bold/">2</a></nav></div>')  # fmt: skip
    for d in ("classic", "bold"):
        (tmp_path / "design" / d).mkdir(parents=True)
        (tmp_path / "design" / d / "index.html").write_text(_page(ribbon), encoding="utf-8")
    ai_design.relink_ribbons(tmp_path, ["ai", "classic", "bold"])
    html = (tmp_path / "design" / "bold" / "index.html").read_text(encoding="utf-8")
    assert 'href="/"' in html and 'href="/design/classic/"' in html
    assert 'href="/design/bold/"' in html and 'aria-current="page"' in html
    assert ">3</a>" in html  # three designs listed: the AI page and the two templates


class _Provider:
    def __init__(self, name: str, result: Any) -> None:
        self.name, self.result, self.calls = name, result, 0

    async def write(self, session: Any, request: LLMRequest) -> str:
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        return str(self.result)

    async def structured(self, session: Any, request: LLMRequest, schema: Any) -> Any:
        return await self.write(session, request)


@pytest.fixture(autouse=True)
def _no_provider_log(monkeypatch: pytest.MonkeyPatch) -> None:
    async def nothing(*_: Any) -> None:
        return None

    monkeypatch.setattr("app.adapters.design.quota.record_provider_error", nothing)


async def test_claude_first_then_openai() -> None:
    claude = _Provider("claude", DesignUnavailableError("claude HTTP 529"))
    openai = _Provider("openai", "<html></html>")
    out = await DesignLLM([claude, openai]).write(None, LLMRequest(agent="a", task="t"))  # type: ignore[arg-type]
    assert out == "<html></html>" and claude.calls == 1 and openai.calls == 1


async def test_budget_stops_the_chain() -> None:
    claude = _Provider("claude", BudgetExceededError("global:daily", 4.0, 4.0, 0.5))
    openai = _Provider("openai", "<html></html>")
    with pytest.raises(BudgetExceededError):
        await DesignLLM([claude, openai]).write(None, LLMRequest(agent="a", task="t"))  # type: ignore[arg-type]
    assert openai.calls == 0


async def test_unusable_output_from_all_is_an_output_error() -> None:
    providers = [
        _Provider("claude", LLMOutputError("bad")),
        _Provider("openai", LLMOutputError("bad")),
    ]
    with pytest.raises(LLMOutputError):
        await DesignLLM(providers).write(None, LLMRequest(agent="a", task="t"))  # type: ignore[arg-type]


def _template_site(tmp: Path) -> Path:
    ribbon = '<div role="note"><nav aria-label="Design"><a href="/">1</a></nav></div>'
    (tmp / "index.html").write_text(_page(ribbon + "<h1>Template</h1>"), encoding="utf-8")
    for d in ("classic", "bold", "minimal"):
        (tmp / "design" / d).mkdir(parents=True)
        (tmp / "design" / d / "index.html").write_text(_page(ribbon), encoding="utf-8")
    return tmp


def _ctx(designer: Any) -> Any:
    return SimpleNamespace(
        adapters=SimpleNamespace(designer=designer),
        settings=SimpleNamespace(
            ai_website_design=True,
            design_library_dir=Path("no-library"),
            pexels_api_key=None,
            pixabay_api_key=None,
        ),
        session=None,
    )


async def _no_photos(*a: Any, **k: Any) -> list[Any]:
    return []


async def _run(tmp: Path, designer: Any, photos: Any = _no_photos) -> dict[str, Any]:
    lead = SimpleNamespace(id="lead-1", pipeline_state={})
    content = {"preview": {"notice": "Preview", "agency": "Clicksone"}}
    return await WebsiteBuilderAgent(photo_finder=photos)._ai_page(
        _ctx(designer), lead, facts=FACTS, copy=COPY, colours=["#123456"], fonts=[],  # type: ignore[arg-type]
        logo_svg=LOGO, content=content, site=tmp,
    )  # fmt: skip


async def test_the_ai_page_becomes_the_home_page(tmp_path: Path) -> None:
    site = _template_site(tmp_path)
    result = await _run(site, _Provider("claude", GOOD))
    assert result["used"] is True
    home = (site / "index.html").read_text(encoding="utf-8")
    assert "Quality Clothing in Ordu" in home and "<rect" in home
    assert (site / "design" / "ai" / "index.html").exists()
    assert "/design/classic/" in (site / "design" / "bold" / "index.html").read_text(
        encoding="utf-8"
    )


async def test_a_page_with_invented_facts_keeps_the_templates(tmp_path: Path) -> None:
    site = _template_site(tmp_path)
    invented = GOOD.replace("</body>", "<p>Trusted since 1998</p></body>")
    result = await _run(site, _Provider("claude", invented))
    assert result["used"] is False and result["reason"] == "unverified facts"
    assert "<h1>Template</h1>" in (site / "index.html").read_text(encoding="utf-8")


async def test_only_our_downloaded_photos_appear_with_paths_for_each_page(tmp_path: Path) -> None:
    from app.services.stock_photos import Photo  # noqa: PLC0415

    site = _template_site(tmp_path)
    (site / "images").mkdir()
    (site / "images" / "hero.jpg").write_bytes(b"jpg")
    hero = Photo(
        "hero", "images/hero.jpg", "Boiler service", 1800, 1000, "by", '"Boiler" by Ann (BY 2.0)'
    )

    async def finder(*a: Any, **k: Any) -> list[Any]:
        return [hero]

    page = GOOD.replace(
        "</header>",
        '</header><img src="photo:hero" class="hero-img" alt="x">'
        '<img src="https://cdn.example/stock.jpg"><img src="photo:unknown">',
    )

    class Seen(_Provider):
        task = ""

        async def write(self, session: Any, request: LLMRequest) -> str:
            Seen.task = request.task
            return page

    result = await _run(site, Seen("gemini", None), photos=finder)
    assert result["used"] is True and result["photos"][0]["slot"] == "hero"
    assert 'src="photo:hero"' in Seen.task  # the designer is told exactly how to use it
    home = (site / "index.html").read_text(encoding="utf-8")
    ai = (site / "design" / "ai" / "index.html").read_text(encoding="utf-8")
    assert 'src="images/hero.jpg"' in home and 'src="../../images/hero.jpg"' in ai
    assert "cdn.example" not in home and "photo:unknown" not in home and home.count("<img") == 1
    assert "Photos: &quot;Boiler&quot; by Ann (BY 2.0)" in home  # the licence asks for a credit


async def test_a_page_with_an_invented_detail_is_designed_once_more(tmp_path: Path) -> None:
    site = _template_site(tmp_path)
    invented = GOOD.replace("</body>", "<p>Call 0113 000 000</p></body>")

    class SecondTimeRight(_Provider):
        tasks: list[str] = []

        async def write(self, session: Any, request: LLMRequest) -> str:
            self.calls += 1
            self.tasks.append(request.task)
            return invented if self.calls == 1 else GOOD

    provider = SecondTimeRight("gemini", None)
    result = await _run(site, provider)
    assert result["used"] is True and provider.calls == 2
    assert "0113 000 000" in provider.tasks[1] and "REJECTED" in provider.tasks[1]
    assert "0113 000 000" not in (site / "index.html").read_text(encoding="utf-8")


async def test_no_designer_or_no_budget_keeps_the_templates(tmp_path: Path) -> None:
    site = _template_site(tmp_path)
    assert (await _run(site, None))["used"] is False
    over = _Provider("claude", BudgetExceededError("global:daily", 4.0, 4.0, 0.5))
    assert (await _run(site, over))["used"] is False
    assert "<h1>Template</h1>" in (site / "index.html").read_text(encoding="utf-8")
