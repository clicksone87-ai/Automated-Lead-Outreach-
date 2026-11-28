"""Completed leads: outreach is done (sent by Gmail or by hand, replied, won or lost).

Each lead comes with what was sent, when, how and to whom, and any replies, read from the
messages, manual-outreach and replies tables (nothing here is estimated).
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Business, Lead, ManualOutreach, Message, Proposal, Reply
from app.services.not_useful_leads import COMPLETED


class SentItem(BaseModel):
    kind: str  # "email" (Gmail) | "manual" (sent by hand on a platform or contact form)
    sent_at: datetime
    to: str | None
    channel: str
    subject: str | None
    text: str | None
    follow_up_number: int = 0
    by: str | None = None


class ReplyItem(BaseModel):
    received_at: datetime
    from_email: str
    subject: str | None
    classification: str | None
    text: str | None


class CompletedRow(BaseModel):
    id: uuid.UUID
    title: str | None
    business_name: str | None
    source: str
    source_url: str
    country: str | None
    service_needed: list[str]
    status: str
    first_sent_at: datetime | None
    last_sent_at: datetime | None
    sent: list[SentItem]
    replies: list[ReplyItem]


class CompletedPage(BaseModel):
    items: list[CompletedRow]
    total: int
    page: int
    page_size: int


async def list_completed(
    session: AsyncSession, *, q: str | None = None, page: int = 1, page_size: int = 50
) -> CompletedPage:
    stmt = (
        select(Lead, Business.name)
        .outerjoin(Business, Business.id == Lead.business_id)
        .where(Lead.status.in_([str(s) for s in COMPLETED]))
    )
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Lead.title.ilike(like), Business.name.ilike(like)))
    total = (
        await session.execute(select(func.count()).select_from(stmt.order_by(None).subquery()))
    ).scalar_one()
    rows = (
        await session.execute(
            stmt.order_by(Lead.updated_at.desc(), Lead.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    ids = [lead.id for lead, _ in rows]
    sent: dict[uuid.UUID, list[SentItem]] = defaultdict(list)
    replies: dict[uuid.UUID, list[ReplyItem]] = defaultdict(list)
    if ids:
        emails = await session.execute(
            select(Message, Proposal.lead_id)
            .join(Proposal, Proposal.id == Message.proposal_id)
            .where(Proposal.lead_id.in_(ids), Message.sent_at.is_not(None))
        )
        for msg, lead_id in emails.all():
            assert msg.sent_at is not None
            sent[lead_id].append(SentItem(kind="email", sent_at=msg.sent_at, to=msg.to_email,
                                          channel="gmail", subject=msg.subject, text=msg.body_text,
                                          follow_up_number=msg.follow_up_number))  # fmt: skip
        manual = await session.execute(
            select(ManualOutreach).where(
                ManualOutreach.lead_id.in_(ids), ManualOutreach.sent_at.is_not(None)
            )
        )
        for item in manual.scalars():
            assert item.sent_at is not None
            drafts = item.drafts if isinstance(item.drafts, dict) else {}
            text = drafts.get("dm") or drafts.get("comment") or drafts.get("contact_form")
            sent[item.lead_id].append(SentItem(kind="manual", sent_at=item.sent_at,
                                               to=item.post_link, channel=item.channel,
                                               subject=None, text=text, by=item.sent_by))  # fmt: skip
        got = await session.execute(select(Reply).where(Reply.lead_id.in_(ids)))
        for r in got.scalars():
            if r.lead_id is not None:
                replies[r.lead_id].append(ReplyItem(received_at=r.received_at,
                                                    from_email=r.from_email, subject=r.subject,
                                                    classification=r.classification,
                                                    text=(r.body_text or "")[:4000]))  # fmt: skip
    items = []
    for lead, name in rows:
        history = sorted(sent.get(lead.id, []), key=lambda x: x.sent_at)
        items.append(
            CompletedRow(
                id=lead.id,
                title=lead.title,
                business_name=name,
                source=lead.source,
                source_url=lead.source_url,
                country=lead.country,
                service_needed=list(lead.service_needed or []),
                status=str(lead.status),
                first_sent_at=history[0].sent_at if history else None,
                last_sent_at=history[-1].sent_at if history else None,
                sent=history,
                replies=sorted(replies.get(lead.id, []), key=lambda r: r.received_at),
            )
        )
    return CompletedPage(items=items, total=int(total), page=page, page_size=page_size)
