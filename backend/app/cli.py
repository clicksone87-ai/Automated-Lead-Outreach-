"""Command line: python -m app.cli {seed|run-cycle|run-source KEY|run-lead ID|backup|check-providers|account-status|purge-demo|clean-leads [--dry-run]|map-not-useful|reopen-markets [--dry-run]|reopen-no-contact [--dry-run]|refresh-emails [--dry-run]|build-design-library|sync-sent|redesign-lead ID|geonames-refresh|osm-sweep [N]}."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any

from sqlalchemy import select

from app.adapters.registry import get_adapters
from app.agents.discovery.runner import run_source
from app.config import get_settings, log_missing_integrations
from app.db.models import Lead, LeadStatus, Source
from app.db.session import session_scope
from app.logging_setup import configure_logging
from app.orchestrator import pipeline
from app.services import backup, lead_cleanup, not_useful_leads, provider_check, seed


async def _seed() -> dict[str, object]:
    async with session_scope() as session:
        return dict(await seed.seed(session, get_settings()))


IN_PROGRESS = (
    LeadStatus.DISCOVERED,
    LeadStatus.QUALIFIED,
    LeadStatus.CONTACT_FOUND,
    LeadStatus.AUDITED,
    LeadStatus.BRANDED,
    LeadStatus.BUILT,
    LeadStatus.QA_PASSED,
)


async def _run_pending() -> dict[str, object]:
    """Run/resume the pipeline for every lead that is mid-pipeline (no discovery)."""
    adapters = get_adapters()
    async with session_scope() as session:
        waiting = (
            (
                await session.execute(
                    select(Lead.id)
                    .where(Lead.status.in_([str(s) for s in IN_PROGRESS]))
                    .order_by(Lead.created_at)
                )
            )
            .scalars()
            .all()
        )
    out = []
    for lead_id in waiting:
        out.append(await _safe_run_lead(lead_id, adapters))
    await adapters.fetcher.aclose()
    return {"pipelines": out}


async def _safe_run_lead(lead_id: Any, adapters: Any) -> dict[str, object]:
    """One lead's pipeline; a failure is recorded (agent_runs) and the batch continues."""
    try:
        state = await pipeline.run_lead(lead_id, adapters)
    except Exception as exc:
        return {"lead_id": str(lead_id), "error": f"{type(exc).__name__}: {exc}"[:300]}
    return {
        "lead_id": str(lead_id),
        "completed": state.get("completed"),
        "stopped_at": state.get("stopped_at"),
        "reason": state.get("reason"),
    }


async def _run_cycle() -> dict[str, object]:
    """One full cycle, synchronously: every enabled source once, then each new lead's pipeline."""
    settings, adapters = get_settings(), get_adapters()
    async with session_scope() as session:
        keys = [
            k
            for (k,) in (
                await session.execute(select(Source.key).where(Source.enabled.is_(True)))
            ).all()
        ]
    sources: dict[str, dict[str, object]] = {}
    pipelines: list[dict[str, object]] = []
    new_leads = []
    for key in keys:
        async with session_scope() as session:
            result = await run_source(session, adapters, settings, key, force=True)
        sources[key] = {
            "status": result.status,
            "items": result.items_seen,
            "leads": len(result.lead_ids or []),
        }
        new_leads.extend(result.lead_ids or [])
    # Resume every lead that is mid-pipeline (e.g. a step crashed or a key was missing);
    # completed steps are skipped by the orchestrator, so this never repeats work.
    async with session_scope() as session:
        waiting = (
            (
                await session.execute(
                    select(Lead.id)
                    .where(Lead.status.in_([str(s) for s in IN_PROGRESS]))
                    .order_by(Lead.created_at)
                )
            )
            .scalars()
            .all()
        )
    new_leads = list(dict.fromkeys([*new_leads, *waiting]))
    for lead_id in new_leads:
        pipelines.append(await _safe_run_lead(lead_id, adapters))
    await adapters.fetcher.aclose()
    return {"sources": sources, "pipelines": pipelines}


async def _backup() -> dict[str, object]:
    return {"backup": str(await backup.run_backup())}


async def _check_providers() -> dict[str, object]:
    settings, adapters = get_settings(), get_adapters()
    rows = await provider_check.check_all(settings, adapters)
    await adapters.fetcher.aclose()
    sys.stderr.write(provider_check.as_table(rows) + chr(10))
    return {"providers": provider_check.as_dicts(rows)}


