"""Leads set aside as "no contact" although their need is known are opened again (owner
decision 2026-11-28): they now get their drafts and wait in Manual outreach for a person to find
a contact, or to delete them.

Only `not_useful` leads with reason `no_contact` and at least one service needed are touched.
Every step that stopped them for want of a contact is marked skipped (kept, with a note), so
the steps run again instead of answering "already completed".
"""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AgentRun, Lead, LeadStatus, RunStatus

NOTE = "reopened: a known need without a contact gets its drafts (owner decision 2026-11-28)"


async def reopen_no_contact(session: AsyncSession, *, dry_run: bool = False) -> list[uuid.UUID]:
    """Open the no-contact leads that have a known need. Returns their ids."""
    leads = (
        (
            await session.execute(
                select(Lead).where(
                    Lead.status == LeadStatus.NOT_USEFUL,
                    Lead.not_useful_reason == "no_contact",
                    func.cardinality(Lead.service_needed) > 0,
                )
            )
        )
        .scalars()
        .all()
    )
    if dry_run:
        return [lead.id for lead in leads]
    for lead in leads:
        runs = (
            (
                await session.execute(
                    select(AgentRun).where(
                        AgentRun.lead_id == lead.id, AgentRun.status == RunStatus.SUCCEEDED
                    )
                )
            )
            .scalars()
            .all()
        )
        for run in runs:
            if run.output.get("proceed", True) is False:
                run.status, run.error = RunStatus.SKIPPED, NOTE
        lead.status, lead.status_reason, lead.not_useful_reason = (
            LeadStatus.QUALIFIED,
            NOTE,
            None,
        )
        timings = dict(lead.lane_timings or {})
        timings.pop("fast", None)
        lead.lane_timings, lead.lane = timings, "fast"
    await session.flush()
    return [lead.id for lead in leads]
