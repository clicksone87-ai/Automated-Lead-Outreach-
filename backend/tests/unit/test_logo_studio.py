"""The in-house logo designer (used when the free LLM quota is used up and by the free asset
backfill): safe SVG, the exact name, three styles with square marks."""

from __future__ import annotations

import pytest

from app.agents.branding import studio
from app.agents.branding.logos import sanitize_svg, text_matches


@pytest.mark.parametrize(
    "name",
    ["Hub City Plumbing", "ERA ELECTRICAL LIMITED", "Café Uno", "Northwest Windows and Doors Ltd"],
)
def test_every_style_is_a_safe_svg_with_outlined_lettering(name: str) -> None:
    made = studio.specs(name, industry="home_services", colours=[], seed="lead-1", language="en")
    assert set(made) == {"wordmark", "monogram", "icon"}
    for spec in made.values():
        for svg in (spec.svg, spec.mark_svg or ""):
            clean = sanitize_svg(svg)
            assert "<path" in clean and len(clean) < 60_000
        assert spec.text_in_logo == name
        assert text_matches(sanitize_svg(spec.svg), name) == "paths"  # no font needed to read it


def test_other_scripts_keep_real_text() -> None:
    made = studio.specs("Υδραυλικός Αθήνα", industry="plumber", colours=[], seed="x", language="el")
    assert "<text" in sanitize_svg(made["wordmark"].svg)


def test_trade_symbol_and_brand_colours() -> None:
    assert studio.trade_of("Bright Sparks Electrical", "home_services").key == "electrical"
    assert studio.trade_of("Acme", "home_services").key == "building"
    assert studio.trade_of("Acme", "services").key == "generic"
    assert studio.trade_of("RC FENCING LTD", "home_services").key == "fencing"
    # the branding agent's form: category plus brand name
    assert studio.trade_of("VADDR", "home_services VADDR") == studio.Trade(
        "building", "", "Home services"
    )


@pytest.mark.parametrize(
    ("name", "tagline"),
    [("RC FENCING LTD", "Fencing"), ("Ace Roofing", "Roofing"), ("Acme Ltd", "")],
)
def test_tagline_names_the_real_trade_or_nothing(name: str, tagline: str) -> None:
    # The broad category used to put "BUILDING" under every home-services name.
    assert studio.trade_of(name, "home_services").label == tagline
    # a readable own colour wins; a near-white one does not
    assert studio.palette_for(["#ffffff", "#aa1122"], "s")[0] == "#aa1122"
    assert studio.palette_for(["#fefefe"], "s")[0] in {p for p, _ in studio.PALETTES}
