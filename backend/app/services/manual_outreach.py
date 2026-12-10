"""Manual Track B outreach queue.

This module only stores copy-ready drafts and records what a person did. It never posts
comments, sends DMs or calls any outbound social/email posting adapter.

Steps on a queue item: a person confirms the contact route works, asks for assets (logo,
website preview or both; built on the heavy queue, then the message is redrafted with them),
sends the message on the platform by hand and marks it as sent, which starts the cooldown and
moves the lead to Completed.

Leads with a known need but no contact route ("find_contact") come here too: a person searches
for a way to reach them and records it, or moves the lead to the trash.
"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlsplit

import phonenumbers

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.adapters.gmail import compose_url
from app.config import get_settings
from app.db.models import (
    AgentRun,
    ApprovalStatus,
    Business,
    Contact,
    ContactType,
    Lead,
    LeadStatus,
    ManualOutreach,
    ManualOutreachStatus,
    Proposal,
    RunStatus,
    VerificationStatus,
)
from app.orchestrator import lanes
from app.services import activity, runtime_settings, trash
from app.services.families import SOCIAL, family_for
from app.services.not_useful_leads import working

FIND_CONTACT = str(ContactType.FIND_CONTACT)
EMAIL = re.compile(r"[^@\s/]+@[^@\s/]+\.[^@\s/]+")

STEP_STATE: dict[str, str] = {
    RunStatus.SUCCEEDED: "done",
    RunStatus.FAILED: "failed",
    RunStatus.SKIPPED: "skipped",
    RunStatus.RUNNING: "running",
    RunStatus.RETRYING: "running",
    RunStatus.QUEUED: "waiting",
}


class ManualOutreachError(Exception):
    """The step is not allowed in the item's current state (HTTP 409)."""


def _track_b_drafts(proposal: Proposal) -> dict[str, Any] | None:
    draft = proposal.draft if isinstance(proposal.draft, dict) else {}
    return _track_b_from(draft.get("track_b"))


def _track_b_from(track_b: Any) -> dict[str, Any] | None:
    if not isinstance(track_b, dict):
        return None
    comment = track_b.get("comment")
    dm = track_b.get("dm")
    contact_form = track_b.get("contact_form")
    route = track_b.get("route")
    channel = track_b.get("channel")
    if not any(isinstance(v, str) and v for v in (comment, dm, contact_form)):
        return None
    return {
        "comment": comment if isinstance(comment, str) else "",
        "dm": dm if isinstance(dm, str) else "",
        "contact_form": contact_form if isinstance(contact_form, str) else "",
        "post_link": route if isinstance(route, str) and route else None,
        "channel": channel if isinstance(channel, str) and channel else "manual",
    }


async def sync_queue(session: AsyncSession) -> int:
    """Create/update queue rows from the latest Track B proposal for each lead.

    Runs on every page load, so it reads only each lead's newest proposal and only its Track B
    part (loading every proposal with its email body took 40 s at a few thousand leads)."""
    latest = (
        await session.execute(
            select(Proposal.lead_id, Proposal.draft["track_b"])
            .distinct(Proposal.lead_id)
            .order_by(Proposal.lead_id, Proposal.created_at.desc(), Proposal.version.desc())
        )
    ).all()
    found: dict[uuid.UUID, dict[str, Any]] = {}
    for lead_id, raw in latest:
        track_b = _track_b_from(raw)
        if track_b is not None:
            found[lead_id] = track_b
    rows = (
        (
            await session.execute(
                select(ManualOutreach).where(ManualOutreach.lead_id.in_(list(found)))
            )
        )
        .scalars()
        .all()
        if found
        else []
    )
    by_key = {(r.lead_id, r.channel): r for r in rows}

    changed = 0
    for lead_id, track_b in found.items():
        existing = by_key.get((lead_id, track_b["channel"]))
        drafts = {
            "comment": track_b["comment"],
            "dm": track_b["dm"],
            "contact_form": track_b["contact_form"],
        }
        if existing is None:
            session.add(
                ManualOutreach(
                    lead_id=lead_id,
                    channel=track_b["channel"],
                    post_link=track_b["post_link"],
                    drafts=drafts,
                    status=ManualOutreachStatus.PENDING,
                )
            )
            changed += 1
        elif existing.drafts != drafts or (
            # A contact a person found is kept: the redraft only knows the original link.
            existing.post_link != track_b["post_link"] and existing.contact_confirmed_at is None
        ):
            if existing.contact_confirmed_at is None:
                existing.post_link = track_b["post_link"]
            existing.drafts = drafts
            changed += 1
    await session.flush()
    return changed


