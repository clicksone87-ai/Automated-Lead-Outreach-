"""Owner decisions 2026-11-28: a lead with a known need but no contact still gets its drafts and
waits in Manual outreach for a person to find a contact; deleted leads go to a 15-day trash
(restorable); sent leads leave the Leads list for Completed, with what was sent and when."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.adapters.fetcher import SafeFetcher
from app.adapters.registry import build_adapters
from app.agents.contact_enrichment.agent import ContactEnrichmentAgent
from app.config import Settings
from app.db.models import (
    ApprovalStatus,
    Business,
    Contact,
    Lead,
    LeadStatus,
    ManualOutreach,
    ManualOutreachStatus,
    Message,
    Proposal,
)
from app.db.session import session_scope
from app.orchestrator import runs
from app.orchestrator.agents import AgentContext
from app.services import trash

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("db")]


async def _lead(*, services: list[str], status: str = LeadStatus.QUALIFIED) -> uuid.UUID:
    async with session_scope() as s:
        biz = Business(name="Leeds Joinery", normalized_name=uuid.uuid4().hex, country="GB")
        s.add(biz)
        await s.flush()
        lead = Lead(business_id=biz.id, source="web_directory", source_url="https://forum.test/t/7",
                    source_item_id=uuid.uuid4().hex, trigger_type="no_website",
                    title="Joinery needs a website", raw_text="We need a website and a logo.",
                    country="GB", language="en", service_needed=services, status=status,
                    pipeline_state={})  # fmt: skip
        s.add(lead)
        await s.flush()
        return lead.id


async def _enrich(lead_id: uuid.UUID) -> Any:
    settings = Settings(_env_file=None, demo_mode=False, data_dir=Path("./.test-data"))  # type: ignore[call-arg]
    adapters = build_adapters(settings)
    adapters.fetcher = SafeFetcher(
        "TestBot/1.0",
        transport=httpx.MockTransport(lambda r: httpx.Response(404)),
        min_interval_s=0,
    )
    async with session_scope() as s:
        return await runs.execute(
            AgentContext(s, adapters, settings), ContactEnrichmentAgent(), lead_id
        )


async def test_known_need_without_contact_waits_for_a_person_to_find_one() -> None:
    lead_id = await _lead(services=["website", "logo"])
    outcome = await _enrich(lead_id)
    assert outcome.proceed and outcome.status == LeadStatus.CONTACT_FOUND
    assert "a person searches" in outcome.reason
    async with session_scope() as s:
        lead = await s.get(Lead, lead_id)
        assert lead is not None and lead.pipeline_state["contact_channel"] == "find_contact"
        contact = (await s.execute(select(Contact))).scalar_one()
        assert contact.type == "find_contact" and contact.value == "https://forum.test/t/7"


async def test_unknown_need_without_contact_is_still_not_useful() -> None:
    lead_id = await _lead(services=[])
    outcome = await _enrich(lead_id)
    assert outcome.status == LeadStatus.NOT_USEFUL


async def _find_item(lead_id: uuid.UUID) -> uuid.UUID:
    async with session_scope() as s:
        s.add(Proposal(lead_id=lead_id, version=1, language="en", subject="Ideas for your site",
                       body_html="<p>Hi</p>", body_text="Hi, we made a few drafts for you.",
                       approval_status=ApprovalStatus.PENDING,
                       draft={"track_b": {"channel": "find_contact", "route": "https://forum.test/t/7",
                                          "comment": "c", "dm": "Hi! We made drafts.", "contact_form": "f"}}))  # fmt: skip
        item = ManualOutreach(lead_id=lead_id, channel="find_contact",
                              post_link="https://forum.test/t/7", drafts={"dm": "Hi! We made drafts."})  # fmt: skip
        s.add(item)
        await s.flush()
        return item.id


async def test_found_email_hands_the_drafted_email_to_gmail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Saving an email approves the drafted email for that address and queues it for its
    Gmail draft; the item leaves Manual outreach."""
    from app.api import outreach_routes  # noqa: PLC0415
    from app.main import create_app  # noqa: PLC0415

    queued: list[uuid.UUID] = []

    async def fake_enqueue(lead_id: uuid.UUID) -> bool:
        queued.append(lead_id)
        return True

    monkeypatch.setattr(outreach_routes, "enqueue_pipeline", fake_enqueue)
    lead_id = await _lead(services=["website"], status=LeadStatus.AWAITING_APPROVAL)
    item_id = await _find_item(lead_id)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        [item] = (await client.get("/api/manual-outreach")).json()
        assert item["step"] == "find_contact" and item["gmail_compose_url"] is None
        bad = await client.post(
            f"/api/manual-outreach/{item_id}/contact-found", json={"value": "nope"}
        )
        assert bad.status_code == 409
        found = (await client.post(f"/api/manual-outreach/{item_id}/contact-found",
                                   json={"value": "hello@leedsjoinery.co.uk", "done_by": "owner"})).json()  # fmt: skip
        assert found["status"] == ManualOutreachStatus.DONE and found["queued_for_gmail"] is True
        assert queued == [lead_id]
        assert (await client.get("/api/manual-outreach")).json() == []
    async with session_scope() as s:
        email = (await s.execute(select(Contact).where(Contact.type == "email"))).scalar_one()
        proposal = (await s.execute(select(Proposal))).scalar_one()
        lead = await s.get(Lead, lead_id)
    assert email.value == "hello@leedsjoinery.co.uk" and email.verification_status == "valid"
    assert proposal.approval_status == ApprovalStatus.APPROVED and proposal.approved_by == "owner"
    assert proposal.to_email == email.value and proposal.contact_id == email.id
    assert lead is not None and lead.status == LeadStatus.APPROVED


