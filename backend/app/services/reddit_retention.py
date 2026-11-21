"""Owner decision: Reddit post text is kept for 30 days after discovery, then deleted.

Checking each post on Reddit for deletion would cost provider credits, so the stored text of
every Reddit lead (title, body, raw text and the post evidence with its files) is removed once
it is 30 days old instead. The lead row stays without its text, so cooldowns, suppression and
reports keep working.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Evidence, Lead

logger = logging.getLogger(__name__)

RETENTION_DAYS = 30
REMOVED_TITLE = "[Reddit post text removed after 30 days]"


def reddit_lead() -> Any:
    """Leads whose content is a Reddit post, whichever source found it."""
    return or_(
        Lead.source.in_(("reddit", "social_reddit")),
        Lead.source_item_id.like("reddit:%"),
        Lead.source_url.ilike("%://%reddit.com/%"),
        Lead.source_url.ilike("%://redd.it/%"),
    )


async def expire_reddit_text(
    session: AsyncSession, storage: Any, *, now: datetime | None = None, days: int = RETENTION_DAYS
) -> int:
    """Remove the stored text of Reddit leads discovered more than `days` ago. Returns how many
    leads were cleared. Idempotent: a cleared lead is not touched again."""
    cutoff = (now or datetime.now(UTC)) - timedelta(days=days)
    leads = (
        (
            await session.execute(
                select(Lead).where(
                    reddit_lead(),
                    Lead.created_at < cutoff,
                    or_(Lead.raw_text.is_not(None), Lead.title != REMOVED_TITLE),
                )
            )
        )
        .scalars()
        .all()
    )
    for lead in leads:
        evidence = (
            (await session.execute(select(Evidence).where(Evidence.lead_id == lead.id)))
            .scalars()
            .all()
        )
        for ev in evidence:
            if ev.file_path:
                try:
                    storage.delete(ev.file_path)
                except (OSError, ValueError) as exc:  # unsafe or unreadable path: keep going
                    logger.warning("could not delete %s: %s", ev.file_path, exc)
            await session.delete(ev)
        lead.title, lead.raw_text = REMOVED_TITLE, None
    await session.flush()
    if leads:
        logger.info("reddit retention: text removed from %d lead(s)", len(leads))
    return len(leads)
