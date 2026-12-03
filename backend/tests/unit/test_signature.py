"""The model never signs as a person: placeholders and its signatures are removed, the closing
comes from a fixed list and hand-sent messages carry the real sender."""

from __future__ import annotations

import pytest

from app.services import signature


@pytest.mark.parametrize(
    ("written", "kept"),
    [
        ("Happy to share drafts. Best regards, Alex", "Happy to share drafts."),
        ("Happy to share drafts.\n\nThanks,\nDavid\nWeb Design Team", "Happy to share drafts."),
        ("Rádi pomůžeme. S pozdravem, Jan Novák", "Rádi pomůžeme."),
        ("Hi [Business Name], we can help [Your Name]", "Hi, we can help"),
        ("Let us know.\n— The Design Team", "Let us know."),
        ("Thank you for your time.", "Thank you for your time."),
        (
            "If useful, reply. Thanks for reading our note today.",
            "If useful, reply. Thanks for reading our note today.",
        ),
    ],
)
def test_signatures_and_placeholders_are_removed(written: str, kept: str) -> None:
    assert signature.clean(written) == kept


def test_closing_by_language_and_signed_messages() -> None:
    assert signature.signoff("cs") == "S pozdravem,"
    assert signature.signoff("nb-NO") == "Vennlig hilsen"
    assert signature.signoff("ja") == "Kind regards,"
    out = signature.signed("We made free drafts. Best, Alex", sender="Clicksone Team",
                           url="https://www.clicksone.com", limit=500)  # fmt: skip
    assert out == "We made free drafts.\n\nClicksone Team\nhttps://www.clicksone.com"
    again = signature.signed(out, sender="Clicksone Team", url="https://www.clicksone.com")
    assert again == out  # signing twice never adds a second signature
    long = signature.signed("Sentence one is here. " * 40, sender="Clicksone Team", limit=280)
    assert len(long) <= 280 and long.endswith("\n\nClicksone Team")
    assert "—" not in out + long


def test_the_offer_survives_shortening_and_resigning() -> None:
    offer = "Everything for 100 USD."
    out = signature.signed("Sentence one is here. " * 40, sender="Clicksone Team", limit=300,
                           extra=offer)  # fmt: skip
    assert len(out) <= 300 and out.endswith(f"\n\n{offer}\n\nClicksone Team")
    assert signature.signed(out, sender="Clicksone Team", limit=300, extra=offer) == out


def test_a_signature_from_the_older_dash_format_is_replaced() -> None:
    old = "We made free drafts.\n\n— Clicksone Team\nhttps://www.clicksone.com"
    new = signature.signed(old, sender="Clicksone Team", url="https://www.clicksone.com")
    assert new == "We made free drafts.\n\nClicksone Team\nhttps://www.clicksone.com"