async def test_found_link_is_kept_for_sending_by_hand_and_completes_the_lead() -> None:
    from app.main import create_app  # noqa: PLC0415
    from app.services import manual_outreach  # noqa: PLC0415

    link = "https://www.facebook.com/leedsjoinery"
    lead_id = await _lead(services=["website"], status=LeadStatus.AWAITING_APPROVAL)
    item_id = await _find_item(lead_id)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        found = (await client.post(f"/api/manual-outreach/{item_id}/contact-found",
                                   json={"value": link})).json()  # fmt: skip
        assert found["found_contact"] == link and found["step"] == "prepare_assets"
        assert found["status"] == ManualOutreachStatus.PENDING and not found["queued_for_gmail"]
        # A redraft only knows the original post link; the found contact is kept.
        async with session_scope() as s:
            await manual_outreach.sync_queue(s)
        async with session_scope() as s:
            item = await s.get(ManualOutreach, item_id)
        assert item is not None and item.post_link == link
        sent = await client.post(
            f"/api/manual-outreach/{item_id}/mark-sent", json={"done_by": "owner"}
        )
        assert sent.status_code == 200
        # Completed leads leave the Leads list and show what was sent, when and to whom.
        assert str(lead_id) not in {
            r["id"] for r in (await client.get("/api/leads")).json()["items"]
        }
        done = (await client.get("/api/completed")).json()
        [row] = done["items"]
        assert row["id"] == str(lead_id) and row["status"] == LeadStatus.SENT
        [history] = row["sent"]
        assert history["kind"] == "manual" and history["to"] == link
        assert history["text"] == "Hi! We made drafts." and history["by"] == "owner"
        assert row["first_sent_at"] == history["sent_at"]


async def test_gmail_sends_are_kept_in_the_completed_history() -> None:
    lead_id = await _lead(services=["website"], status=LeadStatus.SENT)
    sent_at = datetime.now(UTC) - timedelta(days=2)
    async with session_scope() as s:
        p = Proposal(
            lead_id=lead_id,
            version=1,
            language="en",
            subject="Your new website",
            body_html="<p>x</p>",
            body_text="x",
            approval_status=ApprovalStatus.APPROVED,
        )
        s.add(p)
        await s.flush()
        s.add(Message(proposal_id=p.id, to_email="owner@biz.example", idempotency_key="k1",
                      subject="Your new website", body_text="Hello, here are the drafts.",
                      sent_at=sent_at, delivery_status="sent"))  # fmt: skip
    from app.services import completed  # noqa: PLC0415

    async with session_scope() as s:
        page = await completed.list_completed(s)
    [row] = page.items
    [email] = row.sent
    assert (email.kind, email.channel, email.to, email.subject) == (
        "email",
        "gmail",
        "owner@biz.example",
        "Your new website",
    )
    assert email.text == "Hello, here are the drafts." and email.sent_at == sent_at


