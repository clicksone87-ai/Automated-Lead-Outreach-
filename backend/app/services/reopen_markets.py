"""Leads parked as "not a target country" before outreach went worldwide (owner decision
2026-11-21) are opened again, so they run through the fast lane under today's rules.

Only `parked_country` leads with a known, non-excluded country are touched. The run that parked
them is marked skipped (kept, with a note) so the step runs again instead of answering "already
completed"; excluded markets and leads without a country stay parked.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import AgentRun, Lead, LeadStatus, RunStatus

NOTE = "reopened: outreach is worldwide now (owner decision 2026-11-21)"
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
    if dry_run:
        return [lead.id for lead in reopened]
    for lead in reopened:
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
                run.status, run.error = RunStatus.SKIPPED, NOTE
        lead.status, lead.status_reason = LeadStatus.DISCOVERED, NOTE
        timings = dict(lead.lane_timings or {})
        timings.pop("fast", None)
        lead.lane_timings, lead.lane = timings, "fast"
    await session.flush()
    return [lead.id for lead in reopened]
