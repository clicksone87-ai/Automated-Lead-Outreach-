"""Sending: business-hours windows, idempotent message records and unsubscribe headers.

This module decides when and how to send, never whether; that is the policy gate's job.
"""

from __future__ import annotations

import imaplib
import logging
import uuid
from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import holidays
from sqlalchemy import and_, func, literal, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.email import EmailAttachment, OutgoingEmail
from app.adapters.registry import Adapters
from app.config import Settings
from app.db.models import (
    Business,
    DeliveryStatus,
    Lead,
    LeadStatus,
    Message,
    OutreachLock,
    Proposal,
)
from app.orchestrator import quota
from app.services import activity, runtime_settings
from app.services import attachments as attachment_policy
from app.services.email_links import assert_no_local_links
from app.services.runtime_settings import SendingWindow
from app.services.unsubscribe import make_token, unsubscribe_mailto, unsubscribe_url

GMAIL_ADAPTERS = ("gmail", "gmail_compose")
logger = logging.getLogger(__name__)

DEFAULT_WINDOW = SendingWindow()


def _tz(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def is_business_time(
    at: datetime, tz_name: str | None, country: str | None, window: SendingWindow = DEFAULT_WINDOW
) -> bool:
    local = at.astimezone(_tz(tz_name))
    if local.weekday() not in window.weekdays:
        return False
    if not (
        time(window.start_hour)
        <= local.time()
        < (time(window.end_hour) if window.end_hour < 24 else time.max)
    ):
        return False
    if not window.respect_holidays:
        return True
    try:
        return local.date() not in holidays.country_holidays(
            (country or "US").upper().replace("UK", "GB")
        )
    except NotImplementedError:
        return True


def next_send_time(
    now: datetime, tz_name: str | None, country: str | None, window: SendingWindow = DEFAULT_WINDOW
) -> datetime:
    """Now if inside the recipient's business hours, else the next opening time (UTC)."""
    if is_business_time(now, tz_name, country, window):
        return now
    tz = _tz(tz_name)
    local = now.astimezone(tz)
    opening = time(window.start_hour)
    day = local.date() if local.time() < opening else local.date() + timedelta(days=1)
    for _ in range(21):
        candidate = datetime.combine(day, opening, tzinfo=tz) + timedelta(minutes=7)
        if is_business_time(candidate, tz_name, country, window):
            return candidate.astimezone(UTC)
        day += timedelta(days=1)
    return now + timedelta(days=1)


def outgoing(
    settings: Settings,
    adapters: Adapters,
    *,
    lead: Lead,
    to: str,
    subject: str,
    html: str,
    text: str,
    attachments: list[dict[str, str]],
    idempotency_key: str,
    in_reply_to: str | None = None,
) -> OutgoingEmail:
    """Build the email. Raises LocalLinkError if any part would point at this machine."""
    token = make_token(settings, lead.business_id, to)
    url = unsubscribe_url(settings, token)
    mailto = unsubscribe_mailto(settings)
    # RFC 8058 one-click needs a public URL; without one only the mailto form is offered.
    headers = {"List-Unsubscribe": f"<{url}>, <{mailto}>" if url else f"<{mailto}>"}
    if url:
        headers["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    headers["X-Lead-Id"] = str(lead.id)
    if in_reply_to:
        headers["In-Reply-To"] = in_reply_to
        headers["References"] = in_reply_to
    # Proposals are fitted when drafted; this re-check covers older records with the same policy.
    fitted = attachment_policy.fit(attachment_policy.load(adapters.storage, attachments))
    if fitted.changed:
        logger.warning("attachments for lead %s resized at send time: %s", lead.id, fitted.actions)
    files = [
        EmailAttachment(filename=i.filename, content=i.data, content_type=i.content_type)
        for i in fitted.items
    ]
    email = OutgoingEmail(
        from_address=settings.from_address,
        to=to,
        subject=subject,
        html=html,
        text=text,
        reply_to=settings.reply_address,
        headers=headers,
        attachments=files,
        idempotency_key=idempotency_key,
        tags={"lead": str(lead.id)},
    )
    assert_no_local_links(email)
    return email


async def acquire_lock(session: AsyncSession, lead: Lead) -> bool:
    """One active outreach per business. Returns True if this lead holds the lock."""
    assert lead.business_id is not None
    await session.execute(
        insert(OutreachLock)
        .values(business_id=lead.business_id, lead_id=lead.id)
        .on_conflict_do_nothing(index_elements=[OutreachLock.business_id])
    )
    holder = (
        await session.execute(
            select(OutreachLock.lead_id).where(OutreachLock.business_id == lead.business_id)
        )
    ).scalar_one()
    return holder == lead.id


async def deliver(
    session: AsyncSession,
    settings: Settings,
    adapters: Adapters,
    *,
    lead: Lead,
    proposal: Proposal,
    to: str,
    subject: str,
    html: str,
    text: str,
    attachments: list[dict[str, str]],
    follow_up_number: int = 0,
    in_reply_to: str | None = None,
) -> Message:
    """Send now (idempotent): returns the Message, already sent if it was sent before."""
    key = f"{proposal.id}:{follow_up_number}"
    msg = (
        await session.execute(select(Message).where(Message.idempotency_key == key))
    ).scalar_one_or_none()
    if msg is not None and (
        msg.sent_at is not None or msg.delivery_status == DeliveryStatus.DRAFTED
    ):
        return msg
    if msg is None:
        msg = Message(
            proposal_id=proposal.id,
            to_email=to,
            idempotency_key=key,
            follow_up_number=follow_up_number,
        )
        session.add(msg)
        await session.flush()
    email = outgoing(settings, adapters, lead=lead, to=to, subject=subject, html=html, text=text,
                     attachments=attachments, idempotency_key=key, in_reply_to=in_reply_to)  # fmt: skip
    if adapters.email.name in GMAIL_ADAPTERS:
        # Draft creation has its own app cap; keep the actual send cap separate.
        scope = "gmail_draft" if getattr(adapters.email, "delivery", "") == "draft" else "gmail"
        await quota.consume(session, scope, agent="outreach", lead_id=lead.id,
                            description=f"{adapters.email.name}: {subject}"[:200])  # fmt: skip
    provider_id = await adapters.email.send(email)
    msg.provider_id = provider_id
    msg.message_id_header = provider_id if provider_id.startswith("<") else None
    msg.subject = subject
    msg.body_text = text
    msg.scheduled_for = None
    if getattr(adapters.email, "hands_off", False):
        msg.delivery_status = DeliveryStatus.DRAFTED
    else:
        msg.sent_at = datetime.now(UTC)
        msg.delivery_status = DeliveryStatus.SENT
    await session.flush()
    return msg


class MarkSentError(Exception):
    pass


async def mark_sent(session: AsyncSession, message_id: uuid.UUID, *, by: str) -> Message:
    """The human pressed Send in Gmail: record the send and start the cooldown."""
    msg = await session.get(Message, message_id)
    if msg is None:
        raise KeyError(message_id)
    if msg.delivery_status != DeliveryStatus.DRAFTED:
        raise MarkSentError(f"message is {msg.delivery_status}, not a draft waiting to be sent")
    now = datetime.now(UTC)
    msg.sent_at, msg.delivery_status = now, DeliveryStatus.SENT
    proposal = await session.get(Proposal, msg.proposal_id)
    lead = await session.get(Lead, proposal.lead_id) if proposal else None
    if lead is not None:
        if msg.follow_up_number == 0:
            lead.status, lead.status_reason = LeadStatus.SENT, f"sent from Gmail ({by})"
        business = await session.get(Business, lead.business_id) if lead.business_id else None
        if business is not None:
            rs = await runtime_settings.load(session)
            business.cooldown_until = now + timedelta(days=rs.cooldown_days)
    label = "Follow-up" if msg.follow_up_number else "Proposal"
    await activity.emit(session, "email_sent", f"{label} sent from Gmail to {msg.to_email} "
                        f"(marked by {by})", lead_id=lead.id if lead else None, agent="outreach")  # fmt: skip
    await session.flush()
    return msg


SENT_CHECK_BATCH = 60  # drafts looked up in Gmail per run (one IMAP login)


async def sync_sent_drafts(
    session: AsyncSession, adapters: Any, *, limit: int | None = SENT_CHECK_BATCH
) -> dict[str, int]:
    """Drafts a person already sent from Gmail are recorded as sent (lead to Completed,
    cooldown started, follow-ups scheduled), exactly as if "Mark as sent" was pressed. A random
    batch per run, so drafts that are never sent cannot keep the others from being checked."""
    from app.adapters.gmail import SentQuery  # noqa: PLC0415

    sent_states = getattr(adapters.email, "sent_states", None)
    counts = {"checked": 0, "sent": 0, "still_drafts": 0, "gone": 0}
    if sent_states is None:
        return counts
    query = select(Message).where(
        Message.delivery_status == DeliveryStatus.DRAFTED,
        Message.sent_at.is_(None),
        Message.provider_id.is_not(None),
    )
    if limit is not None:
        query = query.order_by(func.random()).limit(limit)
    waiting = (await session.execute(query)).scalars().all()
    if not waiting:
        return counts
    try:
        states = await sent_states([
            SentQuery(str(m.provider_id), m.to_email or "", m.subject or "",
                      m.created_at - timedelta(days=1))
            for m in waiting
        ])  # fmt: skip
    except (OSError, imaplib.IMAP4.error) as exc:
        logger.warning("could not check Gmail for sent drafts: %s", exc)
        return counts
    for msg, state in zip(waiting, states, strict=True):
        counts["checked"] += 1
        if state == "sent":
            await mark_sent(session, msg.id, by="found in Gmail Sent")
            counts["sent"] += 1
        else:
            counts["still_drafts" if state == "draft" else "gone"] += 1
    return counts


async def schedule(session: AsyncSession, *, proposal: Proposal, to: str, at: datetime,
                   follow_up_number: int = 0, subject: str | None = None) -> Message:  # fmt: skip
    key = f"{proposal.id}:{follow_up_number}"
    msg = (
        await session.execute(select(Message).where(Message.idempotency_key == key))
    ).scalar_one_or_none()
    if msg is None:
        msg = Message(proposal_id=proposal.id, to_email=to, idempotency_key=key,
                      follow_up_number=follow_up_number, subject=subject)  # fmt: skip
        session.add(msg)
    msg.scheduled_for = at
    msg.delivery_status = DeliveryStatus.SCHEDULED
    await session.flush()
    return msg


async def upgrade_compose_links(
    session: AsyncSession, settings: Settings, adapters: Adapters, *, limit: int = 50
) -> int:
    """Turn compose links made while no App Password was set, and drafts made under an earlier
    sender address, into drafts of the current Gmail account.

    A compose link carries only the text, and an old account's draft is not in today's Drafts
    folder; the same message (same idempotency key and Message row) goes into Gmail Drafts with
    its attachments. Returns how many were (re)drafted.
    """
    from app.services.email_links import LocalLinkError  # noqa: PLC0415
    from app.services.proposal_render import refresh_body  # noqa: PLC0415 (imports this module)

    if getattr(adapters.email, "delivery", None) != "draft":
        return 0
    # Message-IDs carry the sender's domain (see the Gmail adapter's message_id).
    domain = getattr(adapters.email, "sender", "").rsplit("@", 1)[-1]
    rows = (
        await session.execute(
            select(Message, Proposal, Lead)
            .join(Proposal, Proposal.id == Message.proposal_id)
            .join(Lead, Lead.id == Proposal.lead_id)
            .where(
                Message.delivery_status == DeliveryStatus.DRAFTED,
                Message.sent_at.is_(None),
                or_(
                    Message.provider_id.like("compose:%"),
                    and_(literal(bool(domain)), Message.provider_id.not_like(f"%@{domain}>")),
                ),
                Message.follow_up_number == 0,
            )
            .order_by(Message.created_at)
            .limit(limit)
        )
    ).all()
    upgraded = 0
    for msg, proposal, lead in rows:
        await refresh_body(session, settings, adapters, proposal, lead)
        try:
            email = outgoing(settings, adapters, lead=lead, to=msg.to_email,
                             subject=msg.subject or proposal.subject, html=proposal.body_html,
                             text=proposal.body_text, attachments=proposal.attachments,
                             idempotency_key=msg.idempotency_key)  # fmt: skip
        except LocalLinkError as exc:
            logger.warning("compose link %s kept: %s", msg.id, exc)
            continue
        await quota.consume(session, "gmail_draft", agent="outreach", lead_id=lead.id,
                            description=f"draft from compose link: {email.subject}"[:200])  # fmt: skip
        provider_id = await adapters.email.send(email)
        msg.provider_id, msg.message_id_header = provider_id, provider_id
        msg.subject, msg.body_text = email.subject, proposal.body_text
        await activity.emit(session, "email_drafted", f"Proposal for {msg.to_email} is now in "
                            "Gmail Drafts with its files: press Send, then Mark as sent",
                            lead_id=lead.id, agent="outreach")  # fmt: skip
        upgraded += 1
    await session.flush()
    return upgraded