async def test_trash_restores_until_purged_after_15_days() -> None:
    lead_id = await _lead(services=["logo"], status=LeadStatus.AWAITING_APPROVAL)
    item_id = await _find_item(lead_id)
    async with session_scope() as s:
        lead = await s.get(Lead, lead_id)
        assert lead is not None
        await trash.trash(s, lead, by="owner", reason="no contact found")
        with pytest.raises(trash.TrashError):
            await trash.trash(s, lead, by="owner", reason="again")
    async with session_scope() as s:
        assert (await s.get(ManualOutreach, item_id)).status == ManualOutreachStatus.SKIPPED  # type: ignore[union-attr]
        lead = await s.get(Lead, lead_id)
        assert lead is not None
        await trash.restore(s, lead, by="owner")
        assert lead.status == LeadStatus.AWAITING_APPROVAL and lead.trashed_at is None
        assert (await s.get(ManualOutreach, item_id)).status == ManualOutreachStatus.PENDING  # type: ignore[union-attr]
        await trash.trash(s, lead, by="owner", reason="no contact found")
        lead.trashed_at = datetime.now(UTC) - timedelta(days=14)
    async with session_scope() as s:
        assert await trash.purge(s) == 0  # 14 days: still restorable
        lead = await s.get(Lead, lead_id)
        assert lead is not None
        lead.trashed_at = datetime.now(UTC) - timedelta(days=15, minutes=1)
    async with session_scope() as s:
        assert await trash.purge(s) == 1
    async with session_scope() as s:
        assert await s.get(Lead, lead_id) is None
        assert await s.get(ManualOutreach, item_id) is None  # deleted with the lead


async def test_trash_and_restore_through_the_api() -> None:
    from app.main import create_app  # noqa: PLC0415

    lead_id = await _lead(services=["website"])
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.post(f"/api/leads/{lead_id}/trash", json={"reason": "duplicate business"})
        assert r.status_code == 200 and r.json()["status"] == LeadStatus.TRASHED
        assert (await client.post(f"/api/leads/{lead_id}/trash", json={})).status_code == 409
        [row] = (await client.get("/api/trash")).json()["items"]
        assert row["reason"] == "deleted by dashboard: duplicate business"
        back = await client.post(f"/api/trash/{lead_id}/restore", json={})
        assert back.status_code == 200 and back.json()["status"] == LeadStatus.QUALIFIED
        assert (await client.post(f"/api/trash/{lead_id}/restore", json={})).status_code == 409
        assert (await client.post(f"/api/trash/{uuid.uuid4()}/restore", json={})).status_code == 404


async def test_reopen_no_contact_reruns_only_leads_with_a_known_need() -> None:
    from app.db.models import AgentRun, RunStatus  # noqa: PLC0415
    from app.services.not_useful import NotUsefulReason, mark  # noqa: PLC0415
    from app.services.reopen_no_contact import reopen_no_contact  # noqa: PLC0415

    known = await _lead(services=["logo"])
    unknown = await _lead(services=[])
    async with session_scope() as s:
        for lead_id in (known, unknown):
            lead = await s.get(Lead, lead_id)
            assert lead is not None
            mark(lead, NotUsefulReason.NO_CONTACT, "no route found")
            s.add(AgentRun(agent="contact_enrichment", lead_id=lead_id, status=RunStatus.SUCCEEDED,
                           attempts=1, output={"proceed": False}))  # fmt: skip
    async with session_scope() as s:
        assert await reopen_no_contact(s, dry_run=True) == [known]
    async with session_scope() as s:
        assert await reopen_no_contact(s) == [known]
    async with session_scope() as s:
        lead = await s.get(Lead, known)
        assert (
            lead is not None
            and lead.status == LeadStatus.QUALIFIED
            and lead.not_useful_reason is None
        )
        run = (await s.execute(select(AgentRun).where(AgentRun.lead_id == known))).scalar_one()
        assert run.status == RunStatus.SKIPPED  # the step runs again instead of "already completed"
        still = await s.get(Lead, unknown)
        assert still is not None and still.status == LeadStatus.NOT_USEFUL
        assert await reopen_no_contact(s) == []  # idempotent


