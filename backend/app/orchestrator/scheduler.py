"""Scheduler: periodic jobs on their own Arq queue; heavy work is enqueued onto the worker queue."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any, ClassVar

from arq import cron
from sqlalchemy import select

from app.adapters.base import AdapterUnavailableError
from app.adapters.registry import get_adapters
from app.agents.discovery.runner import ensure_source_rows, is_due
from app.agents.discovery.sources import SOURCES
from app.config import get_settings, sender_placeholders
from app.db.models import Source
from app.db.session import session_scope
from app.learning.report import run_weekly
from app.logging_setup import configure_logging
from app.orchestrator import lanes
from app.orchestrator.queue import (
    SCHEDULER_QUEUE,
    enqueue_geonames_refresh,
    enqueue_osm_sweep,
    enqueue_source,
    redis_settings,
)
from app.services import (
    auto_draft,
    backup,
    cache,
    manual_outreach,
    outreach_jobs,
    runtime_settings,
    sending,
)
from app.services.reddit_retention import expire_reddit_text

logger = logging.getLogger(__name__)


async def tick_sources(ctx: dict[str, Any]) -> int:
    """Enqueue every enabled source whose per-source schedule is due."""
    now = datetime.now(UTC)
    queued = 0
    async with session_scope() as session:
        await ensure_source_rows(session, get_settings())
        rows = (
            await session.execute(
                # Rows of retired sources stay for their history but are never scheduled.
                select(Source).where(Source.enabled.is_(True), Source.key.in_(list(SOURCES)))
            )
        ).scalars()
        for row in rows:
            if not is_due(row, now):
                continue
            # The slot names the run that is owed, not the current minute: while that run is
            # still waiting in a slow queue, later ticks add no copy of it.
            slot = row.last_run_at.strftime("%Y%m%d%H%M%S") if row.last_run_at else "first"
            if await enqueue_source(row.key, slot):
                queued += 1
    return queued


async def osm_sweep_tick(ctx: dict[str, Any]) -> bool:
    """Queue an OpenStreetMap sweep run (a run that is still busy makes the new one exit)."""
    if not get_settings().osm_sweep_enabled:
        return False
    return await enqueue_osm_sweep(datetime.now(UTC).strftime("%Y%m%d%H%M"))


async def geonames_refresh(ctx: dict[str, Any]) -> bool:
    """Daily check; the job re-downloads the city list once it is GEONAMES_REFRESH_DAYS old."""
    if not get_settings().osm_sweep_enabled:
        return False
    return await enqueue_geonames_refresh(datetime.now(UTC).strftime("%Y%m%d"))


async def fast_sweep(ctx: dict[str, Any]) -> int:
    """Queue leads the fast lane has not finished: never queued, stuck, deferred or paused."""
    async with session_scope() as session:
        due = await lanes.due_for_fast_lane(session)
    queued = await lanes.enqueue_fast(due)
    resume = await lanes.resume_asset_backlog()
    return queued + await lanes.enqueue_drafts(resume)


async def draft_sweep(ctx: dict[str, Any]) -> int:
    """Resume reachable leads with a known need that stopped before their draft, approved
    emails that never reached Gmail (a dropped connection, a send limit, or a sender identity
    that was still a placeholder), and emails still waiting for approval that now go straight
    to Gmail Drafts. Compose links made before the App Password was set become real Gmail
    drafts with their files."""
    adapters = get_adapters()
    async with session_scope() as session:
        await sending.upgrade_compose_links(session, get_settings(), adapters)
    async with session_scope() as session:
        due = await lanes.due_for_drafts(session)
        rs = await runtime_settings.load(session)
        due += [lid for lid in await auto_draft.approve_pending(session, rs, adapters.email)
                if lid not in due]  # fmt: skip
        due += [lid for lid in await lanes.approved_without_draft(session) if lid not in due]
        if not sender_placeholders(get_settings()):
            due += [lid for lid in await lanes.held_for_sender(session) if lid not in due]
    return await lanes.enqueue_drafts(due)


async def sent_from_gmail(ctx: dict[str, Any]) -> int:
    """Record drafts a person already sent from Gmail (found in Sent Mail) as sent."""
    async with session_scope() as session:
        counts = await sending.sync_sent_drafts(session, get_adapters())
    if counts["sent"]:
        logger.info("drafts found sent in Gmail: %s", counts)
    return counts["sent"]


async def asset_backfill(ctx: dict[str, Any]) -> int:
    """Logos and website previews for leads a person reaches by hand, a few at a time."""
    if not get_settings().asset_generation_enabled:
        return 0
    from app.orchestrator import quota  # noqa: PLC0415

    async with session_scope() as session:
        rs = await runtime_settings.load(session)
        report = {r["scope"]: r for r in await quota.report(session)}
        groq_left = report.get("groq", {}).get("remaining")
        picked = await manual_outreach.backfill_assets(
            session,
            daily_limit=rs.asset_backfill_daily_limit,
            llm_left=float("inf") if groq_left is None else float(str(groq_left)),
        )
    return await lanes.send_to_heavy(picked, requested_by=lanes.ASSET_BACKFILL)


async def heavy_picker(ctx: dict[str, Any]) -> int:
    """Send today's best fast-lane leads to the heavy lane, within the daily limit and the
    Gemini quota left."""
    if not get_settings().asset_generation_enabled:
        return 0
    from app.orchestrator import quota  # noqa: PLC0415

    async with session_scope() as session:
        picked = await lanes.pick_for_heavy(session)
        if not picked:
            return 0
        report = {r["scope"]: r for r in await quota.report(session)}
    left = min(float(str(report[s]["remaining"])) for s in ("gemini", "gemini:heavy"))
    affordable = int(left // lanes.GEMINI_PER_HEAVY_LEAD)
    return await lanes.send_to_heavy(picked[:affordable], requested_by="daily_pick")


async def reddit_deletion_sync(ctx: dict[str, Any]) -> int:
    """Remove Reddit post text 30 days after discovery (no credits spent)."""
    async with session_scope() as session:
        return await expire_reddit_text(session, get_adapters().storage)


async def _outreach(job: str) -> int:
    settings, adapters = get_settings(), get_adapters()
    async with session_scope() as session:
        try:
            if job == "send_due":
                return await outreach_jobs.send_due(session, settings, adapters)
            if job == "poll_delivery":
                return await outreach_jobs.poll_delivery(session, adapters)
            if job == "ingest_replies":
                return await outreach_jobs.ingest_replies(session, settings, adapters)
            if job == "follow_ups":
                return await outreach_jobs.follow_ups(session, settings, adapters)
        except AdapterUnavailableError as exc:
            logger.info("outreach job %s skipped: %s", job, exc)
    return 0


async def send_due(ctx: dict[str, Any]) -> int:
    return await _outreach("send_due")


async def poll_delivery(ctx: dict[str, Any]) -> int:
    return await _outreach("poll_delivery")


async def ingest_replies(ctx: dict[str, Any]) -> int:
    return await _outreach("ingest_replies")


async def follow_ups(ctx: dict[str, Any]) -> int:
    return await _outreach("follow_ups")


async def purge_trash(ctx: dict[str, Any]) -> int:
    """Delete leads that have been in the trash for more than 15 days."""
    from app.services import trash  # noqa: PLC0415

    async with session_scope() as session:
        return await trash.purge(session)


async def daily_backup(ctx: dict[str, Any]) -> str:
    return str(await backup.run_backup())


async def weekly_report(ctx: dict[str, Any]) -> str:
    async with session_scope() as session:
        report = await run_weekly(session)
        await cache.purge_expired(session)
        return str(report.id)


async def refresh_balances(ctx: dict[str, Any]) -> int:
    """Read every provider's own remaining balance (free endpoints) so caps stay real."""
    from app.services import account_status  # noqa: PLC0415

    rows = await account_status.check_all(get_settings(), free_only=True)
    return sum(r.result == "ok" for r in rows)


