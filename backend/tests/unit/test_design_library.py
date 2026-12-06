"""Our past work as design references: the library is built from the sample folders, the right
kind and tone go with each request to every design model, and each concept gets a brand
board. No live calls; the samples here are generated images."""

from __future__ import annotations

import base64
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image

from app.adapters import openai_design
from app.adapters.claude import _content
from app.adapters.gmail import GmailEmail, SentQuery
from app.adapters.llm import LLMRequest
from app.agents.branding import board, studio
from app.agents.branding.logos import LogoPrompt, sanitize_svg
from app.agents.website_builder import ai_design
from app.services import design_library


def _png(path: Path, size: tuple[int, int], colour: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, colour).save(path)


def _samples(tmp: Path) -> tuple[Path, Path]:
    brand, web = tmp / "Design Samples", tmp / "Websites Samples"
    _png(brand / "gold on black.png", (1400, 1000), "#111111")
    _png(brand / "fresh board.png", (1400, 1000), "#f4f4f0")
    _png(brand / "long page.png", (600, 4000), "#ffffff")  # a web page filed with the brands
    _png(web / "saas.png", (1440, 6000), "#fafafa")
    _png(web / "dark.jpg", (1440, 5000), "#0b1020")
    return brand, web


def test_the_library_is_built_from_the_sample_folders(tmp_path: Path) -> None:
    brand, web = _samples(tmp_path)
    lib = tmp_path / "design-library"
    counts = design_library.build({"brand": brand, "website": web}, lib)
    assert counts == {"brand": 2, "website": 3, "new": 5}
    samples = design_library.load(lib)
    assert {(s.kind, s.tone) for s in samples} == {
        ("brand", "dark"), ("brand", "light"), ("website", "light"), ("website", "dark"),
    }  # fmt: skip
    for s in samples:
        with Image.open(lib / s.file) as im:
            assert im.width <= 1400 and im.height <= 1800  # small references, top of each page
    # building again only processes new samples
    assert design_library.build({"brand": brand, "website": web}, lib)["new"] == 0


def test_references_suit_the_request_and_stay_the_same_for_a_lead(tmp_path: Path) -> None:
    brand, web = _samples(tmp_path)
    lib = tmp_path / "lib"
    design_library.build({"brand": brand, "website": web}, lib)
    dark = design_library.references(lib, "website", "lead-1", tone="dark", count=1)
    with Image.open(__import__("io").BytesIO(dark[0])) as im:
        assert im.getpixel((5, 5))[0] < 40
    assert len(design_library.references(lib, "brand", "lead-1", count=2)) == 2
    assert design_library.references(lib, "website", "x") == design_library.references(
        lib, "website", "x"
    )
    assert design_library.references(tmp_path / "missing", "brand", "x") == []


def test_references_come_from_the_categories_that_suit_the_trade(tmp_path: Path) -> None:
    import json  # noqa: PLC0415

    brand = tmp_path / "brand"
    for i in range(3):
        _png(brand / f"lux{i}.png", (1200, 900), f"#1{i}1{i}1{i}")
        _png(brand / f"bold{i}.png", (1200, 900), f"#a{i}2{i}2{i}")
        _png(brand / f"fresh{i}.png", (1200, 900), f"#f{i}f{i}e{i}")
    lib = tmp_path / "lib"
    design_library.build({"brand": brand, "website": tmp_path / "none"}, lib)
    cats = {f"{c}{i}.png": {"lux": "luxury", "bold": "bold", "fresh": "fresh"}[c]
            for c in ("lux", "bold", "fresh") for i in range(3)}  # fmt: skip
    (lib / "categories.json").write_text(json.dumps(cats), "utf-8")
    assert design_library.summary(lib) == {"brand:bold": 3, "brand:fresh": 3, "brand:luxury": 3}

    def picked(seed: str, categories: tuple[str, ...]) -> list[str]:
        refs = design_library.references(lib, "brand", seed, categories=categories)
        files = {(lib / s.file).read_bytes(): s.category for s in design_library.load(lib)}
        return [files[r] for r in refs]

    assert picked("roofer-1", ("bold", "luxury", "corporate")) == ["bold", "luxury"]
    assert picked("cafe-1", ("fresh",)) == ["fresh", "fresh"]
    # leads of the same trade get different references
    seen = {tuple(design_library.references(lib, "brand", f"l{i}", categories=("bold", "luxury")))
            for i in range(12)}  # fmt: skip
    assert len(seen) > 3


def test_prompts_carry_the_house_style_and_the_reference_note() -> None:
    assert design_library.HOUSE_STYLE_BRAND in LogoPrompt.system(with_samples=False)
    assert design_library.REFERENCE_NOTE in LogoPrompt.system(with_samples=True)
    assert design_library.REFERENCE_NOTE not in LogoPrompt.system(with_samples=False)
    web = ai_design.system(with_samples=True)
    assert design_library.HOUSE_STYLE_WEB in web and design_library.REFERENCE_NOTE in web