async def _account_status() -> dict[str, object]:
    """One live call per provider, concurrently; what each provider says is left."""
    from app.services import account_status  # noqa: PLC0415

    rows = await account_status.check_all(get_settings())
    sys.stderr.write(account_status.render(rows) + chr(10))
    return {
        "providers": [
            r.__dict__
            if hasattr(r, "__dict__")
            else {
                "provider": r.provider,
                "key_set": r.key_set,
                "result": r.result,
                "left": r.left,
                "notes": r.notes,
            }
            for r in rows
        ]
    }


async def _run_one_source(key: str) -> dict[str, object]:
    """Run a single discovery source once (forced) and report the leads it created."""
    settings, adapters = get_settings(), get_adapters()
    async with session_scope() as session:
        result = await run_source(session, adapters, settings, key, force=True)
    await adapters.fetcher.aclose()
    return {
        "source": key,
        "status": result.status,
        "items": result.items_seen,
        "lead_ids": [str(x) for x in result.lead_ids or []],
        "error": result.error,
    }


async def _run_one_lead(lead_id: str) -> dict[str, object]:
    """Run (or resume) the per-lead pipeline for one lead."""
    import uuid  # noqa: PLC0415

    adapters = get_adapters()
    state = await pipeline.run_lead(uuid.UUID(lead_id), adapters)
    await adapters.fetcher.aclose()
    return {"lead_id": lead_id, **dict(state)}


async def _purge_demo() -> dict[str, object]:
    async with session_scope() as session:
        return dict(await seed.purge_demo_data(session))


async def _geonames_refresh() -> dict[str, object]:
    """Download and load the GeoNames city list now, whatever its age."""
    from app.services import geonames  # noqa: PLC0415

    return dict(await geonames.refresh(get_settings(), force=True))


async def _osm_sweep(max_cities: int | None) -> dict[str, object]:
    """Sweep up to `max_cities` of today's pending cities now (all due ones when omitted)."""
    from app.services import osm_sweep  # noqa: PLC0415

    adapters = get_adapters()
    try:
        return dict(await osm_sweep.run_job(get_settings(), adapters, max_cities=max_cities))
    finally:
        await adapters.fetcher.aclose()


async def _clean_leads(dry_run: bool) -> dict[str, object]:
    """Move old or undated social posts and freelance-platform leads to "Not useful"."""
    async with session_scope() as session:
        result = await lead_cleanup.clean_leads(session, get_settings(), dry_run=dry_run)
    return {"dry_run": dry_run, **result.as_dict()}


async def _fix_signatures(dry_run: bool) -> dict[str, object]:
    """Bring waiting drafts up to the current wording (sign-off, no long dashes, the offer) and
    replace their Gmail drafts."""
    from app.adapters.registry import get_adapters  # noqa: PLC0415
    from app.services.fix_signatures import fix_signatures  # noqa: PLC0415

    async with session_scope() as session:
        counts = await fix_signatures(session, get_settings(), get_adapters(), dry_run=dry_run)
    return {"dry_run": dry_run, **counts}


async def _build_design_library() -> dict[str, object]:
    """Turn the private sample folders into the design reference library."""
    from app.services import design_library  # noqa: PLC0415

    s = get_settings()
    counts = await asyncio.to_thread(
        design_library.build,
        {"brand": s.design_samples_dir, "website": s.website_samples_dir},
        s.design_library_dir,
    )
    return {"library": str(s.design_library_dir), **counts,
            "categories": design_library.summary(s.design_library_dir)}  # fmt: skip


async def _sync_sent() -> dict[str, object]:
    """Record drafts already sent from Gmail (found in Sent Mail) as sent."""
    from app.adapters.registry import get_adapters  # noqa: PLC0415
    from app.services.sending import sync_sent_drafts  # noqa: PLC0415

    async with session_scope() as session:  # every waiting draft, one Gmail login
        return dict(await sync_sent_drafts(session, get_adapters(), limit=None))


async def _redesign_lead(lead_id: str) -> dict[str, object]:
    """Make the logos, brand boards and website preview of one lead again (no email is
    written or sent)."""
    import uuid  # noqa: PLC0415

    from app.adapters.registry import get_adapters  # noqa: PLC0415
    from app.orchestrator.agents import load_agents  # noqa: PLC0415
    from app.orchestrator.pipeline import execute_step  # noqa: PLC0415

    async def always(_session: object, _lead: uuid.UUID) -> bool:
        return True

    adapters, agents = get_adapters(), load_agents()
    out: dict[str, object] = {"lead_id": lead_id}
    for name in ("branding", "website_builder", "quality_check"):
        outcome = await execute_step(agents[name], uuid.UUID(lead_id), adapters, get_settings(),
                                     force_hook=always)  # fmt: skip
        out[name] = outcome.reason
    await adapters.fetcher.aclose()
    return out


