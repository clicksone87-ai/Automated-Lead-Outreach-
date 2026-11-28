"""Leads parked under rules that no longer apply are opened again, so they run through the
fast lane under today's rules.

- `parked_country` leads stopped as "not a target country" before outreach went worldwide
  (owner decision 2026-11-21); excluded markets and leads without a country stay parked.
- `parked_language` leads whose language has no templates or was not detected: their drafts are
  written in English now (owner decision 2026-11-28). A language switched off in Settings keeps
  its leads parked.

The run that parked them is marked skipped (kept, with a note) so the step runs again instead
of answering "already completed".
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import AgentRun, Lead, LeadStatus, RunStatus
from app.services import runtime_settings
from app.services.runtime_settings import SUPPORTED_LANGUAGES

NOTE = "reopened: outreach is worldwide now (owner decision 2026-11-21)"
LANGUAGE_NOTE = "reopened: languages without templates are drafted in English (2026-11-28)"
PARKING_STEPS = ("prefilter", "requirements")


async def reopen_parked_markets(
    session: AsyncSession, settings: Settings, *, dry_run: bool = False
) -> list[uuid.UUID]:
    """Open again the leads that only an old country rule stopped. Returns their ids."""
    if not settings.all_countries_outreach_enabled:
        return []
    excluded = settings.excluded_country_set
    leads = (
        (
            await session.execute(
                select(Lead).where(
                    Lead.status == LeadStatus.PARKED_COUNTRY,
                    Lead.country.is_not(None),
                    Lead.status_reason.ilike("%not a target country%"),
                )
            )
        )
        .scalars()
        .all()
    )
    reopened = [lead for lead in leads if (lead.country or "").upper() not in excluded]
    if not dry_run:
        await _reopen(session, reopened, NOTE)
    return [lead.id for lead in reopened]


async def reopen_parked_languages(
    session: AsyncSession, *, dry_run: bool = False
) -> list[uuid.UUID]:
    """Open again the leads parked only because their language has no templates or is unknown,
    or because it was switched off and is on again. Returns their ids."""
    enabled = set((await runtime_settings.load(session)).enabled_languages)
    leads = (
        (await session.execute(select(Lead).where(Lead.status == LeadStatus.PARKED_LANGUAGE)))
        .scalars()
        .all()
    )
    reopened = [
        lead
        for lead in leads
        if lead.language not in SUPPORTED_LANGUAGES or lead.language in enabled
    ]
    if not dry_run:
        await _reopen(session, reopened, LANGUAGE_NOTE)
    return [lead.id for lead in reopened]


async def _reopen(session: AsyncSession, leads: list[Lead], note: str) -> None:
    for lead in leads:
        runs = (
            (
                await session.execute(
                    select(AgentRun).where(
                        AgentRun.lead_id == lead.id,
                        AgentRun.agent.in_(PARKING_STEPS),
                        AgentRun.status == RunStatus.SUCCEEDED,
                    )
                )
            )
            .scalars()
            .all()
        )
        for run in runs:
            if run.output.get("proceed", True) is False:
                run.status, run.error = RunStatus.SKIPPED, note
        lead.status, lead.status_reason = LeadStatus.DISCOVERED, note
        timings = dict(lead.lane_timings or {})
        timings.pop("fast", None)
        lead.lane_timings, lead.lane = timings, "fast"
    await session.flush()
