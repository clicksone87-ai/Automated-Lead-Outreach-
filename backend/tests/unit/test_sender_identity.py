"""Owner decision: while the sender identity is a placeholder, no Gmail draft and no send."""

from __future__ import annotations

from typing import Any

import pytest

from app.config import Settings, integration_status, sender_placeholders

REAL = {
    "sender_name": "Sam Carter",
    "sender_business_name": "Northwind Studio",
    "sender_postal_address": "12 High Street, Leeds LS1 4AP",
    "portfolio_url": "https://northwind.studio",
}


def _s(**kw: Any) -> Settings:
    return Settings(_env_file=None, **{**REAL, **kw})  # type: ignore[call-arg]


def test_real_sender_identity_is_ready() -> None:
    assert sender_placeholders(_s()) == []
    assert integration_status(_s())["sender_identity"].configured


@pytest.mark.parametrize(
    ("field", "value", "env"),
    [
        ("sender_name", "Test Sender", "SENDER_NAME"),
        ("sender_business_name", "Test Agency", "SENDER_BUSINESS_NAME"),
        ("sender_postal_address", "Test Address", "SENDER_POSTAL_ADDRESS"),
        ("portfolio_url", "https://example.com", "PORTFOLIO_URL"),
        ("portfolio_url", "https://www.example.org/work", "PORTFOLIO_URL"),
        ("sender_business_name", "", "SENDER_BUSINESS_NAME"),
        ("sender_name", "test", "SENDER_NAME"),
    ],
)
def test_placeholders_are_caught(field: str, value: str, env: str) -> None:
    s = _s(**{field: value})
    assert sender_placeholders(s) == [env]
    assert not integration_status(s)["sender_identity"].configured


def test_words_that_only_contain_test_are_real() -> None:
    assert sender_placeholders(_s(sender_postal_address="1 Test Street, Leeds")) == []
    assert sender_placeholders(_s(sender_business_name="Testa Bakery")) == []