async def test_drafted_files_download_as_one_zip() -> None:
    import io  # noqa: PLC0415
    import zipfile  # noqa: PLC0415

    from app.adapters.registry import get_adapters  # noqa: PLC0415
    from app.main import create_app  # noqa: PLC0415

    lead_id = await _lead(services=["logo", "website"], status=LeadStatus.AWAITING_APPROVAL)
    storage = get_adapters().storage
    logo = storage.save_bytes(f"tests/{lead_id}/logo.png", b"\x89PNG logo")
    shot = storage.save_bytes(f"tests/{lead_id}/shot.png", b"\x89PNG shot")
    async with session_scope() as s:
        s.add(Proposal(lead_id=lead_id, version=1, language="en", subject="s", body_html="<p>x</p>",
                       body_text="x", approval_status=ApprovalStatus.PENDING,
                       attachments=[{"kind": "logo", "filename": "logo.png", "path": logo},
                                    {"kind": "preview", "filename": "logo.png", "path": shot},
                                    {"kind": "outside", "filename": "x", "path": "../../etc/passwd"}]))  # fmt: skip
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.get(f"/api/leads/{lead_id}/files.zip")
        none = await client.get(f"/api/leads/{uuid.uuid4()}/files.zip")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert "Leeds-Joinery-clicksone-drafts.zip" in r.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        # same names kept apart; a path outside the data folder is never read
        assert sorted(zf.namelist()) == ["logo-1.png", "logo.png"]
        assert zf.read("logo.png") == b"\x89PNG logo"
    assert none.status_code == 404


async def test_manual_leads_get_free_assets_automatically() -> None:
    """Logos and website previews are prepared ahead for leads a person reaches by hand, a few
    at a time, without the full audit; an unchecked contact route still waits to be confirmed."""
    from app.db.models import Brief  # noqa: PLC0415
    from app.orchestrator import lanes  # noqa: PLC0415
    from app.orchestrator.steps import FREE_ASSETS  # noqa: PLC0415
    from app.services import manual_outreach  # noqa: PLC0415

    items = []
    for _ in range(3):
        lead_id = await _lead(services=["logo", "website"], status=LeadStatus.AWAITING_APPROVAL)
        async with session_scope() as s:
            lead = await s.get(Lead, lead_id)
            assert lead is not None
            lead.pipeline_state = {"contact_id": str(uuid.uuid4())}
            s.add(Brief(lead_id=lead_id, data={"agents_to_run": ["audit", "proposal"]}))
            item = ManualOutreach(lead_id=lead_id, channel="contact_form",
                                  post_link="https://biz.example/contact", drafts={"dm": "Hi"})  # fmt: skip
            s.add(item)
            await s.flush()
            items.append((lead_id, item.id))
    async with session_scope() as s:
        assert await manual_outreach.backfill_assets(s, daily_limit=0) == []
        picked = await manual_outreach.backfill_assets(s, daily_limit=100)
    assert len(picked) == manual_outreach.BACKFILL_IN_FLIGHT
    async with session_scope() as s:
        lead = await s.get(Lead, picked[0])
        brief = await s.get(Brief, picked[0])
        [item] = [x for x in await manual_outreach.list_queue(s) if x["lead_id"] == picked[0]]
    assert lead is not None and lead.pipeline_state[FREE_ASSETS] is True
    assert brief is not None and "audit" not in brief.data["agents_to_run"]
    assert {"branding", "website_builder", "quality_check"} <= set(brief.data["agents_to_run"])
    assert item["assets_requested"]["by"] == "auto" and item["step"] == "confirm_contact"
    for lead_id in picked:  # as the scheduler does after queueing them
        await lanes.mark([lead_id], "heavy", queued=datetime.now(UTC).isoformat(),
                         requested_by=lanes.ASSET_BACKFILL)  # fmt: skip
    async with session_scope() as s:
        assert await manual_outreach.backfill_assets(s, daily_limit=100) == []  # two in flight
        assert await lanes.heavy_slots_left(s, 10) == 10  # the top-lead limit is untouched


