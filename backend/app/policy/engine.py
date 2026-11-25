"""Policy and safety layer. Plain code; the LLM can never override a decision.

Every check is logged to `policy_decisions` with its reason; `evaluate_outreach()` runs the
full pre-send gate.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings, postal_address_set, sender_placeholders
from app.db.models import (
    Business,
    DeliveryStatus,
    Lead,
    LogoConcept,
    Message,
    OutreachLock,
    PolicyDecision,
    Preview,
    QAStatus,
    Suppression,
)
from app.policy.country_rules import CountryRules, get_rules
from app.policy.restricted import is_restricted
from app.services import runtime_settings
from app.services.runtime_settings import RuntimeSettings

RESERVED_DOMAINS = ("example.com", "example.org", "example.net")
RESERVED_TLDS = (".test", ".example", ".invalid", ".localhost")


@dataclass(frozen=True, slots=True)
class PolicyResult:
    check: str
    allowed: bool
    reason: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class PolicyVerdict:
    results: list[PolicyResult]

    @property
    def allowed(self) -> bool:
        return all(r.allowed for r in self.results)

    @property
    def failures(self) -> list[PolicyResult]:
        return [r for r in self.results if not r.allowed]


def email_domain(email: str) -> str:
    return email.rsplit("@", 1)[-1].strip().lower()


class PolicyEngine:
    def __init__(
        self,
        session: AsyncSession,
        rules: CountryRules | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.session = session
        self.rules = rules or get_rules()

    async def _log(
        self, result: PolicyResult, *, action: str, lead_id: uuid.UUID | None
    ) -> PolicyResult:
        self.session.add(
            PolicyDecision(
                check=result.check,
                action=action,
                lead_id=lead_id,
                allowed=result.allowed,
                reason=result.reason,
                details=result.details,
            )
        )
        await self.session.flush()
        return result

    # ── individual checks ─────────────────────────────────────────────────

    async def check_suppression(
        self,
        *,
        action: str,
        lead_id: uuid.UUID | None,
        email: str | None = None,
        business_id: uuid.UUID | None = None,
    ) -> PolicyResult:
        conds = []
        if email:
            conds.append(func.lower(Suppression.email) == email.lower())
            conds.append((Suppression.domain == email_domain(email)) & Suppression.email.is_(None))
        if business_id:
            conds.append(Suppression.business_id == business_id)
        hit = None
        if conds:
            hit = (
                await self.session.execute(select(Suppression).where(or_(*conds)).limit(1))
            ).scalar_one_or_none()
        result = (
            PolicyResult(
                "suppression",
                False,
                f"on suppression list ({hit.reason})",
                {"suppression_id": str(hit.id)},
            )
            if hit
            else PolicyResult("suppression", True, "not suppressed")
        )
        return await self._log(result, action=action, lead_id=lead_id)

    async def check_country(
        self,
        *,
        action: str,
        lead: Lead,
        purpose: str,
        recipient_type: str = "unknown",
        sandbox: bool = False,
    ) -> PolicyResult:
        """`sandbox` (Mailpit: captured locally, never delivered) skips ONLY the sending switch;
        excluded markets, consent and recipient-type rules always apply."""
        rule = self.rules.get(lead.country)
        if self.rules.is_excluded(lead.country):
            result = PolicyResult("country", False, f"{lead.country} is an excluded market")
        elif rule is None:
            result = PolicyResult("country", False, f"no rules loaded for country {lead.country!r}")
        elif purpose == "draft":
            result = PolicyResult(
                "country",
                rule.can_draft,
                "country enabled for drafting" if rule.can_draft else "country disabled",
            )
        elif not rule.enabled:
            result = PolicyResult("country", False, "country disabled")
        elif not rule.sending_enabled and not sandbox:
            result = PolicyResult("country", False, "sending is switched off for this country")
        elif rule.requires_prior_consent:
            result = PolicyResult("country", False, "country requires prior consent")
        elif recipient_type not in rule.allowed_recipient_types:
            result = PolicyResult(
                "country",
                False,
                f"recipient type {recipient_type!r} not allowed in {lead.country}",
                {"allowed": list(rule.allowed_recipient_types)},
            )
        elif not rule.sending_enabled:
            result = PolicyResult(
                "country",
                True,
                "sandbox delivery (Mailpit) — nothing is really sent; real sending is switched "
                "off for this country",
            )
        else:
            result = PolicyResult("country", True, f"{lead.country} rules allow sending")
        return await self._log(result, action=action, lead_id=lead.id)

    async def check_language(
        self, *, action: str, lead: Lead, purpose: str, rs: RuntimeSettings
    ) -> PolicyResult:
        allowed_langs = rs.sending_languages if purpose == "send" else rs.enabled_languages
        ok = bool(lead.language) and lead.language in allowed_langs
        result = PolicyResult(
            "language",
            ok,
            f"language {lead.language!r} {'enabled' if ok else 'not enabled'} for {purpose}",
            {"enabled": allowed_langs},
        )
        return await self._log(result, action=action, lead_id=lead.id)

    async def check_cooldown_and_lock(
        self, *, action: str, lead: Lead, now: datetime | None = None
    ) -> PolicyResult:
        now = now or datetime.now(UTC)
        if lead.business_id is None:
            result = PolicyResult("duplicate_cooldown", False, "lead has no business record")
            return await self._log(result, action=action, lead_id=lead.id)
        business = await self.session.get(Business, lead.business_id)
        lock = await self.session.get(OutreachLock, lead.business_id)
        if business and business.cooldown_until and business.cooldown_until > now:
            result = PolicyResult(
                "duplicate_cooldown",
                False,
                f"business in cooldown until {business.cooldown_until.isoformat()}",
            )
        elif lock and lock.lead_id != lead.id:
            result = PolicyResult(
                "duplicate_cooldown",
                False,
                "business already has an active outreach",
                {"active_lead_id": str(lock.lead_id)},
            )
        else:
            result = PolicyResult("duplicate_cooldown", True, "no cooldown or competing outreach")
        return await self._log(result, action=action, lead_id=lead.id)

    async def check_send_limits(
        self,
        *,
        action: str,
        lead_id: uuid.UUID | None,
        rs: RuntimeSettings,
        now: datetime | None = None,
    ) -> PolicyResult:
        now = now or datetime.now(UTC)
        sent_states = [
            DeliveryStatus.SENT,
            DeliveryStatus.DELIVERED,
            DeliveryStatus.BOUNCED,
            DeliveryStatus.COMPLAINED,
        ]

        async def count_since(since: datetime) -> int:
            return int(
                (
                    await self.session.execute(
                        select(func.count())
                        .select_from(Message)
                        .where(Message.sent_at >= since, Message.delivery_status.in_(sent_states))
                    )
                ).scalar_one()
            )

        first_sent = (await self.session.execute(select(func.min(Message.sent_at)))).scalar_one()
        week = 0 if first_sent is None else max(0, (now - first_sent).days // 7)
        warmup_cap = (
            rs.warmup_schedule[min(week, len(rs.warmup_schedule) - 1)]
            if rs.warmup_schedule
            else rs.daily_send_limit
        )
        daily_cap = min(rs.daily_send_limit, warmup_cap)
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        sent_today = await count_since(today)
        sent_hour = await count_since(now - timedelta(hours=1))
        details = {
            "sent_today": sent_today,
            "daily_cap": daily_cap,
            "sent_last_hour": sent_hour,
            "hourly_cap": rs.hourly_send_limit,
            "warmup_week": week,
        }
        if sent_today >= daily_cap:
            result = PolicyResult("send_limits", False, "daily send limit reached", details)
        elif sent_hour >= rs.hourly_send_limit:
            result = PolicyResult("send_limits", False, "hourly send limit reached", details)
        else:
            result = PolicyResult("send_limits", True, "within send limits", details)
        return await self._log(result, action=action, lead_id=lead_id)

    async def check_qa_gate(self, *, action: str, lead: Lead) -> PolicyResult:
        """Drafts that leave the building must have passed QA: at least one passed logo concept
        (only passed concepts are ever attached) and a passed website preview, when made."""
        logos = (
            (
                await self.session.execute(
                    select(LogoConcept.qa_status).where(LogoConcept.lead_id == lead.id)
                )
            )
            .scalars()
            .all()
        )
        preview = (
            await self.session.execute(select(Preview).where(Preview.lead_id == lead.id))
        ).scalar_one_or_none()
        problems = []
        if logos and QAStatus.PASSED not in logos:
            problems.append("no logo concept has passed the quality check")
        if preview is not None and preview.qa_status != QAStatus.PASSED:
            problems.append("website preview not QA-passed")
        result = PolicyResult(
            "qa_gate", not problems, "; ".join(problems) or "all drafts passed quality check"
        )
        return await self._log(result, action=action, lead_id=lead.id)

    async def check_recipient(
        self, *, action: str, lead: Lead, email: str, demo_mode: bool
    ) -> PolicyResult:
        domain = email_domain(email)
        reserved = domain.endswith(RESERVED_DOMAINS) or domain.endswith(RESERVED_TLDS)
        mock_used = bool(lead.pipeline_state.get("mock_adapters_used")) or lead.source.startswith(
            "mock"
        )
        if mock_used and not demo_mode:
            result = PolicyResult("demo_data", False, "lead was produced with mock adapters")
        elif mock_used and not reserved:
            result = PolicyResult(
                "demo_data", False, "mock-produced content may only go to reserved test domains"
            )
        elif reserved and not demo_mode:
            result = PolicyResult("demo_data", False, "reserved test domain outside demo mode")
        else:
            result = PolicyResult("demo_data", True, "recipient and content are real/consistent")
        return await self._log(result, action=action, lead_id=lead.id)

    async def check_sender_identity(self, *, action: str, lead_id: uuid.UUID) -> PolicyResult:
        missing = sender_placeholders(self.settings)
        result = PolicyResult(
            "sender_identity",
            not missing,
            "sender identity configured"
            if not missing
            else f"sender identity missing: {', '.join(missing)} still empty or a placeholder",
        )
        return await self._log(result, action=action, lead_id=lead_id)

    async def check_postal_address(self, *, action: str, lead: Lead) -> PolicyResult:
        """The postal address is optional, except for countries whose rules require one in
        every email (requires_postal_address)."""
        rule = self.rules.get(lead.country)
        needed = rule is not None and rule.requires_postal_address
        if not needed:
            result = PolicyResult("postal_address", True, "no postal address required")
        elif postal_address_set(self.settings):
            result = PolicyResult("postal_address", True, "postal address configured")
        else:
            result = PolicyResult(
                "postal_address",
                False,
                f"{lead.country} rules require a postal address in every email; "
                "SENDER_POSTAL_ADDRESS is not set",
            )
        return await self._log(result, action=action, lead_id=lead.id)

    async def check_restricted(self, *, action: str, lead_id: uuid.UUID | None) -> PolicyResult:
        restricted = is_restricted(action)
        result = PolicyResult(
            "restricted_action",
            not restricted,
            "restricted action — manual only" if restricted else "action not restricted",
        )
        return await self._log(result, action=action, lead_id=lead_id)

    # ── composite gates ───────────────────────────────────────────────────

    async def evaluate_drafting(self, lead: Lead) -> PolicyVerdict:
        """Before spending money on drafts (audit/branding/builder/proposal)."""
        rs = await runtime_settings.load(self.session)
        action = "draft"
        results = [
            await self.check_country(action=action, lead=lead, purpose="draft"),
            await self.check_language(action=action, lead=lead, purpose="process", rs=rs),
            await self.check_suppression(
                action=action, lead_id=lead.id, business_id=lead.business_id
            ),
            await self.check_cooldown_and_lock(action=action, lead=lead),
        ]
        return PolicyVerdict(results)

    async def evaluate_outreach(
        self, lead: Lead, *, email: str, recipient_type: str, sandbox: bool = False
    ) -> PolicyVerdict:
        """The full pre-send gate: all checks run and are logged, and any failure blocks.

        With `sandbox` (Mailpit) only a country whose sending is switched off is downgraded to
        allowed, so the flow can be tested end to end.
        """
        rs = await runtime_settings.load(self.session)
        demo_mode = self.settings.mocks_allowed
        action = "send_email"
        country = await self.check_country(
            action=action, lead=lead, purpose="send", recipient_type=recipient_type, sandbox=sandbox
        )
        results = [
            await self.check_restricted(action=action, lead_id=lead.id),
            await self.check_suppression(
                action=action, lead_id=lead.id, email=email, business_id=lead.business_id
            ),
            country,
            await self.check_language(action=action, lead=lead, purpose="send", rs=rs),
            await self.check_cooldown_and_lock(action=action, lead=lead),
            await self.check_send_limits(action=action, lead_id=lead.id, rs=rs),
            await self.check_qa_gate(action=action, lead=lead),
            await self.check_recipient(action=action, lead=lead, email=email, demo_mode=demo_mode),
            await self.check_sender_identity(action=action, lead_id=lead.id),
            await self.check_postal_address(action=action, lead=lead),
        ]
        return PolicyVerdict(results)
