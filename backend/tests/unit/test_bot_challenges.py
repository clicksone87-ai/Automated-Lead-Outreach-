"""Bot-challenge and access-denied pages are never counted as broken sites or broken links.

The pages under tests/fixtures/challenges are saved examples of what the big bot-protection
services return to a crawler (Cloudflare, Sucuri, Imperva/Incapsula, DataDome, PerimeterX, AWS
WAF, Akamai), next to a real 404 and a normal page with a reCAPTCHA contact form.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.agents.discovery.proactive_triggers.signals import classify_site, link_is_broken

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "challenges"

CHALLENGES = [
    ("cloudflare_js_challenge_503.html", 503),
    ("cloudflare_managed_200.html", 200),
    ("cloudflare_attention_403.html", 403),
    ("sucuri_403.html", 403),
    ("incapsula_200.html", 200),
    ("datadome_403.html", 403),
    ("perimeterx_403.html", 403),
    ("aws_waf_202.html", 202),
    ("akamai_403.html", 403),
]


def _page(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.mark.parametrize(("name", "status"), CHALLENGES)
def test_challenge_pages_are_protected_never_broken(name: str, status: int) -> None:
    health = classify_site(status, _page(name), "https://www.example-business.com/")
    assert health.status == "protected", (name, health)


def test_a_real_404_is_broken() -> None:
    assert classify_site(404, _page("real_404.html"), "http://old-plumber.example/").status == (
        "broken"
    )


def test_a_recaptcha_contact_form_is_a_normal_page() -> None:
    page = _page("contact_form_with_recaptcha_200.html")
    assert classify_site(200, page, "https://hubcity.example/contact").status != "protected"


@pytest.mark.parametrize("status", [401, 403, 429, 999])
def test_links_that_block_bots_are_not_broken(status: int) -> None:
    assert not link_is_broken(status)


@pytest.mark.parametrize("status", [None, 404, 410, 500, 502])
def test_links_that_fail_are_broken(status: int | None) -> None:
    assert link_is_broken(status)
