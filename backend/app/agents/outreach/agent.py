"""Outreach agent: sends approved proposals.

Every send passes the full policy gate first. Real sending waits for the recipient's business
hours; the Mailpit sandbox delivers immediately unless `sandbox_respect_send_window` is set.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import ClassVar

from sqlalchemy import select

from app.config import POSTAL_HOLD, SENDER_HOLD
from app.db.models import (
    ApprovalStatus,
    Business,
    DeliveryStatus,
    Lead,
    LeadStatus,
    Message,
    Proposal,
)
from app.orchestrator.agents import AgentContext, AgentOutcome, register
from app.policy.engine import PolicyEngine
from app.services import activity, runtime_settings
from app.services.email_links import LocalLinkError
from app.services.proposal_render import refresh_body
from app.services.sending import acquire_lock, deliver, next_send_time, schedule

logger = logging.getLogger(__name__)
STATUS_FOR_CHECK = {
    "suppression": LeadStatus.SUPPRESSED,
    "duplicate_cooldown": LeadStatus.COOLDOWN,
}


class OutreachAgent:
    name: ClassVar[str] = "outreach"
    expensive: ClassVar[bool] = False

    async def run(self, ctx: AgentContext, lead_id: uuid.UUID) -> AgentOutcome:
        s = ctx.session
        lead = await s.get(Lead, lead_id)
        if lead is None or lead.business_id is None:
            return AgentOutcome(False, None, "missing lead")
        proposal = (
            await s.execute(
                select(Proposal)
                .where(Proposal.lead_id == lead.id)
                .order_by(Proposal.version.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if proposal is None:
            return AgentOutcome(False, None, "no proposal to send")
        if proposal.approval_status == ApprovalStatus.PENDING:
            return AgentOutcome(False, LeadStatus.AWAITING_APPROVAL, "waiting for approval")
        if proposal.approval_status != ApprovalStatus.APPROVED:
            return AgentOutcome(
                False, LeadStatus.REJECTED_BY_HUMAN, f"proposal {proposal.approval_status}"
            )
        if not proposal.to_email:
            return AgentOutcome(
                False, LeadStatus.AWAITING_APPROVAL, "manual route: a human sends this proposal"
            )

        sandbox = bool(getattr(ctx.adapters.email, "is_sandbox", False))
        verdict = await PolicyEngine(s, settings=ctx.settings).evaluate_outreach(
            lead,
            email=proposal.to_email,
            recipient_type=lead.recipient_type or "unknown",
            sandbox=sandbox,
        )
        if not verdict.allowed:
            first = verdict.failures[0]
            status = STATUS_FOR_CHECK.get(first.check)
            if first.check == "send_limits":
                return AgentOutcome(
                    False, LeadStatus.APPROVED, f"send limit reached — will retry: {first.reason}"
                )
            if first.check == "sender_identity":
                # Held, not failed: the draft is resumed by the draft sweep once real sender
                # details are set (no Gmail draft and no send while they are placeholders).
                return AgentOutcome(False, LeadStatus.APPROVED, SENDER_HOLD)
            if first.check == "postal_address":
                # Held the same way until SENDER_POSTAL_ADDRESS is set (draft sweep resumes it).
                return AgentOutcome(False, LeadStatus.APPROVED, POSTAL_HOLD)
            return AgentOutcome(
                False, status or LeadStatus.NEEDS_REVIEW, f"policy blocked sending: {first.reason}"
            )

        if not await acquire_lock(s, lead):
            return AgentOutcome(
                False,
                LeadStatus.DUPLICATE,
                "another lead for this business holds the outreach lock",
            )

        rs = await runtime_settings.load(s)
        now = datetime.now(UTC)
        # A Gmail draft or compose link waits for a human, who chooses when to press Send.
        hands_off = bool(getattr(ctx.adapters.email, "hands_off", False))
        when = next_send_time(now, lead.timezone, lead.country, rs.sending_window)
        if when > now and not hands_off and (not sandbox or rs.sandbox_respect_send_window):
            await schedule(
                s, proposal=proposal, to=proposal.to_email, at=when, subject=proposal.subject
            )
            return AgentOutcome(
                False,
                LeadStatus.APPROVED,
                f"scheduled for {when:%Y-%m-%d %H:%M} UTC (recipient business hours)",
            )

        # The body was rendered when the proposal was written; the sender details or the preview
        # address may have changed since (e.g. an email held while they were placeholders).
        await refresh_body(s, ctx.settings, ctx.adapters, proposal, lead)
        try:
            async with s.begin_nested():  # a blocked email leaves no half-made message
                msg = await deliver(
                    s, ctx.settings, ctx.adapters, lead=lead, proposal=proposal,
                    to=proposal.to_email, subject=proposal.subject, html=proposal.body_html,
                    text=proposal.body_text, attachments=proposal.attachments,
                )  # fmt: skip
        except LocalLinkError as exc:  # retrying cannot help: the draft itself must change
            return AgentOutcome(False, LeadStatus.NEEDS_REVIEW, str(exc)[:500])
        if msg.delivery_status == DeliveryStatus.DRAFTED:
            where = "a Gmail compose link" if msg.provider_id and msg.provider_id.startswith(
                "compose:") else "Gmail Drafts"  # fmt: skip
            await activity.emit(s, "email_drafted", f"Proposal for {proposal.to_email} is ready "
                                f"in {where}: press Send, then Mark as sent", lead_id=lead.id,
                                agent=self.name)  # fmt: skip
            return AgentOutcome(True, LeadStatus.AWAITING_SEND, f"ready in {where} for "
                                f"{proposal.to_email}; waiting for Mark as sent",
                                {"message_id": str(msg.id)})  # fmt: skip
        business = await s.get(Business, lead.business_id)
        if business is not None:
            business.cooldown_until = now + timedelta(days=rs.cooldown_days)
        note = " (sandbox: captured by Mailpit, not really sent)" if msg.sandbox else ""
        if msg.sandbox and when > now:
            note += f"; outside business hours — would have waited until {when:%Y-%m-%d %H:%M} UTC"
        await activity.emit(
            s,
            "email_sent",
            f"Proposal sent to {proposal.to_email}{note}",
            lead_id=lead.id,
            agent=self.name,
        )
        return AgentOutcome(True, LeadStatus.SENT, f"sent to {proposal.to_email}{note}",
                            {"message_id": str(msg.id), "sandbox": msg.sandbox})  # fmt: skip

    async def can_resume(self, ctx: AgentContext, lead_id: uuid.UUID) -> str | bool:
        """Allow outreach to re-run if it was halted on SENDER_HOLD or NEEDS_REVIEW and has an approved proposal."""
        from app.config import sender_placeholders  # noqa: PLC0415

        if bool(sender_placeholders(ctx.settings)):
            return False
        latest = (
            await ctx.session.execute(
                select(Proposal)
                .where(Proposal.lead_id == lead_id)
                .order_by(Proposal.version.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if not latest or latest.approval_status != ApprovalStatus.APPROVED or not latest.to_email:
            return False
        msg = (
            await ctx.session.execute(
                select(Message)
                .where(
                    Message.proposal_id == latest.id,
                    Message.follow_up_number == 0,
                    Message.delivery_status.in_((DeliveryStatus.DRAFTED, DeliveryStatus.SENT)),
                )
            )
        ).scalar_one_or_none()
        if msg is not None:
            return False
        return "rerun"


register(OutreachAgent())