def test_paid_design_models_receive_the_reference_images() -> None:
    img = b"\xff\xd8\xff" + b"0" * 50
    request = LLMRequest(agent="branding", task="Design", images=[img])
    blocks = _content(request, "Design")
    assert blocks[0]["type"] == "image" and blocks[0]["source"]["media_type"] == "image/jpeg"
    assert blocks[-1] == {"type": "text", "text": "Design"}
    assert _content(LLMRequest(agent="branding", task="Design"), "Design") == "Design"
    parts = openai_design._user(request)
    assert parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    # the cost estimate counts an image as its token cost, not its base64 length
    big = LLMRequest(agent="b", task="t", images=[b"\xff\xd8" + b"0" * 900_000])
    assert (
        openai_design._prompt_chars([{"role": "user", "content": openai_design._user(big)}]) < 6_000
    )


def test_every_concept_gets_a_brand_board() -> None:
    spec = studio.specs("Oakfield Roofing", industry="roofing", colours=["#8a1c1c"], seed="s",
                        language="en")["icon"]  # fmt: skip
    svg = sanitize_svg(spec.svg)
    html = board.board_html(name="Oakfield Roofing", tagline="Roofing", logo_svg=svg,
                            logo_reversed=svg, mark_svg=sanitize_svg(spec.mark_svg or ""),
                            mark_reversed="", palette=spec.palette, font_family=spec.font_family,
                            agency="Clicksone")  # fmt: skip
    assert html.count("data:image/svg+xml;base64,") >= 6  # each drawing isolated as an image
    assert "#8A1C1C" in html and "Brand concept for Oakfield Roofing" in html
    assert "Prepared by Clicksone" in html and "<script" not in html
    decoded = base64.b64decode(html.split("data:image/svg+xml;base64,")[1].split('"')[0])
    assert decoded.startswith(b"<svg")


def test_a_background_card_behind_a_model_logo_is_removed() -> None:
    from app.agents.branding.logos import has_background, strip_background  # noqa: PLC0415

    ns = 'xmlns="http://www.w3.org/2000/svg"'
    carded = (f'<svg {ns} viewBox="0 0 400 160"><rect x="0" y="0" width="400" height="160" '
              'rx="24" fill="#fff"/><circle cx="60" cy="80" r="40" fill="#c2410c"/></svg>')  # fmt: skip
    assert has_background(carded)
    clean = strip_background(carded)
    assert "<rect" not in clean and "<circle" in clean and not has_background(clean)
    small = f'<svg {ns} viewBox="0 0 400 160"><rect x="20" y="40" width="80" height="80"/></svg>'
    assert strip_background(small) == small  # a small rectangle is part of the design


class _Imap:
    """Sent Mail holds one of our drafts (by Message-ID) and one sent under a new Message-ID."""

    def __init__(self, *a: Any) -> None:
        self.folder = ""
        self.literal: bytes | None = None

    def login(self, *a: Any) -> None: ...
    def logout(self) -> None: ...

    def list(self) -> tuple[str, list[bytes]]:
        return "OK", [b'(\\HasNoChildren \\Sent) "/" "[Gmail]/Sent Mail"',
                      b'(\\HasNoChildren \\Drafts) "/" "[Gmail]/Drafts"']  # fmt: skip

    def select(self, folder: str, readonly: bool = False) -> tuple[str, list[bytes]]:
        self.folder = folder
        return "OK", [b"1"]

    def search(self, charset: str | None, *criteria: str | bytes) -> tuple[str, list[bytes]]:
        sent = "Sent" in self.folder
        if criteria[0] == "HEADER":
            mid = criteria[2]
            assert isinstance(mid, str)
            hit = (sent and "<a@x>" in mid) or (not sent and "<c@x>" in mid)
            return "OK", [b"5" if hit else b""]
        if charset is None:
            assert all(isinstance(term, str) and term.isascii() for term in criteria)
        hit = sent and charset == "UTF-8" and self.literal == "Éclairage".encode()
        self.literal = None
        return "OK", [b"7" if hit else b""]


async def test_gmail_finds_which_drafts_were_already_sent() -> None:
    gmail = GmailEmail("me@x.example", "pw", delivery="draft", imap_factory=_Imap)
    since = datetime(2026, 11, 29, tzinfo=UTC)
    states = await gmail.sent_states([
        SentQuery("<a@x>", "a@shop.example", "Hello", since),  # same Message-ID in Sent
        SentQuery("<b@x>", "b@shop.example", "Éclairage", since),  # sent, new Message-ID
        SentQuery("<c@x>", "c@shop.example", "Hello", since),  # still in Drafts
        SentQuery("<d@x>", "d@shop.example", "Hello", since),  # deleted
    ])  # fmt: skip
    assert states == ["sent", "sent", "draft", "gone"]