async def _reopen_markets(dry_run: bool) -> dict[str, object]:
    """Open leads parked under the old target-country rule, or for a language without
    templates (now drafted in English), and send them to the fast lane."""
    from app.orchestrator import lanes  # noqa: PLC0415
    from app.services.reopen_markets import (  # noqa: PLC0415
        reopen_parked_languages,
        reopen_parked_markets,
    )

    async with session_scope() as session:
        by_country = await reopen_parked_markets(session, get_settings(), dry_run=dry_run)
        by_language = await reopen_parked_languages(session, dry_run=dry_run)
        ids = [*by_country, *by_language]
        countries = sorted(
            {
                str(c)
                for (c,) in (
                    await session.execute(select(Lead.country).where(Lead.id.in_(ids)))
                ).all()
            }
        )
    queued = 0 if dry_run else await lanes.enqueue_fast(ids)
    return {"dry_run": dry_run, "reopened_country": len(by_country),
            "reopened_language": len(by_language), "countries": countries, "queued": queued}  # fmt: skip


async def _reopen_no_contact(dry_run: bool) -> dict[str, object]:
    """Open "no contact" leads with a known need and send them to the fast lane."""
    from app.orchestrator import lanes  # noqa: PLC0415
    from app.services.reopen_no_contact import reopen_no_contact  # noqa: PLC0415

    async with session_scope() as session:
        ids = await reopen_no_contact(session, dry_run=dry_run)
    queued = 0 if dry_run else await lanes.enqueue_fast(ids)
    return {"dry_run": dry_run, "reopened": len(ids), "queued": queued}


async def _map_not_useful() -> dict[str, object]:
    """Move leads stopped under the old never-useful statuses into "Not useful" (idempotent)."""
    async with session_scope() as session:
        moved = await not_useful_leads.map_existing(session, get_settings().excluded_country_set)
    return {"moved": moved, "total": sum(moved.values())}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli")
    parser.add_argument(
        "command",
        choices=[
            "seed",
            "run-cycle",
            "run-source",
            "run-lead",
            "run-pending",
            "backup",
            "check-providers",
            "account-status",
            "purge-demo",
            "geonames-refresh",
            "osm-sweep",
            "clean-leads",
            "map-not-useful",
            "reopen-markets",
            "reopen-no-contact",
            "fix-signatures",
            "refresh-emails",
            "build-design-library",
            "sync-sent",
            "redesign-lead",
        ],
    )
    parser.add_argument(
        "target",
        nargs="?",
        help="source key (run-source), lead id (run-lead) or number of cities (osm-sweep)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="clean-leads / reopen-markets / reopen-no-contact / refresh-emails: count, change nothing",
    )
    args = parser.parse_args(argv)
    if args.command in ("run-source", "run-lead", "redesign-lead") and not args.target:
        parser.error(f"{args.command} needs a target")
    configure_logging()
    log_missing_integrations(get_settings())
    if args.command == "run-source":
        runner: Any = lambda: _run_one_source(args.target)  # noqa: E731
    elif args.command == "run-lead":
        runner = lambda: _run_one_lead(args.target)  # noqa: E731
    elif args.command == "redesign-lead":
        runner = lambda: _redesign_lead(args.target)  # noqa: E731
    elif args.command == "osm-sweep":
        runner = lambda: _osm_sweep(int(args.target) if args.target else None)  # noqa: E731
    elif args.command == "clean-leads":
        runner = lambda: _clean_leads(args.dry_run)  # noqa: E731
    elif args.command == "reopen-markets":
        runner = lambda: _reopen_markets(args.dry_run)  # noqa: E731
    elif args.command == "reopen-no-contact":
        runner = lambda: _reopen_no_contact(args.dry_run)  # noqa: E731
    elif args.command in ("fix-signatures", "refresh-emails"):
        runner = lambda: _fix_signatures(args.dry_run)  # noqa: E731
    else:
        runner = {
            "seed": _seed,
            "run-cycle": _run_cycle,
            "run-pending": _run_pending,
            "backup": _backup,
            "check-providers": _check_providers,
            "account-status": _account_status,
            "purge-demo": _purge_demo,
            "geonames-refresh": _geonames_refresh,
            "map-not-useful": _map_not_useful,
            "build-design-library": _build_design_library,
            "sync-sent": _sync_sent,
        }[args.command]
    if sys.platform == "win32":
        # psycopg async needs the selector loop on Windows (containers are Linux); the
        # audit browser runs Playwright on its own Proactor loop in a thread when needed.
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # type: ignore[attr-defined,unused-ignore]
    result = asyncio.run(runner())
    json.dump(result, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
