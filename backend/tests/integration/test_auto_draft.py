"""Owner decision 2026-11-28: emails for leads with a verified address go straight to Gmail
Drafts (a person still presses Send in Gmail) instead of waiting in the approval queue."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select

from app.adapters.gmail import GmailComposeLink
from app.adapters.registry import build_adapters
from app.db.models import ApprovalStatus, DeliveryStatus, Lead, LeadStatus, Message, Proposal
from app.db.session import session_scope
from app.orchestrator import lanes
from app.services import auto_draft, runtime_settings
from tests.integration.test_gmail_outreach import FakeImap, _gmail
from tests.integration.test_outreach import RecordingEmail, _lead, _propose, _send, _settings

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("db")]

SENDER = "evolve@agency.example"


async def _proposal(lead_id: object) -> Proposal:
    async with session_scope() as s:
        return (await s.execute(select(Proposal).where(Proposal.lead_id == lead_id))).scalar_one()


async def test_email_lead_goes_to_gmail_drafts_without_the_approval_queue(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    lead_id = await _lead(settings)
    adapters = build_adapters(settings)
    adapters.email = _gmail()
    outcome = await _propose(settings, lead_id, adapters)
    assert outcome.status == LeadStatus.APPROVED and "Gmail Drafts" in outcome.reason
    p = await _proposal(lead_id)
    assert (
        p.approval_status == ApprovalStatus.APPROVED and p.approved_by == auto_draft.AUTO_DRAFT_BY
    )

    # The outreach step then makes the draft; nothing is sent until a person presses Send.
    sent = await _send(settings, lead_id, _gmail())
    assert sent.status == LeadStatus.AWAITING_SEND
    assert len(FakeImap.instances[-1].appended) == 1  # one draft in the Drafts folder
    async with session_scope() as s:
        msg = (await s.execute(select(Message))).scalar_one()
    assert msg.delivery_status == DeliveryStatus.DRAFTED and msg.sent_at is None


@pytest.mark.parametrize("adapter", ["sends_itself", "compose_link"])
async def test_without_real_gmail_drafts_emails_wait_for_approval(
    tmp_path: Path, adapter: str
) -> None:
    """An adapter that sends by itself needs the approval queue; without the App Password the
    email waits there too, so it becomes a real draft once the password is added."""
    settings = _settings(tmp_path)
    lead_id = await _lead(settings)
    adapters = build_adapters(settings)
    adapters.email = RecordingEmail() if adapter == "sends_itself" else GmailComposeLink(SENDER)
    outcome = await _propose(settings, lead_id, adapters)
    assert outcome.status == LeadStatus.AWAITING_APPROVAL
    assert (await _proposal(lead_id)).approval_status == ApprovalStatus.PENDING


async def test_switched_off_every_email_waits_for_approval(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    lead_id = await _lead(settings)
    async with session_scope() as s:
        await runtime_settings.update(s, {"gmail_auto_draft": False}, changed_by="test")
    adapters = build_adapters(settings)
    adapters.email = _gmail()
    outcome = await _propose(settings, lead_id, adapters)
    assert outcome.status == LeadStatus.AWAITING_APPROVAL


async def test_sweep_moves_waiting_emails_to_gmail_unless_assets_are_due(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    first, second = (
        await _lead(settings),
        await _lead(settings, email="hi@second.example", domain="second.example"),
    )
    adapters = build_adapters(settings)
    adapters.email = RecordingEmail()
    for lead_id in (first, second):
        outcome = await _propose(settings, lead_id, adapters)
        assert outcome.status == LeadStatus.AWAITING_APPROVAL
        async with session_scope() as s:  # what the pipeline records for the outcome
            lead = await s.get(Lead, lead_id)
            assert lead is not None
            lead.status = outcome.status

    async def assets_due(session: object, lead: Lead, brief: object) -> bool:
        return lead.id == second  # its logos and preview are still being made

    monkeypatch.setattr(lanes, "outstanding", assets_due)
    async with session_scope() as s:
        rs = await runtime_settings.load(s)
        assert await auto_draft.approve_pending(s, rs, RecordingEmail()) == []
        assert await auto_draft.approve_pending(s, rs, GmailComposeLink(SENDER)) == []
        assert await auto_draft.approve_pending(s, rs, _gmail()) == [first]
    assert (await _proposal(first)).approval_status == ApprovalStatus.APPROVED
    assert (await _proposal(second)).approval_status == ApprovalStatus.PENDING
    async with session_scope() as s:
        lead = await s.get(Lead, first)
    assert lead is not None and lead.status == LeadStatus.APPROVED
