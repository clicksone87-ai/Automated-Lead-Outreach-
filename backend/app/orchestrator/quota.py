"""Free-tier quotas: every free-tier provider call goes through `consume()` (or reserve/settle).

Calls are tracked against each provider's own free cap. Exceeding one raises
FreeQuotaExceededError, a BudgetExceededError, so callers pause exactly as for budget caps.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import make_transient

from app.config import Settings, get_settings
from app.db.models import Cost, PolicyDecision, ProviderBalance
from app.orchestrator.budget import BudgetExceededError

_LOCK_KEY = 0x71756F7461  # "quota"
Period = Literal["day", "month", "lifetime"]
Measure = Literal["units", "credit_usd"]

# Apify monthly free credit split per social source (fractions of APIFY_MONTHLY_CAP_USD).
# Apify serves Facebook and Instagram only; X and Reddit come from the social providers.
APIFY_SOURCE_SHARE: dict[str, float] = {
    "social_facebook": 0.5,
    "social_instagram": 0.5,
}


# Gemini's daily request cap split per lane, so heavy-lane logos can never starve scoring and
# drafting (fractions of GEMINI_DAILY_REQUEST_CAP; the provider-wide cap still applies).
GEMINI_LANE_SHARE: dict[str, float] = {
    "scoring": 0.15,
    "fast": 0.45,
    "heavy": 0.25,
    "other": 0.15,
}
# Which lane an agent's LLM calls count against when the request does not say.
AGENT_LANE: dict[str, str] = {
    "requirements": "scoring",
    "proposal": "fast",
    "audit": "heavy",
    "branding": "heavy",
    "website_builder": "heavy",
    "quality_check": "heavy",
}


def gemini_scope(agent: str, lane: str | None = None) -> str:
    return f"gemini:{lane or AGENT_LANE.get(agent, 'other')}"


class FreeQuotaExceededError(BudgetExceededError):
    pass


@dataclass(frozen=True, slots=True)
class Quota:
    provider: str
    scope: str  # provider, or provider:sub-scope (e.g. apify:social_facebook)
    period: Period
    measure: Measure
    cap: float
    unit_label: str
    # True: only usage recorded under this exact scope counts. False: all of the provider's
    # usage counts (provider totals and provider-wide daily ceilings).
    by_scope: bool = False


def quotas(s: Settings) -> dict[str, Quota]:
    q = [
        Quota(
            "gemini",
            "gemini",
            "day",
            "units",
            s.gemini_daily_request_cap * s.gemini_key_count,
            "requests/day",
        ),
        Quota("serper", "serper", "lifetime", "units", s.serper_free_credits, "credits"),
        Quota("serper", "serper:daily", "day", "units", s.serper_daily_cap, "credits/day"),
        Quota("exa", "exa", "lifetime", "credit_usd", s.exa_free_credit_usd, "USD credit"),
        Quota("apify", "apify", "month", "credit_usd", s.apify_monthly_cap_usd, "USD/month"),
        Quota("pagespeed", "pagespeed", "day", "units", s.pagespeed_daily_cap, "requests/day"),
        Quota("exa", "exa:monthly", "month", "units", s.exa_monthly_cap, "requests/month"),
        Quota("serpapi", "serpapi", "month", "units", s.serpapi_monthly_cap, "searches/month"),
        Quota(
            "scrapingdog",
            "scrapingdog",
            "month",
            "units",
            s.scrapingdog_monthly_cap,
            "requests/month",
        ),
        Quota("searlo", "searlo", "month", "units", s.searlo_monthly_cap, "searches/month"),
        Quota("tavily", "tavily", "month", "units", s.tavily_monthly_cap, "searches/month"),
        Quota("groq", "groq", "day", "units", s.groq_daily_request_cap, "requests/day"),
        Quota(
            "zerobounce", "zerobounce", "month", "units", s.zerobounce_monthly_cap, "checks/month"
        ),
        Quota("gmail", "gmail", "day", "units", s.gmail_daily_send_cap, "emails/day"),
        Quota("gmail_draft", "gmail_draft", "day", "units", s.gmail_daily_draft_cap,
              "drafts/day"),
    ]
    q += [
        Quota(p, p, "day", "units", s.social_provider_daily_cap, "credits/day")
        for p in ("ensembledata", "scrapecreators", "socialcrawl")
    ]
    q += [
        Quota(
            "apify",
            f"apify:{src}",
            "month",
            "credit_usd",
            round(s.apify_monthly_cap_usd * share, 4),
            "USD/month",
            by_scope=True,
        )
        for src, share in APIFY_SOURCE_SHARE.items()
    ]
    q += [
        Quota(
            "gemini",
            f"gemini:{lane}",
            "day",
            "units",
            max(1.0, float(int(s.gemini_daily_request_cap * s.gemini_key_count * share))),
            "requests/day",
            by_scope=True,
        )
        for lane, share in GEMINI_LANE_SHARE.items()
    ]
    return {x.scope: x for x in q}


def applicable(table: dict[str, Quota], provider: str, scope: str | None) -> list[Quota]:
    """Every cap a call to `provider` (optionally under `scope`) must fit inside."""
    keys = [provider, f"{provider}:daily", f"{provider}:monthly", scope or ""]
    seen: set[str] = set()
    out = []
    for k in keys:
        q = table.get(k)
        if q is not None and q.scope not in seen:
            seen.add(q.scope)
            out.append(q)
    return out


def _since(period: Period, now: datetime) -> datetime | None:
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "day":
        return day
    if period == "month":
        return day.replace(day=1)
    return None


async def used(session: AsyncSession, quota: Quota, now: datetime | None = None) -> float:
    now = now or datetime.now(UTC)
    col = Cost.units if quota.measure == "units" else Cost.credit_usd
    stmt = select(func.coalesce(func.sum(col), 0)).where(Cost.free_tier.is_(True))
    if quota.by_scope:
        stmt = stmt.where(Cost.quota_scope == quota.scope)
    else:
        stmt = stmt.where(Cost.provider == quota.provider)
    since = _since(quota.period, now)
    if since is not None:
        stmt = stmt.where(Cost.created_at >= since)
    return float((await session.execute(stmt)).scalar_one())


async def consume(
    session: AsyncSession,
    provider: str,
    *,
    agent: str,
    units: float = 1.0,
    credit_usd: float = 0.0,
    scope: str | None = None,
    lead_id: uuid.UUID | None = None,
    description: str | None = None,
    settings: Settings | None = None,
) -> Cost:
    """Optionally check local estimated caps, always check reported balances, then track usage.

    The check and the record are committed in their own short transaction, not the caller's:
    the cap lock is held for milliseconds instead of a whole pipeline step (which serialised
    every worker), and a call that was really made stays counted even if the step fails.
    `session` is unused and kept so call sites read the same as budget.charge().
    """
    if units < 0 or credit_usd < 0:
        raise ValueError("usage must be >= 0")
    s = settings or get_settings()
    async with _own_transaction() as own:
        await own.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _LOCK_KEY})
        if s.provider_quota_enforcement or provider == "gmail":
            for q in applicable(quotas(s), provider, scope):
                amount = units if q.measure == "units" else credit_usd
                if amount <= 0:
                    continue
                spent = await used(own, q)
                if spent + amount > q.cap + 1e-9:
                    await _insert(
                        own,
                        PolicyDecision(
                            check="free_quota",
                            action=f"{agent}:{provider}",
                            lead_id=lead_id,
                            allowed=False,
                            reason=f"{q.scope} free cap {q.cap:g} {q.unit_label} reached "
                            f"(used {spent:g})",
                            details={"scope": q.scope, "amount": amount},
                        ),
                    )
                    await own.commit()  # keep the refusal on record
                    raise FreeQuotaExceededError(q.scope, spent, q.cap, amount)
        await _check_live_balance(own, provider, units, credit_usd, agent=agent, lead_id=lead_id)
        row = Cost(
            provider=provider,
            agent=agent,
            lead_id=lead_id,
            amount_usd=0,
            free_tier=True,
            units=units,
            credit_usd=credit_usd,
            quota_scope=scope or provider,
            description=description,
        )
        await _insert(own, row)
    return row


async def refund(row: Cost) -> None:
    """The provider refused the request (rate limit or overload) and did no work: it does
    not count against the cap."""
    async with _own_transaction() as own:
        await own.execute(delete(Cost).where(Cost.id == row.id))


def _period_start(period: str, now: datetime) -> datetime | None:
    if period == "day_utc":
        return now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "day_pacific":
        pac = now.astimezone(ZoneInfo("America/Los_Angeles"))
        return pac.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
    if period == "month":
        return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return None


async def _check_live_balance(
    own: AsyncSession, provider: str, units: float, credit_usd: float, *, agent: str,
    lead_id: uuid.UUID | None,
) -> None:  # fmt: skip
    """Refuse when the provider's own reported balance, minus our usage since that check,
    cannot cover this call. A daily/monthly balance read before the last reset is ignored."""
    bal = await own.get(ProviderBalance, provider)
    if bal is None or bal.remaining is None:
        return
    now = datetime.now(UTC)
    start = _period_start(bal.period, now)
    if start is not None and bal.checked_at < start:
        return  # the provider has reset since the balance was read
    usd = bal.unit == "usd"
    col = Cost.credit_usd if usd else Cost.units
    spent = float(
        (
            await own.execute(
                select(func.coalesce(func.sum(col), 0)).where(
                    Cost.provider == provider, Cost.created_at >= bal.checked_at
                )
            )
        ).scalar_one()
    )
    per = 1.0 if usd else bal.cost_per_call
    need = (credit_usd if usd else units) * per
    if need <= 0 or spent * per + need <= bal.remaining + 1e-9:
        return
    scope = f"{provider}:live"
    await _insert(own, PolicyDecision(
        check="free_quota", action=f"{agent}:{provider}", lead_id=lead_id, allowed=False,
        reason=f"{provider} reports {bal.remaining:g} {bal.unit} left at {bal.checked_at:%Y-%m-%d %H:%M} UTC; "
               f"{spent * per:g} used since",
        details={"scope": scope, "amount": need},
    ))  # fmt: skip
    await own.commit()
    raise FreeQuotaExceededError(scope, spent * per, bal.remaining, need)


async def balance_covers_a_call(session: AsyncSession, provider: str) -> bool | None:
    """Can the provider's own reported balance (minus our usage since it was read) pay for one
    more call? None when no balance is known or it has reset since it was read."""
    bal = await session.get(ProviderBalance, provider)
    if bal is None or bal.remaining is None:
        return None
    start = _period_start(bal.period, datetime.now(UTC))
    if start is not None and bal.checked_at < start:
        return None
    usd = bal.unit == "usd"
    col = Cost.credit_usd if usd else Cost.units
    spent = float(
        (
            await session.execute(
                select(func.coalesce(func.sum(col), 0)).where(
                    Cost.provider == provider, Cost.created_at >= bal.checked_at
                )
            )
        ).scalar_one()
    )
    per = 1.0 if usd else bal.cost_per_call
    return bal.remaining - spent * per >= (0.01 if usd else per) - 1e-9


async def save_balance(
    provider: str, *, remaining: float | None, limit: float | None = None, unit: str = "units",
    period: str = "lifetime", cost_per_call: float = 1.0, note: str | None = None,
    raw: dict[str, object] | None = None,
) -> None:  # fmt: skip
    """Store what a provider reports as left (upsert)."""
    async with _own_transaction() as own:
        bal = await own.get(ProviderBalance, provider) or ProviderBalance(provider=provider)
        bal.remaining, bal.limit, bal.unit, bal.period = remaining, limit, unit, period
        bal.cost_per_call, bal.note, bal.raw = cost_per_call, note, dict(raw or {})
        bal.checked_at = datetime.now(UTC)
        own.add(bal)


async def model_exhausted(model: str) -> bool:
    """A Gemini model whose learned daily limit (from Google's own 429) is used up today."""
    async with _own_transaction() as own:
        bal = await own.get(ProviderBalance, f"gemini:{model}")
        if bal is None or bal.limit is None:
            return False
        start = _period_start("day_pacific", datetime.now(UTC))
        assert start is not None
        if bal.remaining == 0 and bal.checked_at >= start:
            return True  # Google said no today
        used = (
            await own.execute(
                select(func.count()).select_from(Cost).where(
                    Cost.provider == "gemini", Cost.created_at >= start,
                    Cost.description.like(f"{model} %"),
                )
            )
        ).scalar_one()  # fmt: skip
        return int(used) >= int(bal.limit)


async def settle(
    session: AsyncSession,
    reserved: Cost,
    *,
    units: float,
    credit_usd: float,
    description: str | None = None,
) -> None:
    """Replace a reservation's estimate with the actual usage once it is known."""
    reserved.units = max(0.0, units)
    reserved.credit_usd = max(0.0, credit_usd)
    values: dict[str, object] = {"units": reserved.units, "credit_usd": reserved.credit_usd}
    if description is not None:
        reserved.description = values["description"] = description
    async with _own_transaction() as own:
        await own.execute(update(Cost).where(Cost.id == reserved.id).values(**values))


@asynccontextmanager
async def _own_transaction() -> AsyncIterator[AsyncSession]:
    from app.db.session import session_scope  # noqa: PLC0415 - avoids an import cycle

    async with session_scope() as own:
        yield own


async def _insert(own: AsyncSession, row: Cost | PolicyDecision) -> None:
    """Insert, dropping the lead link if that lead isn't committed yet (still being created)."""
    try:
        async with own.begin_nested():
            own.add(row)
            await own.flush()
    except IntegrityError:
        if row.lead_id is None:
            raise
        if row in own:
            own.expunge(row)
        make_transient(row)
        row.lead_id = None
        own.add(row)
        await own.flush()


async def record_provider_error(provider: str, error: str) -> None:
    """Remember a provider failure (quota, auth, HTTP) for the Sources page; own transaction so
    it survives the caller rolling back."""
    async with _own_transaction() as own:
        own.add(PolicyDecision(check="provider_error", action=provider[:50], allowed=False,
                               reason=error[:500], details={}))  # fmt: skip


async def remaining(
    session: AsyncSession, scope: str, settings: Settings | None = None
) -> float | None:
    """What is left of one quota today (None for an unknown scope)."""
    q = quotas(settings or get_settings()).get(scope)
    if q is None:
        return None
    return max(0.0, q.cap - await used(session, q))


async def free_design_room(session: AsyncSession, settings: Settings | None = None) -> bool:
    """May the free asset backfill use the design model? Only while more than
    FREE_DESIGN_RESERVE of today's heavy-lane Gemini requests are left for real leads."""
    s = settings or get_settings()
    left = await remaining(session, gemini_scope("branding"), s)
    return left is None or left > s.free_design_reserve


async def report(
    session: AsyncSession, settings: Settings | None = None
) -> list[dict[str, object]]:
    """Usage vs cap for every quota (Sources page / overview)."""
    s = settings or get_settings()
    out: list[dict[str, object]] = []
    for q in quotas(s).values():
        u = await used(session, q)
        out.append(
            {
                "scope": q.scope,
                "provider": q.provider,
                "period": q.period,
                "unit": q.unit_label,
                "cap": q.cap,
                "used": round(u, 5),
                "remaining": round(max(0.0, q.cap - u), 5),
                "enforced": s.provider_quota_enforcement or q.provider == "gmail",
            }
        )
    return out
