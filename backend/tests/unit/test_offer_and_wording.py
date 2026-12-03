"""Every email offers the one package at the owner's price, and nothing we send uses long dashes
or the stock phrases that make an email read as machine-written."""

from __future__ import annotations

import re

import pytest

from app.adapters.email_render import FixtureRenderer
from app.services import offer as offer_mod
from app.services.plain_text import plain, stock_phrases

TEMPLATE_LANGUAGES = {"en", "de", "fr", "es", "it", "nl", "pt", "pl", "sv", "da", "nb", "fi",
                      "cs", "ro", "el", "hu"}  # fmt: skip


def test_the_offer_exists_for_every_template_language_with_the_price() -> None:
    assert set(offer_mod.OFFER) == TEMPLATE_LANGUAGES
    for lang in TEMPLATE_LANGUAGES:
        o = offer_mod.offer(lang, 100)
        assert "100 USD" in o["title"] and "100 USD" in o["text"], lang
        assert "{" not in o["title"] + o["text"]
        assert "—" not in o["title"] + o["text"]


def test_unknown_languages_get_english_and_the_price_follows_the_setting() -> None:
    assert offer_mod.offer("ja", 100) == offer_mod.offer("en", 100)
    assert offer_mod.offer("no", 100) == offer_mod.offer("nb", 100)
    assert "150 USD" in offer_mod.offer("de-AT", 150)["text"]
    english = offer_mod.offer("en", 100)["text"]
    for part in ("Logo design", "source files", "source code", "development", "hosting",
                 "deployment"):  # fmt: skip
        assert part in english


async def test_the_rendered_email_carries_the_offer() -> None:
    out = await FixtureRenderer().render("proposal", {
        "greeting": "Hello,", "intro": "We made drafts.", "findings": [], "closing": "Reply any time.",
        "signoff": "Kind regards,", "sender": {"businessName": "Clicksone"}, "unsubscribeUrl": "u",
        "offer": offer_mod.offer("en", 100),
    })  # fmt: skip
    assert "All of it for 100 USD." in out.text


@pytest.mark.parametrize(
    ("written", "sent"),
    [
        ("Your site loads slowly — visitors leave.", "Your site loads slowly, visitors leave."),
        ("We built it—and it works.", "We built it, and it works."),
        ("A quick idea – nothing more.", "A quick idea, nothing more."),
        ("Ready in 2–3 days.", "Ready in 2-3 days."),
        ("Fast -- and free.", "Fast, and free."),
        ("— Alex", "Alex"),
        ("Done —.", "Done."),
        ("Well-known local-first shop.", "Well-known local-first shop."),
    ],
)
def test_long_dashes_become_commas(written: str, sent: str) -> None:
    assert plain(written) == sent
    assert not re.search("[–—]", plain(written))


def test_stock_phrases_are_found() -> None:
    found = stock_phrases("I hope this email finds you well.", "We'll elevate your online presence")
    assert found == ["i hope this email finds you well", "elevate", "online presence"]
    assert stock_phrases("Your contact page has no phone number.") == []
    assert stock_phrases("Don’t hesitate to reply") == ["don't hesitate"]