async def test_free_runs_add_files_to_the_existing_draft_and_wait_for_text_quota() -> None:
    """A free asset run keeps the written messages (no LLM call) and only adds the files; with
    little text quota left, website leads wait while logo-only leads go ahead."""
    from app.adapters.registry import get_adapters  # noqa: PLC0415
    from app.agents.proposal.agent import ProposalAgent  # noqa: PLC0415
    from app.config import get_settings  # noqa: PLC0415
    from app.db.models import Brief  # noqa: PLC0415
    from app.orchestrator.steps import FREE_ASSETS  # noqa: PLC0415
    from app.services import manual_outreach  # noqa: PLC0415

    ids = []
    for services in (["website"], ["logo"]):
        lead_id = await _lead(services=services, status=LeadStatus.AWAITING_APPROVAL)
        async with session_scope() as s:
            lead = await s.get(Lead, lead_id)
            assert lead is not None
            lead.pipeline_state = {"contact_id": str(uuid.uuid4())}
            s.add(Brief(lead_id=lead_id, data={"agents_to_run": ["proposal"]}))
            s.add(ManualOutreach(lead_id=lead_id, channel="contact_form",
                                 post_link="https://biz.example/c", drafts={"dm": "Hi"}))  # fmt: skip
            s.add(Proposal(lead_id=lead_id, version=1, language="en", subject="Kept",
                           body_html="<p>x</p>", body_text="Written earlier.",
                           approval_status=ApprovalStatus.PENDING, draft={}))  # fmt: skip
        ids.append(lead_id)
    website_lead, logo_lead = ids
    async with session_scope() as s:
        assert await manual_outreach.backfill_assets(s, daily_limit=10, llm_left=50) == [logo_lead]
    async with session_scope() as s:
        lead = await s.get(Lead, logo_lead)
        assert lead is not None and lead.pipeline_state[FREE_ASSETS] is True
        out = await ProposalAgent().run(AgentContext(s, get_adapters(), get_settings()), logo_lead)
    assert out.status == LeadStatus.AWAITING_APPROVAL and "files added" in out.reason
    async with session_scope() as s:
        [p] = (
            (await s.execute(select(Proposal).where(Proposal.lead_id == logo_lead))).scalars().all()
        )
        assert (p.version, p.body_text) == (1, "Written earlier.")
    async with session_scope() as s:
        assert await manual_outreach.backfill_assets(s, daily_limit=10) == [website_lead]


async def test_audit_list_says_which_kind_and_whether_the_draft_is_ready() -> None:
    from app.db.models import Audit  # noqa: PLC0415
    from app.services import queries  # noqa: PLC0415

    waiting = await _lead(services=["seo"], status=LeadStatus.PAUSED_BUDGET)
    drafted = await _lead(services=["seo"], status=LeadStatus.AWAITING_APPROVAL)
    async with session_scope() as s:
        s.add(Audit(lead_id=waiting, url="https://a.example"))
        s.add(Audit(lead_id=drafted, url="https://b.example", report_pdf_path="audits/b.pdf"))
        s.add(Proposal(lead_id=drafted, version=1, language="en", subject="s", body_html="<p>x</p>",
                       body_text="x", approval_status=ApprovalStatus.PENDING))  # fmt: skip
    async with session_scope() as s:
        rows = {r.lead_id: r for r in (await queries.list_audits(s)).items}
    assert (rows[waiting].kind, rows[waiting].has_draft, rows[waiting].lead_status) == (
        "quick", False, "paused_budget")  # fmt: skip
    assert (rows[drafted].kind, rows[drafted].has_draft) == ("full", True)
