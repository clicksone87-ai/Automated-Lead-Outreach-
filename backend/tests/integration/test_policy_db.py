"""Policy engine gates against a real database."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.config import Settings
from app.db.models import Business, Lead, OutreachLock, Suppression, TriggerType
from app.db.session import session_scope
from app.policy.country_rules import load_rules
from app.policy.engine import PolicyEngine

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("db")]


async def _lead(s, *, country: str = "US", language: str = "en", source: str = "rss") -> Lead:  # type: ignore[no-untyped-def]
    biz = Business(name="Acme Plumbing", normalized_name="acme plumbing", country=country)
    s.add(biz)
    await s.flush()
    lead = Lead(
        business_id=biz.id,
        source=source,
        source_url="https://x.test/1",
        source_item_id=f"i-{biz.id}",
        trigger_type=TriggerType.EXPLICIT_REQUEST,
        country=country,
        language=language,
        pipeline_state={},
    )
    s.add(lead)
    await s.flush()
    return lead


async def test_drafting_allowed_worldwide_except_excluded_markets() -> None:
    async with session_scope() as s:
        engine = PolicyEngine(s)
        assert (await engine.evaluate_drafting(await _lead(s, country="US"))).allowed
        assert (await engine.evaluate_drafting(await _lead(s, country="DE", language="de"))).allowed
        assert (await engine.evaluate_drafting(await _lead(s, country="NO", language="nb"))).allowed
        br = await engine.evaluate_drafting(await _lead(s, country="BR"))
        assert br.allowed  # unlisted countries use the default rule
        for code in ("PK", "IN", "BD"):
            v = await engine.evaluate_drafting(await _lead(s, country=code))
            assert not v.allowed
            assert next(f.reason for f in v.failures if f.check == "country") == (
                f"{code} is an excluded market"
            )


async def test_parked_language_blocks_drafting() -> None:
    async with session_scope() as s:
        verdict = await PolicyEngine(s).evaluate_drafting(await _lead(s, language="ja"))
        assert [f.check for f in verdict.failures] == ["language"]


async def test_outreach_country_gate_and_everything_logged() -> None:
    async with session_scope() as s:
        lead = await _lead(s)
        verdict = await PolicyEngine(s).evaluate_outreach(
            lead, email="owner@acme-plumbing.com", recipient_type="corporate_entity"
        )
        assert not verdict.allowed
        reasons = {f.check: f.reason for f in verdict.failures}
        assert "country" not in reasons  # sending is on worldwide
        assert "sender_identity" in reasons
        assert len(verdict.results) == 10  # every check ran
        pk = await PolicyEngine(s).evaluate_outreach(
            await _lead(s, country="PK"), email="a@b.pk", recipient_type="corporate_entity"
        )
        assert {f.check: f.reason for f in pk.failures}["country"] == "PK is an excluded market"


async def test_postal_address_only_required_where_the_country_rules_say_so(tmp_path) -> None:  # type: ignore[no-untyped-def]
    identity = {"sender_name": "Sam", "sender_business_name": "Northwind Studio",
                "portfolio_url": "https://northwind.studio"}  # fmt: skip
    no_postal = Settings(_env_file=None, **identity)  # type: ignore[call-arg]
    with_postal = Settings(_env_file=None, sender_postal_address="PO Box 12, Austin TX", **identity)  # type: ignore[call-arg]
    f = tmp_path / "rules.yaml"
    f.write_text(
        "version: 1\ncountries:\n"
        "  US: {name: US, enabled: true, requires_postal_address: true}\n"
        "  GB: {name: GB, enabled: true, requires_postal_address: false}\n",
        encoding="utf-8",
    )
    async with session_scope() as s:
        us, gb = await _lead(s), await _lead(s, country="GB")
        br = await _lead(s, country="BR")  # unlisted: the default rule
        # Owner decision 2026-11-25: the shipped rules require it nowhere, the US included.
        shipped = PolicyEngine(s, settings=no_postal)
        for lead in (us, gb, br):
            res = await shipped.check_postal_address(action="t", lead=lead)
            assert res.allowed and res.reason == "no postal address required", lead.country
        assert (await shipped.check_sender_identity(action="t", lead_id=us.id)).allowed

        strict = PolicyEngine(s, settings=no_postal, rules=load_rules(f))
        held = await strict.check_postal_address(action="t", lead=us)
        assert not held.allowed
        assert held.reason == (
            "US rules require a postal address in every email; SENDER_POSTAL_ADDRESS is not set"
        )
        assert (await strict.check_postal_address(action="t", lead=gb)).allowed
        ok = await PolicyEngine(s, settings=with_postal, rules=load_rules(f)).check_postal_address(
            action="t", lead=us
        )
        assert ok.allowed and ok.reason == "postal address configured"


async def test_outreach_blocked_when_sending_switched_off(tmp_path) -> None:  # type: ignore[no-untyped-def]
    f = tmp_path / "rules.yaml"
    f.write_text(
        "version: 1\ncountries:\n  US: {name: US, enabled: true, sending_enabled: false,"
        " requires_prior_consent: false, allowed_recipient_types: [corporate_entity]}\n",
        encoding="utf-8",
    )
    async with session_scope() as s:
        engine = PolicyEngine(s, rules=load_rules(f))
        lead = await _lead(s)
        real = await engine.check_country(action="t", lead=lead, purpose="send",
                                          recipient_type="corporate_entity")  # fmt: skip
        assert not real.allowed and real.reason == "sending is switched off for this country"
        sandbox = await engine.check_country(action="t", lead=lead, purpose="send",
                                             recipient_type="corporate_entity", sandbox=True)  # fmt: skip
        assert sandbox.allowed and "nothing is really sent" in sandbox.reason


async def test_suppression_cooldown_and_competing_outreach() -> None:
    async with session_scope() as s:
        engine = PolicyEngine(s)
        lead = await _lead(s)
        s.add(Suppression(email="owner@acme.com", reason="unsubscribe"))
        await s.flush()
        hit = await engine.check_suppression(action="t", lead_id=lead.id, email="OWNER@acme.com")
        assert not hit.allowed
        s.add(Suppression(domain="blocked.com", reason="complaint"))
        await s.flush()
        dom = await engine.check_suppression(action="t", lead_id=lead.id, email="x@blocked.com")
        assert not dom.allowed

        business = await s.get(Business, lead.business_id)
        assert business is not None
        business.cooldown_until = datetime.now(UTC) + timedelta(days=10)
        await s.flush()
        assert not (await engine.check_cooldown_and_lock(action="t", lead=lead)).allowed
        business.cooldown_until = None
        other = Lead(
            business_id=business.id,
            source="rss",
            source_url="https://x.test/2",
            source_item_id="other",
            trigger_type=TriggerType.NO_WEBSITE,
            pipeline_state={},
        )
        s.add(other)
        await s.flush()
        s.add(OutreachLock(business_id=business.id, lead_id=other.id))
        await s.flush()
        locked = await engine.check_cooldown_and_lock(action="t", lead=lead)
        assert not locked.allowed
        assert locked.reason == "business already has an active outreach"


async def test_mock_produced_lead_never_reaches_real_recipient() -> None:
    async with session_scope() as s:
        engine = PolicyEngine(s)
        lead = await _lead(s, source="mock_demo")
        real = await engine.check_recipient(
            action="t", lead=lead, email="a@realbiz.com", demo_mode=True
        )
        assert not real.allowed
        test_domain = await engine.check_recipient(
            action="t", lead=lead, email="a@example.com", demo_mode=True
        )
        assert test_domain.allowed
