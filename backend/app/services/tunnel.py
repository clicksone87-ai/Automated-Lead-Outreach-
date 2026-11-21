"""Which public address preview links use: a named Cloudflare Tunnel, a quick one, or none.

Order: PUBLIC_PREVIEW_BASE_URL (a named tunnel's stable hostname, or any deployment) wins; with
no token and no base URL, the quick tunnel's random https://*.trycloudflare.com address is read
from cloudflared's metrics endpoint inside the compose network; otherwise there is no link and
emails carry only the attached screenshots. A local address is never used.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

import httpx
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import SettingRow
from app.services.email_links import public_base

logger = logging.getLogger(__name__)

Mode = Literal["named", "quick", "none"]
QUICK_SUFFIX = ".trycloudflare.com"
SETTING_KEY = "preview_tunnel"
TIMEOUT_S = 2.0
QUICK_NOTE = (
    "Quick tunnel: this address changes when the tunnel restarts; links in older emails stop "
    "working (the screenshots stay attached)."
)


@dataclass(frozen=True, slots=True)
class TunnelStatus:
    mode: Mode
    base_url: str | None
    note: str


def _secret(v: Any) -> str:
    return v.get_secret_value() if v is not None else ""


def quick_url_from_metrics(body: Any) -> str | None:
    """`{"hostname": "x.trycloudflare.com"}` from cloudflared's /quicktunnel, as an https URL."""
    host = str((body or {}).get("hostname") or "").strip().lower() if isinstance(body, dict) else ""
    if not host or not host.endswith(QUICK_SUFFIX):
        return None
    return public_base(f"https://{host}")


async def read_quick_url(metrics_url: str, client: httpx.AsyncClient | None = None) -> str | None:
    """The running quick tunnel's address, or None when cloudflared is down or not a quick one."""
    if not metrics_url.strip():
        return None
    url = f"{metrics_url.rstrip('/')}/quicktunnel"
    try:
        if client is not None:
            resp = await client.get(url, timeout=TIMEOUT_S)
        else:
            async with httpx.AsyncClient(timeout=TIMEOUT_S) as c:
                resp = await c.get(url)
        if resp.status_code != 200:
            return None
        return quick_url_from_metrics(resp.json())
    except (httpx.HTTPError, ValueError) as exc:
        logger.info("quick tunnel address not available: %s", exc)
        return None


async def preview_base(
    settings: Settings,
    session: AsyncSession | None = None,
    *,
    client: httpx.AsyncClient | None = None,
) -> TunnelStatus:
    """The base for new preview links (named > quick > none). The quick address is read live,
    so a restarted tunnel is never linked under its old name; the last one seen is stored for
    the Settings page."""
    named = public_base(settings.public_preview_base_url)
    if named:
        return TunnelStatus("named", named, "Stable address: links in sent emails keep working.")
    if _secret(settings.cloudflare_tunnel_token):
        return TunnelStatus(
            "none",
            None,
            "Named tunnel token set, but PUBLIC_PREVIEW_BASE_URL is empty: add the tunnel's "
            "public hostname there.",
        )
    quick = await read_quick_url(settings.tunnel_metrics_url, client)
    if quick:
        if session is not None:
            await _remember(session, quick)
        return TunnelStatus("quick", quick, QUICK_NOTE)
    return TunnelStatus(
        "none", None, "No tunnel running: emails carry the preview screenshots only."
    )


async def _remember(session: AsyncSession, url: str) -> None:
    value = {"url": url, "seen_at": datetime.now(UTC).isoformat()}
    await session.execute(
        insert(SettingRow)
        .values(key=SETTING_KEY, value=value)
        .on_conflict_do_update(index_elements=[SettingRow.key], set_={"value": value})
    )
