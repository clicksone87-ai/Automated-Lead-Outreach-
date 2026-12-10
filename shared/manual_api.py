"""Dashboard API for two people recording outreach by hand."""
from typing import Annotated, Literal
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException, Query
from sqlalchemy import select, text

from app.api import discovery_routes, lifecycle_routes, not_useful_routes, ops_routes, outreach_routes, routes
from app.api.deps import AdaptersDep, SessionDep, SettingsDep
from app.db.models import ManualOutreach, Message
from app.orchestrator import quota
from app.services import queries
from app.services import manual_outreach

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
# Some ordinary dashboard GET handlers refresh queues or contact external services.
# Only register reviewed reads. The replacements below use saved records exclusively.
reads = set("""
    health overview lead_timings lead_family_tier_counts list_leads lead_detail platform_report
    list_sources get_settings_view integrations gallery costs activity events audits audit_detail
    files monitoring reports live_report approvals inbox suppressions get_autonomy messages
    completed_leads trash_list not_useful not_useful_counts options countries cities jobs job
    sweep search lead_files_zip
""".split())
for router in (routes.public, routes.router, outreach_routes.router, ops_routes.router,
               discovery_routes.router, lifecycle_routes.router, not_useful_routes.router):
    for route in router.routes:
        if route.methods == {"GET"} and route.name in reads:
            app.router.routes.append(route)


@app.get("/api/manual-outreach")
async def existing_queue(
    session: SessionDep,
    state: Literal["pending", "done", "skipped"] = "pending",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=250),
    q: str | None = Query(default=None, max_length=120),
    channel: Literal["all", "whatsapp", "other"] = "all",
):
    return await manual_outreach.list_queue_page(
        session, state, page=page, page_size=page_size, q=q, channel=channel
    )


@app.get("/api/gmail/outbox")
async def stored_drafts(session: SessionDep, settings: SettingsDep, adapters: AdaptersDep):
    result = await outreach_routes.gmail_outbox(session, settings, adapters)
    for item in result["items"]:
        item["open_url"] = None
    return result


@app.get("/api/tunnel")
async def local_previews():
    return {"mode": "none", "base_url": None, "note": "Private team previews"}


@app.get("/api/usage")
async def recorded_usage(session: SessionDep, settings: SettingsDep, adapters: AdaptersDep):
    report = await quota.report(session, settings)
    return {"app_tier": settings.app_tier, "quotas": report,
            "routes": await queries.provider_routes(session, settings, adapters, report),
            "serper_credits_live": None, "apify_used_usd_live": None,
            "apify_limit_usd_live": None, "apify_cycle_end": None}


# Set by the local gateway after authentication. The browser cannot choose the operator.
Operator = Annotated[str, Header(alias="X-Manual-Operator", min_length=1, max_length=100)]


async def lock_record(session, model, record_id: UUID):
    # All connections default to read-only. Only this transaction may record a manual send.
    await session.execute(text("SET TRANSACTION READ WRITE"))
    existing = await session.scalar(select(model.id).where(model.id == record_id).with_for_update())
    if existing is None:
        raise HTTPException(404, "Record not found")


@app.post("/api/manual-outreach/{item_id}/mark-sent")
async def record_manual_send(item_id: UUID, operator: Operator, session: SessionDep):
    await lock_record(session, ManualOutreach, item_id)
    try:
        result = await manual_outreach.mark_sent(session, item_id, operator, include_details=False)
    except manual_outreach.ManualOutreachError as exc:
        raise HTTPException(409, str(exc)) from exc
    if result is None:
        raise HTTPException(404, "Manual outreach item not found")
    await session.commit()
    return result


@app.post("/api/messages/{message_id}/mark-sent")
async def record_email_send(message_id: UUID, operator: Operator, session: SessionDep):
    await lock_record(session, Message, message_id)
    return await outreach_routes.message_mark_sent(
        message_id, outreach_routes.MarkSentIn(by=operator), session
    )
