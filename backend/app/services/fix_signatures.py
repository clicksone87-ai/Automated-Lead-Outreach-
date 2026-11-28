"""Repair drafts whose sign-off the model wrote (invented names, "[Your Name]").

Every current proposal gets the standard closing for its language, placeholders removed and
Track B messages signed with the real sender. Gmail drafts that carried an invented name are
replaced: the old draft moves to the Gmail Trash (recoverable) and a corrected one is made. A
draft the person already edited or sent is left alone.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.registry import Adapters
from app.agents.proposal.agent import _signed_track_b
from app.config import Settings
from app.db.models import ApprovalStatus, DeliveryStatus, Lead, Message, Proposal
from app.services import signature
from app.services.manual_outreach import sync_queue
from app.services.proposal_render import refresh_body
from app.services.sending import outgoing


def _cleaned(proposal: Proposal, settings: Settings) -> dict[str, object] | None:
    """The corrected draft parts, or None when nothing needs to change."""
    old = dict(proposal.draft or {})
    new = dict(old)
    for key in ("greeting", "intro", "closing"):
        if key in new:
            new[key] = signature.clean(str(new[key])) or new[key]
    if "signoff" in new:
        new["signoff"] = signature.signoff(proposal.language)
    if isinstance(new.get("track_b"), dict):
        new["track_b"] = _signed_track_b(settings, new["track_b"])
    return new if new != old else None


async def fix_signatures(
    session: AsyncSession, settings: Settings, adapters: Adapters, *, dry_run: bool = False
) -> dict[str, int]:
    rows = (
        await session.execute(
            select(Proposal, Lead)
            .join(Lead, Lead.id == Proposal.lead_id)
            .where(Proposal.approval_status != ApprovalStatus.SUPERSEDED)
        )
    ).all()
    counts = {"proposals": 0, "gmail_drafts_replaced": 0, "gmail_drafts_left": 0}
    for proposal, lead in rows:
        new = _cleaned(proposal, settings)
        if new is None:
            continue
        counts["proposals"] += 1
        # A sign-off carrying a name or placeholder is wrong in the Gmail draft too.
        bad = not signature.is_closing_only(str((proposal.draft or {}).get("signoff", "")))
        if dry_run:
            continue
        proposal.draft = new
        await refresh_body(session, settings, adapters, proposal, lead)
        drafted = (
            await session.execute(
                select(Message).where(
                    Message.proposal_id == proposal.id,
                    Message.delivery_status == DeliveryStatus.DRAFTED,
                    Message.sent_at.is_(None),
                )
            )
        ).scalars()
        for msg in drafted:
            trash = getattr(adapters.email, "trash_draft", None)
            if not bad or trash is None or not msg.provider_id:
                continue
            if not await trash(msg.provider_id):
                counts["gmail_drafts_left"] += 1  # edited or already sent by the person
                continue
            email = outgoing(settings, adapters, lead=lead, to=msg.to_email,
                             subject=msg.subject or proposal.subject, html=proposal.body_html,
                             text=proposal.body_text, attachments=proposal.attachments,
                             idempotency_key=msg.idempotency_key)  # fmt: skip
            msg.provider_id = await adapters.email.send(email)
            msg.message_id_header, msg.body_text = msg.provider_id, proposal.body_text
            counts["gmail_drafts_replaced"] += 1
    if not dry_run:
        await sync_queue(session)
    await session.flush()
    return counts
