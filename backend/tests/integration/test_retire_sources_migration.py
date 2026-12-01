"""Data migration dd5dd9cbf259: retired sources off and unschedulable, provider and Scout leads
in the social family, Scout's untouched default config covering every platform."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from app.agents.discovery.sources import SOURCES
from app.db.models import Lead, Source
from app.db.session import session_scope

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("db")]

ROOT = Path(__file__).resolve().parents[2]
RETIRED = ("social_x", "social_reddit", "freelancer", "alert_emails")


def _alembic(action: str, target: str) -> None:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "app/db/migrations"))
    getattr(command, action)(cfg, target)


def _lead(source: str, family: str) -> Lead:
    return Lead(source=source, source_family=family, source_url="https://example.com/x",
                source_item_id=uuid.uuid4().hex, trigger_type="explicit_request",
                pipeline_state={})  # fmt: skip


async def test_retired_sources_disabled_and_families_backfilled() -> None:
    old_scout = {"platforms": ["tiktok", "youtube", "instagram", "linktree", "pinterest"],
                 "queries_per_run": 1, "max_profiles": 8}  # fmt: skip
    async with session_scope() as s:
        s.add_all(Source(key=k, enabled=True, schedule_minutes=30, config={}) for k in RETIRED)
        s.add(Source(key="scout_profiles", enabled=True, schedule_minutes=360, config=old_scout))
        s.add_all([_lead("social_providers", "other"), _lead("scout_profiles", "other"),
                   _lead("search_api", "google")])  # fmt: skip
    await asyncio.to_thread(_alembic, "downgrade", "8d1c4e7a2b90")
    # Stop at this migration (a later one trims Scout's platforms again); the schema there is
    # older than the models, so read the row with plain SQL.
    await asyncio.to_thread(_alembic, "upgrade", "dd5dd9cbf259")
    async with session_scope() as s:
        scout = (
            await s.execute(text("SELECT config FROM sources WHERE key = 'scout_profiles'"))
        ).scalar_one()
    assert "twitch" in scout["platforms"] and "github" in scout["platforms"]
    assert scout["queries_per_run"] == 2 and scout["max_profiles"] == 8
    await asyncio.to_thread(_alembic, "upgrade", "head")
    async with session_scope() as s:
        for key in RETIRED:
            row = await s.get(Source, key)
            assert row is not None and not row.enabled, key
            assert key not in SOURCES  # never scheduled or listed again
        families = {
            lead.source: lead.source_family
            for lead in (await s.execute(Lead.__table__.select())).all()  # type: ignore[attr-defined]
        }
    assert families == {
        "social_providers": "social", "scout_profiles": "social", "search_api": "google"
    }  # fmt: skip


async def test_social_sources_switch_to_profiles_and_groups() -> None:
    """Data migration 4e1a7c9d2b36: Instagram reads profiles, Facebook reads public groups,
    Scout drops Pinterest/Twitch/GitHub; run state and hand-entered groups survive."""
    async with session_scope() as s:
        s.add_all([
            Source(key="social_instagram", enabled=True, schedule_minutes=1440,
                   config={"hashtags": ["needawebsite"], "max_items": 10, "_state": {"tag": 3}}),
            Source(key="social_facebook", enabled=True, schedule_minutes=1440,
                   config={"public_group_urls": ["https://www.facebook.com/groups/mine/"],
                           "max_items": 8, "_state": {"kw": 1}}),
            Source(key="scout_profiles", enabled=True, schedule_minutes=360,
                   config={"platforms": ["tiktok", "pinterest", "twitch", "github", "linktree"],
                           "skip_with_website": True, "max_profiles": 8}),
        ])  # fmt: skip
    await asyncio.to_thread(_alembic, "downgrade", "9c4e2a7b5d10")
    await asyncio.to_thread(_alembic, "upgrade", "head")
    async with session_scope() as s:
        ig = await s.get(Source, "social_instagram")
        fb = await s.get(Source, "social_facebook")
        scout = await s.get(Source, "scout_profiles")
        assert ig is not None and fb is not None and scout is not None
        assert ig.schedule_minutes == 480 and fb.schedule_minutes == 360
        assert ig.config["_state"] == {"tag": 3} and "hashtags" not in ig.config
        assert ig.config["profiles_per_run"] == 8 and ig.config["request_hashtags"] == []
        assert fb.config["public_group_urls"] == ["https://www.facebook.com/groups/mine/"]
        assert fb.config["keyword_search"] is False and fb.config["_state"] == {"kw": 1}
        assert scout.config["platforms"] == ["tiktok", "linktree"]
        assert "skip_with_website" not in scout.config and scout.config["max_profiles"] == 8
        # every key the source reads is a key the dashboard may edit
        for row in (ig, fb, scout):
            assert set(row.config) - {"_state"} <= set(SOURCES[row.key].default_config), row.key
