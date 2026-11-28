"""Trash for leads a person deleted (e.g. no contact could be found for them).

A trashed lead leaves every working view. It can be restored to the status it had for
`TRASH_DAYS`; after that the daily purge deletes it with everything recorded about it.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Business, Lead, LeadStatus, ManualOutreach, ManualOutreachStatus
from app.services import activity

TRASH_DAYS = 15


class TrashError(Exception):
    """The lead cannot be trashed or restored in its current state (HTTP 409)."""


class TrashRow(BaseModel):
    id: uuid.UUID
    title: str | None
    business_name: str | None
    source: str
    source_url: str
    country: str | None
    service_needed: list[str]
    reason: str | None
    trashed_at: datetime
    purge_at: datetime
    restores_to: str | None


async def trash(session: AsyncSession, lead: Lead, *, by: str, reason: str) -> Lead:
    """Move a lead to the trash; its open manual-outreach items are closed."""
    if lead.status == LeadStatus.TRASHED:
        raise TrashError("lead is already in the trash")
    now = datetime.now(UTC)
    lead.trashed_from, lead.trashed_at = str(lead.status), now
    lead.status, lead.status_reason = LeadStatus.TRASHED, f"deleted by {by}: {reason}"
    items = await session.execute(
        select(ManualOutreach).where(
            ManualOutreach.lead_id == lead.id,
            ManualOutreach.status == ManualOutreachStatus.PENDING,
        )
    )
    for item in items.scalars():
        item.status, item.done_at, item.done_by = ManualOutreachStatus.SKIPPED, now, by
    await activity.emit(
        session, "lead_trashed", f"Moved to trash by {by}: {reason}", lead_id=lead.id
    )
    await session.flush()
    return lead


async def restore(session: AsyncSession, lead: Lead, *, by: str) -> Lead:
    """Put a trashed lead back where it was; its manual-outreach items open again."""
    if lead.status != LeadStatus.TRASHED:
        raise TrashError("lead is not in the trash")
    lead.status = lead.trashed_from or LeadStatus.DISCOVERED
    lead.status_reason = f"restored from the trash by {by}"
    lead.trashed_at = lead.trashed_from = None
    items = await session.execute(
        select(ManualOutreach).where(
            ManualOutreach.lead_id == lead.id,
            ManualOutreach.status == ManualOutreachStatus.SKIPPED,
            ManualOutreach.sent_at.is_(None),
        )
    )
    for item in items.scalars():
        item.status, item.done_at, item.done_by = ManualOutreachStatus.PENDING, None, None
    await activity.emit(session, "lead_restored", f"Restored from trash by {by}", lead_id=lead.id)
    await session.flush()
    return lead


async def purge(session: AsyncSession, *, now: datetime | None = None) -> int:
    """Delete leads that have been in the trash longer than TRASH_DAYS."""
    cutoff = (now or datetime.now(UTC)) - timedelta(days=TRASH_DAYS)
    result = await session.execute(
        delete(Lead)
        .where(Lead.status == LeadStatus.TRASHED, Lead.trashed_at <= cutoff)
        .returning(Lead.id)
    )
    return len(result.all())


async def list_trash(session: AsyncSession, *, limit: int = 500) -> tuple[list[TrashRow], int]:
    total = (
        await session.execute(
            select(func.count()).select_from(Lead).where(Lead.status == LeadStatus.TRASHED)
        )
    ).scalar_one()
    rows = (
        await session.execute(
            select(Lead, Business.name)
            .outerjoin(Business, Business.id == Lead.business_id)
            .where(Lead.status == LeadStatus.TRASHED)
            .order_by(Lead.trashed_at.desc())
            .limit(limit)
        )
    ).all()
    items = []
    for lead, name in rows:
        trashed_at = lead.trashed_at or lead.updated_at
        items.append(
            TrashRow(
                id=lead.id,
                title=lead.title,
                business_name=name,
                source=lead.source,
                source_url=lead.source_url,
                country=lead.country,
                service_needed=list(lead.service_needed or []),
                reason=lead.status_reason,
                trashed_at=trashed_at,
                purge_at=trashed_at + timedelta(days=TRASH_DAYS),
                restores_to=lead.trashed_from,
            )
        )
    return items, int(total)
