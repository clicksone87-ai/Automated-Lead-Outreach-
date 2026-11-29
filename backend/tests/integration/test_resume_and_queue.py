"""Approved emails that never reached Gmail are retried without a second draft, discovery jobs
do not pile up in a slow queue, and the provider check runs to the end. No live calls."""

from __future__ import annotations

import imaplib
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.adapters.registry import build_adapters
from app.agents.discovery.runner import ensure_source_rows
from app.config import SENDER_HOLD, get_settings
from app.db.models import (
    AgentRun,
    ApprovalStatus,
    Business,
    Lead,
    LeadStatus,
    Message,
    Proposal,
    RunStatus,
    Source,
)
from app.db.session import session_scope
from app.orchestrator import lanes, scheduler, worker
from app.services import provider_check
from tests.integration.test_gmail_outreach import FakeImap, _email, _gmail

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("db")]


async def _approved(
    *,
    status_reason: str = "going to Gmail Drafts",
    approval: ApprovalStatus = ApprovalStatus.APPROVED,
    failed_runs_hours_ago: tuple[float, ...] = (2,),
    message: bool = False,
    to_email: str | None = "owner@hubcity.example",
) -> uuid.UUID:
    async with session_scope() as s:
        name = f"biz {uuid.uuid4().hex}"
        biz = Business(name=name, normalized_name=name, country="US")
        s.add(biz)
        await s.flush()
        lead = Lead(
            business_id=biz.id, source="search_api", source_url="https://hubcity.example/",
            source_item_id=uuid.uuid4().hex, trigger_type="explicit_request", country="US",
            language="en", pipeline_state={}, status=LeadStatus.APPROVED,
            status_reason=status_reason,
        )  # fmt: skip
        s.add(lead)
        await s.flush()
        proposal = Proposal(
            lead_id=lead.id, language="en", subject="Hello", body_html="<p>Hi</p>",
            body_text="Hi", approval_status=approval, to_email=to_email,
        )  # fmt: skip
        s.add(proposal)
        await s.flush()
        for hours in failed_runs_hours_ago:
            at = datetime.now(UTC) - timedelta(hours=hours)
            s.add(AgentRun(agent="outreach", lead_id=lead.id, status=RunStatus.FAILED,
                           started_at=at, finished_at=at))  # fmt: skip
        if message:
            s.add(Message(proposal_id=proposal.id, to_email="owner@hubcity.example",
                          idempotency_key=f"{proposal.id}:0"))  # fmt: skip
        return lead.id


async def test_only_approved_emails_that_never_reached_gmail_are_retried() -> None:
    stuck = await _approved()
    never_tried = await _approved(failed_runs_hours_ago=())
    await _approved(failed_runs_hours_ago=(0.1,))  # tried a few minutes ago
    await _approved(failed_runs_hours_ago=(2, 3, 4, 5, 6))  # a person decides now
    await _approved(message=True)  # already drafted or scheduled
    await _approved(status_reason=SENDER_HOLD)  # waits for real sender details instead
    await _approved(approval=ApprovalStatus.PENDING)
    await _approved(to_email=None)  # contact form: a person sends it
    async with session_scope() as s:
        assert set(await lanes.approved_without_draft(s)) == {stuck, never_tried}


async def test_draft_sweep_queues_the_stuck_email(monkeypatch: pytest.MonkeyPatch) -> None:
    stuck = await _approved()
    queued: list[uuid.UUID] = []

    async def fake_enqueue(ids: Any) -> int:
        queued.extend(ids)
        return len(ids)

    monkeypatch.setattr(lanes, "enqueue_drafts", fake_enqueue)
    await scheduler.draft_sweep({})
    assert queued.count(stuck) == 1


class DroppingImap(FakeImap):
    """Stores the draft, then loses the connection before confirming it (first time only)."""

    stored: list[bytes] = []
    drop = True

    def append(self, folder: str, flags: str, date: Any, raw: bytes) -> tuple[str, list[bytes]]:
        DroppingImap.stored.append(raw)
        if DroppingImap.drop:
            DroppingImap.drop = False
            raise imaplib.IMAP4.abort("socket error: EOF")
        return "OK", [b"done"]

    def search(self, charset: Any, *criteria: str) -> tuple[str, list[bytes]]:
        wanted = criteria[-1].strip('"').encode()
        return "OK", [b"1" if any(wanted in raw for raw in DroppingImap.stored) else b""]


async def test_retry_after_a_dropped_connection_adds_no_second_draft() -> None:
    DroppingImap.stored, DroppingImap.drop = [], True
    gmail = _gmail()
    gmail._imap_factory = DroppingImap
    with pytest.raises(imaplib.IMAP4.abort):
        await gmail.send(_email())
    assert await gmail.send(_email()) == gmail.message_id("p1:0")
    assert len(DroppingImap.stored) == 1


async def test_a_waiting_source_run_is_not_queued_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    slots: list[tuple[str, str]] = []

    async def fake_enqueue(key: str, slot: str, **_: Any) -> bool:
        slots.append((key, slot))
        return True

    monkeypatch.setattr(scheduler, "enqueue_source", fake_enqueue)
    await scheduler.tick_sources({})
    first = list(slots)
    slots.clear()
    await scheduler.tick_sources({})
    assert first and slots == first  # same job ids, so the queue keeps one copy of each


async def test_a_stale_queued_copy_does_not_run_the_source_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with session_scope() as s:
        await ensure_source_rows(s, get_settings())
        row = await s.get(Source, "rss")
        assert row is not None
        row.last_run_at = datetime.now(UTC)

    async def never(*_: Any, **__: Any) -> None:
        raise AssertionError("the source ran although it was not due")

    monkeypatch.setattr(worker, "run_source", never)
    assert (await worker.run_source_job({}, "rss"))["status"] == "not_due"


async def test_provider_check_runs_to_the_end(monkeypatch: pytest.MonkeyPatch) -> None:
    real = provider_check.integration_status
    monkeypatch.setattr(
        provider_check,
        "integration_status",
        lambda s: {k: replace(v, state="off") for k, v in real(s).items()},  # no live calls
    )
    settings = get_settings()
    rows = await provider_check.check_all(settings, build_adapters(settings))
    assert {"gemini", "web", "gmail", "resend"} <= {r.provider for r in rows}
