"""Free design quality: the in-house logos differ per business, the model's logo wording is drawn
in the bundled typefaces, the AI page gets its fonts and Gemini works as the free designer."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

from app.adapters import gemini as gemini_mod
from app.adapters.claude import DesignUnavailableError
from app.adapters.gemini import GeminiDesigner, GeminiLLM
from app.adapters.llm import LLMRequest
from app.agents.branding import studio, typefaces
from app.agents.branding.logos import SVG_NS, outline_text, sanitize_svg, text_matches
from app.agents.website_builder import ai_design
from app.agents.website_builder.content import SiteCopy, SiteFacts, SiteService
from app.orchestrator.quota import FreeQuotaExceededError


def test_every_bundled_typeface_loads_and_covers_latin_names() -> None:
    for key in typefaces.FACES:
        assert typefaces.covers(key, "Café Zürich Łódź"), key
    for mood, keys in typefaces.MOODS.items():
        assert set(keys) <= set(typefaces.FACES), mood


def test_businesses_get_different_logos_and_one_business_always_the_same() -> None:
    looks = set()
    for i in range(40):
        made = studio.specs("Hub City Plumbing", industry="home_services", colours=[],
                            seed=f"lead-{i}", language="en")  # fmt: skip
        looks.add(tuple((s.concept_name, s.font_family, s.palette[0]) for s in made.values()))
        for spec in made.values():
            assert "<path" in sanitize_svg(spec.svg) and sanitize_svg(spec.mark_svg or "")
    assert len(looks) >= 30  # rarely the same combination twice
    a = studio.specs("Acme", industry="x", colours=[], seed="same", language="en")
    b = studio.specs("Acme", industry="x", colours=[], seed="same", language="en")
    assert a == b


def test_each_lead_gets_three_different_typefaces() -> None:
    made = studio.specs("Maison Belle Salon", industry="beauty", colours=[], seed="s1",
                        language="en")  # fmt: skip
    assert len({s.font_family for s in made.values()}) == 3


def test_model_text_in_a_bundled_typeface_is_outlined() -> None:
    svg = sanitize_svg(
        f'<svg xmlns="{SVG_NS}" viewBox="0 0 400 160"><g fill="#123456">'
        '<text x="200" y="90" font-family="\'Montserrat\', sans-serif" font-weight="800" '
        'font-size="40" text-anchor="middle">Oakfield</text></g>'
        '<text x="10" y="150" font-family="Comic Sans MS" font-size="12">Roofing</text></svg>'
    )
    assert text_matches(svg, "Oakfield Roofing") == "exact"
    out = outline_text(svg)
    assert sanitize_svg(out)
    assert "Oakfield" not in out and "<path" in out  # drawn from the bundled Montserrat
    assert "Roofing" in out  # an unknown font is left as text
    assert 'xmlns=""' not in out


def test_text_with_letter_positions_is_left_alone() -> None:
    svg = sanitize_svg(
        f'<svg xmlns="{SVG_NS}" viewBox="0 0 400 160"><text x="10" y="90" '
        'font-family="Outfit"><tspan x="10">A</tspan><tspan x="40">B</tspan></text></svg>'
    )
    assert outline_text(svg) == svg


FACTS = SiteFacts(name="Oakfield Roofing", trade="roofing", city="Leeds", country="GB",
                  language="en", services_hint=["website"], phone="0113 496 0000")  # fmt: skip
COPY = SiteCopy(
    headline="Roof repairs in Leeds", subheadline="Repairs and new roofs.", cta="Call us",
    services=[SiteService(title=f"Service {i}", description="Work.") for i in range(4)],
    about="A roofing company in Leeds.", seo_title="Oakfield Roofing", seo_description="Roofs.",
)  # fmt: skip


def test_the_page_gets_its_fonts_and_numbered_services_are_not_claims() -> None:
    style = ai_design.style_for("lead-9", "roofing", "'Playfair Display', Georgia, serif")
    assert style.heading.family == "Playfair Display"  # the logo's typeface leads
    assert style.direction in ai_design.MOOD_DIRECTIONS["sturdy"]
    task = ai_design.design_task(FACTS, COPY, colours=[], fonts=[], has_logo=False, style=style)
    assert "Playfair Display" in task and ai_design.DIRECTIONS[style.direction] in task
    raw = ("<!doctype html><html><head><style>h1{font-family:'Playfair Display'}</style></head>"
           "<body><h1>Oakfield Roofing</h1><b>01</b> Repairs <b>02</b> Roofs <b>03</b> Flat "
           "<b>04</b> Gutters <a href='tel:01134960000'>Call 0113 496 0000</a></body></html>")  # fmt: skip
    page = ai_design.build_page(raw, facts=FACTS, copy=COPY, logo_svg="", notice="Preview",
                                agency="Clicksone", designs=["ai"], faces=style.faces)  # fmt: skip
    assert page.problems == []
    assert "@font-face{font-family:'Playfair Display'" in page.html
    assert "data:font/ttf;base64," in page.html
    five = ai_design.build_page(raw.replace("<b>04</b>", "<b>05</b>"), facts=FACTS, copy=COPY,
                                logo_svg="", notice="P", agency="C", designs=["ai"])  # fmt: skip
    assert five.problems == ["unverified number: 05"]
    promise = ai_design.build_page(raw.replace("Gutters", "Quality Guaranteed"), facts=FACTS,
                                   copy=COPY, logo_svg="", notice="P", agency="C", designs=["ai"])  # fmt: skip
    assert promise.problems == ["unverified promise: Guaranteed"]


@dataclass
class _Calls:
    bodies: list[dict[str, Any]]


@pytest.fixture
def free_quota(monkeypatch: pytest.MonkeyPatch) -> None:
    async def consume(*a: Any, **k: Any) -> object:
        return object()

    async def nothing(*a: Any, **k: Any) -> bool:
        return False

    monkeypatch.setattr(gemini_mod.quota, "consume", consume)
    monkeypatch.setattr(gemini_mod.quota, "refund", nothing)
    monkeypatch.setattr(gemini_mod.quota, "model_exhausted", nothing)


def _gemini(handler: Any) -> GeminiLLM:
    return GeminiLLM("k", text_model="lite", vision_model="lite", logo_model="flash",
                     fallback_models=[], rpm=1000,
                     client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))  # fmt: skip


async def test_gemini_writes_a_page_with_the_design_model_and_low_thinking(
    free_quota: None,
) -> None:
    calls = _Calls([])

    def handler(request: httpx.Request) -> httpx.Response:
        import json  # noqa: PLC0415

        calls.bodies.append({"url": str(request.url), **json.loads(request.content)})
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {
                            "parts": [
                                {"text": "thinking", "thought": True},
                                {"text": "<!doctype html><html>"},
                            ]
                        },
                    }
                ]
            },
        )

    designer = GeminiDesigner(_gemini(handler))
    html = await designer.write(None, LLMRequest(agent="website_builder", task="Design it"))  # type: ignore[arg-type]
    assert html == "<!doctype html><html>"
    body = calls.bodies[0]
    assert "/models/flash:" in body["url"]  # the stronger model, not the text one
    assert body["generationConfig"]["responseMimeType"] == "text/plain"
    assert body["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "low"}


async def test_an_empty_answer_moves_on_to_the_next_model(free_quota: None) -> None:
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        model = str(request.url).split("/models/")[1].split(":")[0]
        asked.append(model)
        text = "" if model == "flash" else "<!doctype html><html></html>"
        return httpx.Response(200, json={"candidates": [{"finishReason": "STOP",
                                                         "content": {"parts": [{"text": text}]}}]})  # fmt: skip

    html = await GeminiDesigner(_gemini(handler)).write(
        None,  # type: ignore[arg-type]
        LLMRequest(agent="website_builder", task="Design it"),
    )
    assert html.startswith("<!doctype html>") and asked == ["flash", "lite"]


def _daily_429() -> httpx.Response:
    return httpx.Response(429, json={"error": {"status": "RESOURCE_EXHAUSTED", "details": [
        {"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier",
                         "quotaValue": "20"}]}]}})  # fmt: skip


def _ok(text: str = "<!doctype html><html></html>") -> httpx.Response:
    return httpx.Response(200, json={"candidates": [{"finishReason": "STOP",
                                                     "content": {"parts": [{"text": text}]}}]})  # fmt: skip


async def test_a_used_up_key_hands_the_same_request_to_the_next_key(
    free_quota: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        key = request.headers["x-goog-api-key"]
        model = str(request.url).split("/models/")[1].split(":")[0]
        calls.append((key, model))
        if key == "bad":
            return httpx.Response(400, json={"error": {"status": "INVALID_ARGUMENT",
                "message": "API key not valid. Please pass a valid API key.",
                "details": [{"reason": "API_KEY_INVALID"}]}})  # fmt: skip
        if key == "no-free-tier":  # the live answer for a project without a free tier
            return httpx.Response(403, json={"error": {"status": "PERMISSION_DENIED",
                "message": "The Gemini API free tier is not available for this project."}})  # fmt: skip
        return _daily_429() if key == "k1" else _ok()

    llm = GeminiLLM("k1", text_model="lite", vision_model="lite", logo_model="flash",
                    fallback_models=[], rpm=1000, extra_keys=["bad", "no-free-tier", "k2", "k1"],
                    client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))  # fmt: skip
    req = LLMRequest(agent="website_builder", task="Design it", kind="page")
    assert (await llm.write(None, req)).startswith("<!doctype")  # type: ignore[arg-type]
    assert calls == [("k1", "flash"), ("bad", "flash"), ("no-free-tier", "flash"), ("k2", "flash")]
    calls.clear()
    await llm.write(None, req)  # type: ignore[arg-type]
    assert calls == [("k2", "flash")]  # the used-up and the invalid key are skipped today


async def test_when_every_key_is_used_up_the_next_model_answers(
    free_quota: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def remember(*a: Any, **k: Any) -> None:
        return None

    monkeypatch.setattr(gemini_mod.quota, "save_balance", remember)
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        model = str(request.url).split("/models/")[1].split(":")[0]
        calls.append((request.headers["x-goog-api-key"], model))
        return _daily_429() if model == "flash" else _ok()

    llm = GeminiLLM("k1", text_model="lite", vision_model="lite", logo_model="flash",
                    fallback_models=[], rpm=1000, extra_keys=["k2"],
                    client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))  # fmt: skip
    await llm.write(None, LLMRequest(agent="website_builder", task="Design it", kind="page"))  # type: ignore[arg-type]
    assert calls == [("k1", "flash"), ("k2", "flash"), ("k1", "lite")]


def test_the_daily_cap_grows_with_the_number_of_keys() -> None:
    from app.config import Settings  # noqa: PLC0415
    from app.orchestrator.quota import quotas  # noqa: PLC0415

    s = Settings(
        gemini_api_key="main",
        gemini_api_keys="a, b,main,",
        gemini_daily_request_cap=100,
        _env_file=None,
    )  # type: ignore[call-arg]
    assert s.gemini_extra_keys == ["a", "b", "main"] and s.gemini_key_count == 3
    assert quotas(s)["gemini"].cap == 300


async def test_gemini_quota_used_up_hands_over_to_the_next_designer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def used_up(*a: Any, **k: Any) -> object:
        raise FreeQuotaExceededError("gemini:heavy", 1, 1, 1)

    monkeypatch.setattr(gemini_mod.quota, "consume", used_up)

    async def no(*a: Any, **k: Any) -> bool:
        return False

    monkeypatch.setattr(gemini_mod.quota, "model_exhausted", no)
    designer = GeminiDesigner(_gemini(lambda r: httpx.Response(500)))

    class Spec(BaseModel):
        a: str

    with pytest.raises(DesignUnavailableError):
        await designer.write(None, LLMRequest(agent="website_builder", task="x"))  # type: ignore[arg-type]
    with pytest.raises(DesignUnavailableError):
        await designer.structured(None, LLMRequest(agent="branding", task="x", kind="logo"), Spec)  # type: ignore[arg-type]
