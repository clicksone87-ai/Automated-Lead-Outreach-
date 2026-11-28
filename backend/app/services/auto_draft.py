"""Emails for leads with a verified address go straight to Gmail Drafts (owner decision
2026-11-28) instead of waiting in the approval queue.

A Gmail draft is not a send: a person still reads it in Gmail and presses Send, then marks it
as sent here. That person is the approval, so Stage 1 (a human approves every email before it
leaves) holds. It applies only while emails become real Gmail drafts (App Password set, delivery
"draft"). Without the App Password they wait in the approval queue instead of becoming compose
links, so they reach Gmail Drafts once the password is added; an adapter that sends by itself
also keeps the approval queue.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ApprovalStatus, Brief, Lead, LeadStatus, Proposal
from app.services.not_useful_leads import working
from app.services.runtime_settings import RuntimeSettings

AUTO_DRAFT_BY = "auto: Gmail draft"


def enabled(rs: RuntimeSettings, email_adapter: Any) -> bool:
    """True when approved emails become real Gmail drafts (a human presses Send in Gmail)."""
    return rs.gmail_auto_draft and getattr(email_adapter, "delivery", None) == "draft"


def approver(rs: RuntimeSettings, email_adapter: Any) -> str | None:
    """Who approves a new email without a person (autonomy stage 2+, or the Gmail draft rule);
    None means it waits in the approval queue."""
    if rs.autonomy_stage >= 2:
        return f"autonomy_stage_{rs.autonomy_stage}"
    return AUTO_DRAFT_BY if enabled(rs, email_adapter) else None


async def approve_pending(
    session: AsyncSession, rs: RuntimeSettings, email_adapter: Any, *, limit: int = 50
) -> list[uuid.UUID]:
    """Approve pending email proposals for their Gmail draft; returns the leads to resume.

    Skips leads whose heavy lane (logos, preview, full audit) is still due: they are redrafted
    with those files and drafted then, so Gmail never holds a draft without its attachments.
    """
    from app.orchestrator import lanes  # noqa: PLC0415 (lanes imports the agents)

    if not enabled(rs, email_adapter):
        return []
    rows = (
        await session.execute(
            select(Proposal, Lead)
            .join(Lead, Lead.id == Proposal.lead_id)
            .where(
                Proposal.approval_status == ApprovalStatus.PENDING,
                Proposal.to_email.is_not(None),
                Lead.status == LeadStatus.AWAITING_APPROVAL,
                working(),
            )
            .order_by(Lead.intent_score.desc().nulls_last(), Proposal.created_at)
            .limit(limit * 3)
        )
    ).all()
    now = datetime.now(UTC)
    approved: list[uuid.UUID] = []
    for proposal, lead in rows:
        brief = await session.get(Brief, lead.id)
        if await lanes.outstanding(session, lead, brief.data if brief else None):
            continue
        proposal.approval_status = ApprovalStatus.APPROVED
        proposal.approved_by, proposal.approved_at = AUTO_DRAFT_BY, now
        lead.status, lead.status_reason = LeadStatus.APPROVED, "going to Gmail Drafts"
        approved.append(lead.id)
        if len(approved) >= limit:
            break
    await session.flush()
    return approved
