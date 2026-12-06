"""Completed leads (what was sent, when and how), the trash (deleted leads, restorable for
15 days) and the zip of a lead's drafted files."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel, Field

from app.api.deps import AdaptersDep, SessionDep
from app.db.models import Lead
from app.services import asset_bundle, completed, trash

router = APIRouter(prefix="/api")


class TrashIn(BaseModel):
    reason: str = Field(default="deleted from the dashboard", max_length=300)
    done_by: str = Field(default="dashboard", max_length=100)


class RestoreIn(BaseModel):
    done_by: str = Field(default="dashboard", max_length=100)


async def _lead(session: SessionDep, lead_id: uuid.UUID) -> Lead:
    lead = await session.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "lead not found")
    return lead


@router.get("/completed", response_model=completed.CompletedPage)
async def completed_leads(
    session: SessionDep,
    q: Annotated[str | None, Query(max_length=200)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
) -> completed.CompletedPage:
    return await completed.list_completed(session, q=q, page=page, page_size=page_size)


@router.get("/trash")
async def trash_list(session: SessionDep) -> dict[str, Any]:
    items, total = await trash.list_trash(session)
    return {"items": items, "total": total, "days": trash.TRASH_DAYS}


@router.post("/leads/{lead_id}/trash")
async def trash_lead(lead_id: uuid.UUID, body: TrashIn, session: SessionDep) -> dict[str, Any]:
    lead = await _lead(session, lead_id)
    try:
        await trash.trash(session, lead, by=body.done_by, reason=body.reason)
    except trash.TrashError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    await session.commit()
    return {"id": str(lead.id), "status": lead.status, "trashed_at": lead.trashed_at}


@router.post("/trash/{lead_id}/restore")
async def restore_lead(lead_id: uuid.UUID, body: RestoreIn, session: SessionDep) -> dict[str, Any]:
    lead = await _lead(session, lead_id)
    try:
        await trash.restore(session, lead, by=body.done_by)
    except trash.TrashError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    await session.commit()
    return {"id": str(lead.id), "status": lead.status}


@router.delete("/trash/{lead_id}")
async def permanently_delete_trashed_lead(lead_id: uuid.UUID, session: SessionDep) -> dict[str, Any]:
    """Permanently remove one lead, but only after it has been moved to Trash."""
    lead = await _lead(session, lead_id)
    if lead.status != "trashed":
        raise HTTPException(status.HTTP_409_CONFLICT, "lead must be in the trash first")
    await session.delete(lead)
    await session.commit()
    return {"id": str(lead_id), "deleted": True}


@router.get("/leads/{lead_id}/files.zip")
async def lead_files_zip(
    lead_id: uuid.UUID, session: SessionDep, adapters: AdaptersDep
) -> Response:
    """Every file drafted for the lead in one zip, to attach to a message sent by hand."""
    made = await asset_bundle.bundle(session, adapters.storage, lead_id)
    if made is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no files drafted for this lead yet")
    name, data = made
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})  # fmt: skip
