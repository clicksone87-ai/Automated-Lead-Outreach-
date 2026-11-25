"""An approved email held for a placeholder sender identity is resumed once it is real."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.config import POSTAL_HOLD, SENDER_HOLD
from app.db.models import Business, Lead, LeadStatus
from app.db.session import session_scope
from app.orchestrator import lanes, scheduler

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("db")]


async def _lead(status: LeadStatus, reason: str) -> uuid.UUID:
    async with session_scope() as s:
        biz = Business(name="Hub City Plumbing", normalized_name="hub city plumbing", country="US")
        s.add(biz)
        await s.flush()
        lead = Lead(
            business_id=biz.id, source="search_api", source_url="https://hubcity.example/",
            source_item_id=uuid.uuid4().hex, trigger_type="explicit_request", country="US",
            language="en", pipeline_state={}, status=status, status_reason=reason,
        )  # fmt: skip
        s.add(lead)
        await s.flush()
        return lead.id


async def test_held_leads_resume_only_once_the_sender_is_real(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    held = await _lead(LeadStatus.APPROVED, SENDER_HOLD)
    other = await _lead(LeadStatus.APPROVED, "send limit reached — will retry")
    async with session_scope() as s:
        assert await lanes.held_for_sender(s) == [held]

    queued: list[uuid.UUID] = []

    async def fake_enqueue(ids: Any) -> int:
        queued.extend(ids)
        return len(ids)

    monkeypatch.setattr(lanes, "enqueue_drafts", fake_enqueue)
    monkeypatch.setattr(lanes, "due_for_drafts", lambda *a, **k: _none())

    monkeypatch.setattr(scheduler, "sender_placeholders", lambda s: ["SENDER_BUSINESS_NAME"])
    await scheduler.draft_sweep({})
    assert queued == []  # still a placeholder: nothing is drafted

    monkeypatch.setattr(scheduler, "sender_placeholders", lambda s: [])
    await scheduler.draft_sweep({})
    assert queued == [held] and other not in queued


async def test_postal_holds_resume_only_once_an_address_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    held = await _lead(LeadStatus.APPROVED, POSTAL_HOLD)
    async with session_scope() as s:
        assert await lanes.held_for_sender(s) == []
        assert await lanes.held_for_sender(s, postal_set=True) == [held]

    queued: list[uuid.UUID] = []

    async def fake_enqueue(ids: Any) -> int:
        queued.extend(ids)
        return len(ids)

    monkeypatch.setattr(lanes, "enqueue_drafts", fake_enqueue)
    monkeypatch.setattr(lanes, "due_for_drafts", lambda *a, **k: _none())
    monkeypatch.setattr(scheduler, "sender_placeholders", lambda s: [])

    monkeypatch.setattr(scheduler, "postal_address_set", lambda s: False)
    await scheduler.draft_sweep({})
    assert queued == []  # no address yet: the US email keeps waiting

    monkeypatch.setattr(scheduler, "postal_address_set", lambda s: True)
    await scheduler.draft_sweep({})
    assert queued == [held]


async def _none() -> list[uuid.UUID]:
    return []
