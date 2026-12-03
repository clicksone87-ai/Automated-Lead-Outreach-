"""Bring waiting drafts up to the current wording rules.

Every current proposal gets the standard closing for its language, placeholders and long dashes
removed, the offer block, and Track B messages signed with the real sender and the offer. A Gmail
draft whose text changed is replaced: the old draft moves to the Gmail Trash (recoverable) and a
corrected one is made. A draft the person already edited or sent is left alone.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.registry import Adapters
from app.agents.proposal.agent import _signed_track_b
from app.config import Settings
from app.db.models import ApprovalStatus, DeliveryStatus, Lead, LeadStatus, Message, Proposal
from app.services import signature
from app.services.manual_outreach import sync_queue
from app.services.plain_text import plain
from app.services.proposal_render import refresh_body
from app.services.sending import outgoing

_DONE = (LeadStatus.SENT, LeadStatus.TRASHED)


def _cleaned(proposal: Proposal, settings: Settings) -> dict[str, Any]:
    """The draft parts under the current rules (may equal the stored ones)."""
    new = dict(proposal.draft or {})
    for key in ("greeting", "intro", "closing", "preview_text"):
        if key in new:
            new[key] = plain(signature.clean(str(new[key])) or str(new[key]))
    if "signoff" in new:
        new["signoff"] = signature.signoff(proposal.language)
    if isinstance(new.get("track_b"), dict):
        new["track_b"] = _signed_track_b(settings, new["track_b"], proposal.language)
    return new


async def fix_signatures(
    session: AsyncSession, settings: Settings, adapters: Adapters, *, dry_run: bool = False
) -> dict[str, int]:
    rows = (
        await session.execute(
            select(Proposal, Lead)
            .join(Lead, Lead.id == Proposal.lead_id)
            .where(Proposal.approval_status != ApprovalStatus.SUPERSEDED, Lead.status.not_in(_DONE))
        )
    ).all()
    counts = {"proposals": 0, "gmail_drafts_replaced": 0, "gmail_drafts_left": 0}
    for proposal, lead in rows:
        new = _cleaned(proposal, settings)
        claims = [c | {"text": plain(str(c.get("text", "")))} for c in proposal.claims or []]
        subject = plain(proposal.subject)
        before = (proposal.body_text, proposal.draft, proposal.claims, proposal.subject)
        # A sign-off carrying a name or placeholder is wrong in the Gmail draft too.
        bad = not signature.is_closing_only(str((proposal.draft or {}).get("signoff", "")))
        if dry_run:
            if (new, claims, subject) != (proposal.draft, proposal.claims, proposal.subject):
                counts["proposals"] += 1
            continue
        proposal.draft, proposal.claims, proposal.subject = new, claims, subject
        await refresh_body(session, settings, adapters, proposal, lead)
        if (proposal.body_text, proposal.draft, proposal.claims, proposal.subject) == before:
            continue
        counts["proposals"] += 1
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
            stale = bad or msg.body_text != proposal.body_text
            if not stale or trash is None or not msg.provider_id:
                continue
            if not await trash(msg.provider_id):
                counts["gmail_drafts_left"] += 1  # edited or already sent by the person
                continue
            email = outgoing(settings, adapters, lead=lead, to=msg.to_email,
                             subject=proposal.subject, html=proposal.body_html,
                             text=proposal.body_text, attachments=proposal.attachments,
                             idempotency_key=msg.idempotency_key)  # fmt: skip
            msg.provider_id = await adapters.email.send(email)
            msg.message_id_header, msg.body_text = msg.provider_id, proposal.body_text
            msg.subject = proposal.subject
            counts["gmail_drafts_replaced"] += 1
    if not dry_run:
        await sync_queue(session)
    await session.flush()
    return counts
