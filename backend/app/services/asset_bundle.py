"""One zip with every file drafted for a lead (logos, website preview screenshots, audit
report), for messages a person sends by hand: social posts, DMs, contact forms and Gmail
compose links, none of which can carry attachments on their own."""

from __future__ import annotations

import asyncio
import io
import re
import uuid
import zipfile
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ApprovalStatus, Business, Lead, Proposal


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.")[:80] or "file"


async def latest_attachments(session: AsyncSession, lead_id: uuid.UUID) -> list[dict[str, Any]]:
    """The files of the lead's current draft (superseded drafts are ignored)."""
    proposal = (
        await session.execute(
            select(Proposal)
            .where(
                Proposal.lead_id == lead_id, Proposal.approval_status != ApprovalStatus.SUPERSEDED
            )
            .order_by(Proposal.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    files = proposal.attachments if proposal else []
    return [a for a in files or [] if isinstance(a, dict) and a.get("path")]


def _zip(files: list[tuple[str, Path]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        used: set[str] = set()
        for name, path in files:
            arc, n = name, 1
            while arc in used:  # two files may share a name (e.g. logo.png per concept)
                stem, dot, ext = name.rpartition(".")
                arc = f"{stem or name}-{n}{dot}{ext}" if dot else f"{name}-{n}"
                n += 1
            used.add(arc)
            zf.write(path, arc)
    return buf.getvalue()


async def bundle(
    session: AsyncSession, storage: Any, lead_id: uuid.UUID
) -> tuple[str, bytes] | None:
    """(zip file name, zip bytes), or None when the lead has no files yet."""
    lead = await session.get(Lead, lead_id)
    if lead is None:
        return None
    files: list[tuple[str, Path]] = []
    for a in await latest_attachments(session, lead_id):
        try:
            path = storage.absolute(str(a["path"]))  # stays inside the data directory
        except ValueError:
            continue
        if path.is_file():
            files.append((_safe(str(a.get("filename") or path.name)), path))
    if not files:
        return None
    business = await session.get(Business, lead.business_id) if lead.business_id else None
    name = _safe(f"{business.name if business else 'lead'}-clicksone-drafts") + ".zip"
    return name, await asyncio.to_thread(_zip, files)