# ── reading the queue ───────────────────────────────────────────────────────


SOCIAL_HOSTS = ("facebook.com", "instagram.com", "tiktok.com", "x.com", "twitter.com", "reddit.com",
                "threads.net", "threads.com", "youtube.com", "linkedin.com")  # fmt: skip


def is_social(source: str, link: str | None) -> bool:
    """Found on a social platform, or reached through one."""
    if family_for(source) == SOCIAL:
        return True
    host = (urlsplit(link or "").hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in SOCIAL_HOSTS)


async def _latest_proposal(session: AsyncSession, lead_id: uuid.UUID) -> Proposal | None:
    return (
        await session.execute(
            select(Proposal)
            .where(
                Proposal.lead_id == lead_id, Proposal.approval_status != ApprovalStatus.SUPERSEDED
            )
            .order_by(Proposal.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


Run = tuple[str, str, datetime]  # agent, status, started_at


async def _latest_proposals(
    session: AsyncSession, lead_ids: list[uuid.UUID]
) -> dict[uuid.UUID, Proposal]:
    """`_latest_proposal` for many leads in one query, without the large HTML bodies."""
    rows = await session.execute(
        select(Proposal)
        .options(
            load_only(Proposal.lead_id, Proposal.subject, Proposal.body_text, Proposal.attachments)
        )
        .where(
            Proposal.lead_id.in_(lead_ids), Proposal.approval_status != ApprovalStatus.SUPERSEDED
        )
        .order_by(Proposal.lead_id, Proposal.version.desc())
        .distinct(Proposal.lead_id)
    )
    return {p.lead_id: p for p in rows.scalars()}


async def _runs(session: AsyncSession, lead_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[Run]]:
    """The agent runs of many leads, oldest first."""
    rows = await session.execute(
        select(AgentRun.lead_id, AgentRun.agent, AgentRun.status, AgentRun.started_at)
        .where(AgentRun.lead_id.in_(lead_ids), AgentRun.started_at.is_not(None))
        .order_by(AgentRun.started_at)
    )
    found: dict[uuid.UUID, list[Run]] = defaultdict(list)
    for lead_id, agent, status, started in rows.tuples():
        if lead_id is not None and started is not None:
            found[lead_id].append((agent, status, started))
    return found


def _progress(
    lead: Lead, requested: dict[str, Any] | None, runs: list[Run]
) -> dict[str, Any] | None:
    """Where the requested assets are: the heavy job's state plus each of its steps since the
    request (the final step is the message redrafted with the assets)."""
    if not requested:
        return None
    try:
        since = datetime.fromisoformat(str(requested.get("at")))
    except ValueError:
        since = datetime.min.replace(tzinfo=UTC)
    if since.tzinfo is None:
        since = since.replace(tzinfo=UTC)
    steps = [*requested.get("steps", []), "proposal"]
    # ordered by start: the last run wins
    latest = {agent: status for agent, status, started in runs if started >= since}
    heavy = lanes.state(lead)
    return {
        "status": heavy.get("status") or "queued",
        "reason": heavy.get("reason") or "",
        "steps": [
            {
                "step": step,
                "state": STEP_STATE.get(latest[step], "waiting") if step in latest else "waiting",
            }
            for step in steps
        ],
    }


def _next_step(
    item: ManualOutreach, progress: dict[str, Any] | None, *, whatsapp_ready: bool = False
) -> str:
    """What the person does next (the dashboard shows the matching button)."""
    if item.sent_at is not None:
        return "sent"
    if item.status != ManualOutreachStatus.PENDING:
        return str(item.status)
    if item.channel == FIND_CONTACT and item.contact_confirmed_at is None and not whatsapp_ready:
        return "find_contact"
    if item.contact_confirmed_at is None and not whatsapp_ready:
        return "confirm_contact"  # assets made ahead wait until the route is checked
    if not get_settings().asset_generation_enabled:
        return "ready_to_send"
    if progress is not None:
        status = progress["status"]
        if status in ("queued", "running"):
            return "preparing_assets"
        if status == "done":
            return "ready_to_send"
        return "assets_failed"
    return "prepare_assets"


def _item_out(
    item: ManualOutreach,
    lead: Lead,
    business: Business | None,
    proposal: Proposal | None,
    runs: list[Run],
) -> dict[str, object]:
    drafts = item.drafts if isinstance(item.drafts, dict) else {}
    progress = _progress(lead, item.assets_requested, runs)
    services = list(lead.service_needed or [])
    found = item.post_link if item.channel == FIND_CONTACT and item.contact_confirmed_at else None
    found_email = found if found and "@" in found and "/" not in found else None
    sender = get_settings().gmail_sender.strip()
    whatsapp_url = None
    phone = business.phone.strip() if business and business.phone else None
    message = drafts.get("dm") or drafts.get("comment") or drafts.get("contact_form") or ""
    if phone and message:
        try:
            parsed = phonenumbers.parse(phone, lead.country or None)
            if phonenumbers.is_valid_number(parsed):
                international = phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
                whatsapp_url = f"https://wa.me/{international[1:]}?text={quote(str(message))}"
        except phonenumbers.NumberParseException:
            pass
    return {
        "id": item.id,
        "lead_id": lead.id,
        "business_name": business.name if business else None,
        "lead_status": lead.status,
        "country": lead.country,
        "phone": phone,
        "whatsapp_url": whatsapp_url,
        "services": services,
        "channel": item.channel,
        # Social media leads are grouped apart in the dashboard.
        "social": is_social(lead.source, item.post_link),
        "post_link": item.post_link,
        "comment": drafts.get("comment", ""),
        "dm": drafts.get("dm", ""),
        "contact_form": drafts.get("contact_form", ""),
        "status": item.status,
        "step": _next_step(item, progress, whatsapp_ready=whatsapp_url is not None),
        "contact_confirmed_at": item.contact_confirmed_at,
        "contact_confirmed_by": item.contact_confirmed_by,
        "assets_suggested": lanes.suggested_kinds(services),
        "assets_requested": item.assets_requested,
        "assets_progress": progress,
        "attachments": [
            {"kind": a.get("kind"), "filename": a.get("filename"), "url": f"/api/files/{a['path']}"}
            for a in (proposal.attachments if proposal else []) or []
            if isinstance(a, dict) and a.get("path")
        ],
        "found_contact": found,
        # An email found by a person: Gmail opens with the drafted email; the files below are
        # attached from their download links.
        "gmail_compose_url": (
            compose_url(sender, found_email, proposal.subject, proposal.body_text)
            if found_email and sender and proposal
            else None
        ),
        "sent_at": item.sent_at,
        "sent_by": item.sent_by,
        "done_at": item.done_at,
        "done_by": item.done_by,
        "created_at": item.created_at,
    }


async def _one(
    session: AsyncSession, item: ManualOutreach, lead: Lead, business: Business | None
) -> dict[str, object]:
    proposal = await _latest_proposal(session, lead.id)
    runs = (await _runs(session, [lead.id])).get(lead.id, [])
    return _item_out(item, lead, business, proposal, runs)


async def list_queue(session: AsyncSession, status: str = "pending") -> list[dict[str, object]]:
    if status not in {"pending", "done", "skipped"}:
        raise ValueError("invalid status")
    rows = (
        await session.execute(
            select(ManualOutreach, Lead, Business)
            .join(Lead, Lead.id == ManualOutreach.lead_id)
            .outerjoin(Business, Business.id == Lead.business_id)
            .where(ManualOutreach.status == status, working())
            .order_by(ManualOutreach.created_at.asc())
        )
    ).all()
    proposals = await _latest_proposals(session, [lead.id for _, lead, _ in rows])
    runs = await _runs(session, [lead.id for item, lead, _ in rows if item.assets_requested])
    return [
        _item_out(item, lead, business, proposals.get(lead.id), runs.get(lead.id, []))
        for item, lead, business in rows
    ]


async def list_queue_page(
    session: AsyncSession,
    status: str = "pending",
    *,
    page: int = 1,
    page_size: int = 100,
    q: str | None = None,
    channel: str = "all",
) -> dict[str, object]:
    """Return one searchable slice so a large team queue stays quick to load and refresh."""
    if status not in {"pending", "done", "skipped"}:
        raise ValueError("invalid status")
    if channel not in {"all", "whatsapp", "other"}:
        raise ValueError("invalid outreach channel")
    filters = [ManualOutreach.status == status, working()]
    term = (q or "").strip()
    if term:
        filters.append(Business.name.ilike(f"%{term}%"))
    if channel != "all":
        candidate_filters = filters
        if channel == "whatsapp":
            candidate_filters = [*filters, Business.phone.is_not(None)]
        rows = (
            await session.execute(
                select(ManualOutreach, Lead, Business)
                .join(Lead, Lead.id == ManualOutreach.lead_id)
                .outerjoin(Business, Business.id == Lead.business_id)
                .where(*candidate_filters)
                .order_by(ManualOutreach.created_at.asc(), ManualOutreach.id.asc())
            )
        ).all()
        lead_ids = [lead.id for _, lead, _ in rows]
        proposals = await _latest_proposals(session, lead_ids)
        runs = await _runs(session, [item.lead_id for item, _, _ in rows if item.assets_requested])
        items = [
            _item_out(item, lead, business, proposals.get(lead.id), runs.get(lead.id, []))
            for item, lead, business in rows
        ]
        items = [item for item in items if bool(item["whatsapp_url"]) == (channel == "whatsapp")]
        total = len(items)
        offset = (page - 1) * page_size
        return {
            "items": items[offset : offset + page_size],
            "total": total,
            "page": page,
            "page_size": page_size,
        }

    total = int(
        (
            await session.execute(
                select(func.count(ManualOutreach.id))
                .join(Lead, Lead.id == ManualOutreach.lead_id)
                .outerjoin(Business, Business.id == Lead.business_id)
                .where(*filters)
            )
        ).scalar_one()
    )
    offset = (page - 1) * page_size
    rows = (
        await session.execute(
            select(ManualOutreach, Lead, Business)
            .join(Lead, Lead.id == ManualOutreach.lead_id)
            .outerjoin(Business, Business.id == Lead.business_id)
            .where(*filters)
            .order_by(ManualOutreach.created_at.asc(), ManualOutreach.id.asc())
            .limit(page_size)
            .offset(offset)
        )
    ).all()
    lead_ids = [lead.id for _, lead, _ in rows]
    proposals = await _latest_proposals(session, lead_ids)
    runs = await _runs(session, [item.lead_id for item, _, _ in rows if item.assets_requested])
    items = [
        _item_out(item, lead, business, proposals.get(lead.id), runs.get(lead.id, []))
        for item, lead, business in rows
    ]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


async def _load(
    session: AsyncSession, item_id: uuid.UUID
) -> tuple[ManualOutreach, Lead, Business | None] | None:
    item = await session.get(ManualOutreach, item_id)
    if item is None:
        return None
    lead = await session.get(Lead, item.lead_id)
    if lead is None:
        return None
    business = await session.get(Business, lead.business_id) if lead.business_id else None
    return item, lead, business


def _require_pending(item: ManualOutreach) -> None:
    if item.status != ManualOutreachStatus.PENDING:
        raise ManualOutreachError(f"item is {item.status}")


# ── the person's steps ──────────────────────────────────────────────────────


async def set_status(
    session: AsyncSession,
    item_id: uuid.UUID,
    status: ManualOutreachStatus,
    done_by: str,
) -> dict[str, object] | None:
    loaded = await _load(session, item_id)
    if loaded is None:
        return None
    item, lead, business = loaded
    item.status = status
    item.done_at = (
        datetime.now(UTC)
        if status in (ManualOutreachStatus.DONE, ManualOutreachStatus.SKIPPED)
        else None
    )
    item.done_by = done_by
    await session.flush()
    return await _one(session, item, lead, business)


async def confirm_contact(
    session: AsyncSession, item_id: uuid.UUID, by: str
) -> dict[str, object] | None:
    """The person checked the route reaches the lead; assets may now be prepared."""
    loaded = await _load(session, item_id)
    if loaded is None:
        return None
    item, lead, business = loaded
    _require_pending(item)
    if item.contact_confirmed_at is None:
        item.contact_confirmed_at, item.contact_confirmed_by = datetime.now(UTC), by
        await activity.emit(session, "manual_contact_confirmed",
                            f"Contact route confirmed on {item.channel} ({by})", lead_id=lead.id)  # fmt: skip
    await session.flush()
    return await _one(session, item, lead, business)


async def contact_failed(
    session: AsyncSession, item_id: uuid.UUID, by: str
) -> dict[str, object] | None:
    """No way to reach the lead: it moves to the trash (restorable for 15 days)."""
    loaded = await _load(session, item_id)
    if loaded is None:
        return None
    item, lead, business = loaded
    _require_pending(item)
    what = (
        "no contact found" if item.channel == FIND_CONTACT
        else f"{item.channel} route did not work"
    )  # fmt: skip
    await trash.trash(session, lead, by=by, reason=what)
    return await _one(session, item, lead, business)


async def contact_found(
    session: AsyncSession, item_id: uuid.UUID, value: str, by: str
) -> dict[str, object] | None:
    """The person found a way to reach a "find contact" lead (an email address or a profile /
    contact page link): it is stored as the lead's contact.

    An email address hands the lead over to Gmail: its drafted email is approved with that
    address and the item leaves this queue (the caller commits, then queues the lead, and the
    outreach step puts it in Gmail Drafts). A link keeps the item here to send by hand.
    """
    loaded = await _load(session, item_id)
    if loaded is None:
        return None
    item, lead, business = loaded
    _require_pending(item)
    if item.channel != FIND_CONTACT:
        raise ManualOutreachError("only leads without a contact need one found")
    found = value.strip()
    is_email = EMAIL.fullmatch(found) is not None
    if not is_email and not found.lower().startswith(("http://", "https://")):
        raise ManualOutreachError("enter an email address or a link starting with https://")
    proposal = await _latest_proposal(session, lead.id)
    if is_email and proposal is None:
        raise ManualOutreachError("the email for this lead is not drafted yet")
    runs = (await _runs(session, [lead.id])).get(lead.id, [])
    progress = _progress(lead, item.assets_requested, runs)
    if is_email and _next_step(item, progress) == "preparing_assets":
        # The redraft with the assets would replace the approved email without its address.
        raise ManualOutreachError("the assets are still being made: try again when they are ready")
    now = datetime.now(UTC)
    contact_id = None
    if business is not None:
        contact_id = (
            await session.execute(
                select(Contact.id).where(Contact.business_id == business.id, Contact.value == found)
            )
        ).scalar_one_or_none()
        if contact_id is None:
            contact = Contact(
                business_id=business.id,
                type=ContactType.EMAIL if is_email else ContactType.PLATFORM_REPLY,
                value=found,
                source_url=f"found by {by}",
                # A person checked it by hand; nothing is guessed.
                verification_status=VerificationStatus.VALID if is_email
                else VerificationStatus.NOT_APPLICABLE,
                verified_at=now if is_email else None,
            )  # fmt: skip
            session.add(contact)
            await session.flush()
            contact_id = contact.id
    item.post_link = found
    item.contact_confirmed_at, item.contact_confirmed_by = now, by
    await activity.emit(session, "manual_contact_found", f"Contact found by {by}: {found}",
                        lead_id=lead.id)  # fmt: skip
    if is_email and proposal is not None:
        # Saving the address is the person's approval of the drafted email.
        proposal.to_email, proposal.contact_id = found, contact_id
        proposal.approval_status = ApprovalStatus.APPROVED
        proposal.approved_by, proposal.approved_at = by, now
        lead.status, lead.status_reason = (
            LeadStatus.APPROVED,
            f"email found by {by}: going to Gmail Drafts",
        )
        item.status, item.done_at, item.done_by = ManualOutreachStatus.DONE, now, by
    await session.flush()
    return await _one(session, item, lead, business)


async def prepare_assets(
    session: AsyncSession, item_id: uuid.UUID, kinds: Iterable[str], by: str
) -> dict[str, object] | None:
    """Record the person's choice and set the brief up for exactly those assets. The caller
    commits and then queues the heavy job (never runs it in the request)."""
    loaded = await _load(session, item_id)
    if not get_settings().asset_generation_enabled:
        raise ManualOutreachError("Asset generation is paused during outreach")
    if loaded is None:
        return None
    item, lead, business = loaded
    _require_pending(item)
    # Leads still waiting for a contact get their assets too, so they are ready once found.
    if item.contact_confirmed_at is None and item.channel != FIND_CONTACT:
        raise ManualOutreachError("confirm that the contact works first")
    chosen = [k for k in lanes.ASSET_KINDS if k in set(kinds)]
    if not chosen:
        raise ManualOutreachError(f"choose at least one of: {', '.join(lanes.ASSET_KINDS)}")
    try:
        await lanes.request_assets(session, lead.id, kinds=chosen)
    except lanes.AssetsRequestError as exc:
        raise ManualOutreachError(str(exc)) from exc
    business_site = business is not None and bool(business.domain or business.has_website)
    item.assets_requested = {
        "kinds": chosen,
        "steps": lanes.steps_for_kinds(chosen, has_site=business_site),
        "at": datetime.now(UTC).isoformat(),
        "by": by,
    }
    await activity.emit(session, "manual_assets_requested",
                        f"Assets requested for manual outreach: {', '.join(chosen)} ({by})",
                        lead_id=lead.id)  # fmt: skip
    await session.flush()
    return await _one(session, item, lead, business)


BACKFILL_IN_FLIGHT = 2  # heavy jobs queued at once: real requests never wait behind many
# Website copy uses one text call per lead; below this many left today, it waits, so the
# free backfill never takes the calls that drafting messages needs.
BACKFILL_LLM_RESERVE = 150


async def backfill_assets(
    session: AsyncSession, *, daily_limit: int, llm_left: float = float("inf")
) -> list[uuid.UUID]:  # fmt: skip
    """Pick manual-outreach leads that still have no logo or website preview and set them up
    for a free asset run (in-house logos when needed, Groq copy, no Gemini or search credits).
    The person then only downloads the files and sends. Returns the lead ids to queue."""
    if daily_limit <= 0:
        return []
    now = datetime.now(UTC)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    heavy = Lead.lane_timings["heavy"]
    mine = func.coalesce(heavy["requested_by"].astext, "") == lanes.ASSET_BACKFILL
    queued_today = (
        await session.execute(select(func.count()).where(mine, heavy["queued"].astext >= today))
    ).scalar_one()
    unfinished = (
        await session.execute(select(Lead).where(mine, heavy["finished"].astext.is_(None)))
    ).scalars()
    running = [
        lead
        for lead in unfinished
        if lanes.heavy_in_progress((lead.lane_timings or {}).get("heavy") or {}, now)
    ]
    room = min(BACKFILL_IN_FLIGHT - len(running), daily_limit - int(queued_today))
    if room <= 0:
        return []
    rows = (
        await session.execute(
            select(ManualOutreach, Lead, Business)
            .join(Lead, Lead.id == ManualOutreach.lead_id)
            .outerjoin(Business, Business.id == Lead.business_id)
            .where(
                ManualOutreach.status == ManualOutreachStatus.PENDING,
                ManualOutreach.assets_requested.is_(None),
                Lead.status.in_([str(x) for x in lanes.HEAVY_READY]),
                working(),
            )
            .order_by(Lead.intent_score.desc().nulls_last(), Lead.created_at.desc())
            .limit(room * 200)
        )
    ).all()
    picked: list[uuid.UUID] = []
    for item, lead, business in rows:
        if len(picked) >= room:
            break
        kinds = lanes.suggested_kinds(lead.service_needed or [])
        if not kinds or lead.id in picked:
            continue
        if "logo" not in kinds:
            kinds = ["logo", *kinds]  # designed in code at no cost; the preview uses it
        if "website" in kinds and llm_left <= BACKFILL_LLM_RESERVE:
            continue  # logos alone need no text calls; previews wait for tomorrow's quota
        try:
            await lanes.request_assets(session, lead.id, kinds=kinds, free=True)
        except (lanes.AssetsRequestError, KeyError):
            continue
        has_site = business is not None and bool(business.domain or business.has_website)
        steps = lanes.steps_for_kinds(kinds, has_site=has_site)
        item.assets_requested = {
            "kinds": kinds,
            "steps": [s for s in steps if s != "audit"],
            "at": now.isoformat(),
            "by": "auto",
        }
        picked.append(lead.id)
    await session.flush()
    return picked


async def mark_sent(
    session: AsyncSession, item_id: uuid.UUID, by: str, *, include_details: bool = True
) -> dict[str, object] | None:
    """The person sent the message: record it, start the cooldown (as `sending.mark_sent` does
    for a Gmail send) and move the lead to Completed."""
    loaded = await _load(session, item_id)
    if loaded is None:
        return None
    item, lead, business = loaded
    _require_pending(item)
    now = datetime.now(UTC)
    item.sent_at, item.sent_by = now, by
    item.status, item.done_at, item.done_by = ManualOutreachStatus.DONE, now, by
    route = item.post_link if item.channel == FIND_CONTACT else item.channel
    lead.status, lead.status_reason = LeadStatus.SENT, f"sent by hand via {route} ({by})"
    if business is not None:
        rs = await runtime_settings.load(session)
        business.cooldown_until = now + timedelta(days=rs.cooldown_days)
    await activity.emit(session, "manual_sent", f"Message sent by hand on {item.channel} "
                        f"(marked by {by})", lead_id=lead.id, agent="outreach")  # fmt: skip
    await session.flush()
    if not include_details:
        return {"id": str(item.id), "status": str(item.status), "sent_at": now.isoformat()}
    return await _one(session, item, lead, business)