async def heartbeat(ctx: dict[str, Any]) -> None:
    """Monitoring: proves the scheduler is alive (read by /api/monitoring)."""
    from datetime import UTC, datetime  # noqa: PLC0415

    redis = ctx.get("redis")
    if redis is not None:
        await redis.set("heartbeat:scheduler", datetime.now(UTC).isoformat(), ex=600)


async def startup(ctx: dict[str, Any]) -> None:
    configure_logging()


class SchedulerSettings:
    functions: ClassVar[list[Any]] = []
    cron_jobs: ClassVar[list[Any]] = [
        cron(tick_sources, minute=set(range(60)), run_at_startup=True),
        cron(fast_sweep, minute=set(range(1, 60, 5))),
        cron(heavy_picker, minute={4, 19, 34, 49}),
        cron(draft_sweep, minute=set(range(4, 60, 5)), run_at_startup=True),
        cron(sent_from_gmail, minute={13, 43}),
        cron(reddit_deletion_sync, hour={4}, minute={7}),
        cron(daily_backup, hour={3}, minute={15}),
        cron(purge_trash, hour={3}, minute={45}),
        cron(send_due, minute=set(range(0, 60, 5))),
        cron(ingest_replies, minute=set(range(2, 60, 5))),
        cron(poll_delivery, minute={11, 26, 41, 56}),
        cron(follow_ups, minute={33}),
        cron(weekly_report, weekday={0}, hour={6}, minute={30}),
        cron(osm_sweep_tick, minute={7, 22, 37, 52}),
        # The day's search starts on the dot: 07:00 Pakistan time is 02:00 UTC.
        cron(osm_sweep_tick, name="osm_sweep_daily_start", hour={2}, minute={0}),
        cron(asset_backfill, minute=set(range(1, 60, 3))),
        cron(geonames_refresh, hour={2}, minute={41}),
        cron(heartbeat, minute=set(range(60))),
        cron(refresh_balances, hour=set(range(0, 24, 2)), minute={17}),
    ]
    on_startup = startup
    redis_settings = redis_settings()
    queue_name = SCHEDULER_QUEUE
    max_jobs = 2
