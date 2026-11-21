"""Owner decision: Reddit post text is deleted 30 days after discovery (no credits spent)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from app.adapters.storage import LocalStorage
from app.db.models import Evidence, Lead
from app.db.session import session_scope
from app.services.reddit_retention import REMOVED_TITLE, expire_reddit_text

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("db")]
NOW = datetime(2026, 12, 30, tzinfo=UTC)


def _files(root: Path) -> int:
    return len(list(root.rglob("*.txt")))


async def _lead(
    storage: LocalStorage, *, source: str, item: str, url: str, age_days: int
) -> uuid.UUID:
    async with session_scope() as s:
        lead = Lead(
            source=source, source_url=url, source_item_id=item, trigger_type="explicit_request",
            title="Need a website for my cafe", raw_text="Budget $500, Leeds", country="GB",
            language="en", pipeline_state={}, created_at=NOW - timedelta(days=age_days),
        )  # fmt: skip
        s.add(lead)
        await s.flush()
        rel = storage.save_bytes(f"evidence/{lead.id}/post/{uuid.uuid4().hex}.txt", b"post text")
        s.add(Evidence(lead_id=lead.id, kind="post", url=url, file_path=rel,
                       content_hash="x" * 64, excerpt="Need a website"))  # fmt: skip
        return lead.id


async def test_reddit_text_and_files_go_after_30_days_others_stay(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    old = await _lead(storage, source="social_providers", item="reddit:1abc",
                      url="https://www.reddit.com/r/smallbusiness/comments/1abc/x/", age_days=31)  # fmt: skip
    young = await _lead(storage, source="social_reddit", item="t3_young",
                        url="https://www.reddit.com/r/leeds/comments/young/x/", age_days=10)  # fmt: skip
    tiktok = await _lead(storage, source="social_providers", item="tiktok:9",
                         url="https://www.tiktok.com/@baker/video/9", age_days=45)  # fmt: skip
    files_before = _files(tmp_path)

    async with session_scope() as s:
        assert await expire_reddit_text(s, storage, now=NOW) == 1
    async with session_scope() as s:
        assert await expire_reddit_text(s, storage, now=NOW) == 0  # idempotent

    async with session_scope() as s:
        gone = await s.get(Lead, old)
        assert gone is not None and gone.raw_text is None and gone.title == REMOVED_TITLE
        assert (await s.execute(select(Evidence).where(Evidence.lead_id == old))).first() is None
        for keep in (young, tiktok):
            lead = await s.get(Lead, keep)
            assert lead is not None and lead.raw_text == "Budget $500, Leeds"
            assert (await s.execute(select(Evidence).where(Evidence.lead_id == keep))).first()
    assert _files(tmp_path) == files_before - 1
