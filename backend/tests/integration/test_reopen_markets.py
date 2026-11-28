"""Leads parked by the old target-country rule, or for a language without templates, are
reopened; excluded markets and languages switched off in Settings stay parked."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.config import Settings
from app.db.models import AgentRun, Lead, LeadStatus, RunStatus
from app.db.session import session_scope
from app.orchestrator import lanes
from app.services import runtime_settings
from app.services.reopen_markets import (
    LANGUAGE_NOTE,
    NOTE,
    reopen_parked_languages,
    reopen_parked_markets,
)

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("db")]


def _settings(**kw: Any) -> Settings:
    return Settings(_env_file=None, **{"all_countries_outreach_enabled": True, **kw})  # type: ignore[call-arg]


async def _parked(country: str | None, reason: str) -> uuid.UUID:
    async with session_scope() as s:
        lead = Lead(
            source="search_api", source_url=f"https://{uuid.uuid4().hex[:8]}.example/",
            source_item_id=uuid.uuid4().hex, trigger_type="explicit_request", country=country,
            language="en", pipeline_state={}, status=LeadStatus.PARKED_COUNTRY,
            status_reason=reason, lane="fast",
            lane_timings={"fast": {"finished": "2026-11-19T10:00:00+00:00"}},
        )  # fmt: skip
        s.add(lead)
        await s.flush()
        s.add(AgentRun(agent="prefilter", lead_id=lead.id, status=RunStatus.SUCCEEDED,
                       output={"proceed": False, "reason": reason}))  # fmt: skip
        return lead.id


async def test_old_country_parking_is_reopened_for_the_fast_lane() -> None:
    au = await _parked("AU", "AU not a target country")
    pk = await _parked("PK", "PK not a target country")  # excluded market: stays
    unknown = await _parked(None, "country unknown")  # no country: stays
    async with session_scope() as s:
        assert await reopen_parked_markets(s, _settings(), dry_run=True) == [au]
    async with session_scope() as s:
        assert await reopen_parked_markets(s, _settings()) == [au]
    async with session_scope() as s:
        lead = await s.get(Lead, au)
        assert lead is not None and lead.status == LeadStatus.DISCOVERED
        assert lead.status_reason == NOTE
        assert lanes.needs_fast(lead.status, lead.lane_timings)  # the fast lane runs it again
        run = (await s.execute(AgentRun.__table__.select().where(AgentRun.lead_id == au))).one()
        assert run.status == RunStatus.SKIPPED and run.error == NOTE  # kept, not deleted
        for keep in (pk, unknown):
            other = await s.get(Lead, keep)
            assert other is not None and other.status == LeadStatus.PARKED_COUNTRY


async def test_nothing_is_reopened_while_outreach_is_not_worldwide() -> None:
    await _parked("DE", "DE not a target country")
    async with session_scope() as s:
        off = _settings(all_countries_outreach_enabled=False)
        assert await reopen_parked_markets(s, off) == []


async def test_language_parking_is_reopened_unless_switched_off_in_settings() -> None:
    async def parked_language(language: str | None) -> uuid.UUID:
        lead_id = await _parked("EG", f"language {language or 'unknown'} not enabled")
        async with session_scope() as s:
            lead = await s.get(Lead, lead_id)
            assert lead is not None
            lead.status, lead.language = LeadStatus.PARKED_LANGUAGE, language
        return lead_id

    unknown, arabic, german = (
        await parked_language(None),
        await parked_language("ar"),
        await parked_language("de"),
    )
    async with session_scope() as s:
        await runtime_settings.update(s, {"enabled_languages": ["en"]}, changed_by="test")
    async with session_scope() as s:
        assert set(await reopen_parked_languages(s)) == {unknown, arabic}
    async with session_scope() as s:
        for lead_id in (unknown, arabic):
            lead = await s.get(Lead, lead_id)
            assert lead is not None and lead.status == LeadStatus.DISCOVERED
            assert lead.status_reason == LANGUAGE_NOTE
        kept = await s.get(Lead, german)  # German has templates but is switched off
        assert kept is not None and kept.status == LeadStatus.PARKED_LANGUAGE
