"""Which address preview links use: named tunnel > quick tunnel > none, and never a local one."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from app.config import Settings
from app.services.email_links import preview_public_url
from app.services.tunnel import preview_base, quick_url_from_metrics

METRICS = "http://tunnel:2000"
QUICK = {"hostname": "bright-owl-tango.trycloudflare.com"}
ROOT = Path(__file__).resolve().parents[3]


def _settings(**kw: Any) -> Settings:
    return Settings(_env_file=None, tunnel_metrics_url=METRICS, **kw)  # type: ignore[call-arg]


def test_quick_address_comes_only_from_a_trycloudflare_hostname() -> None:
    assert quick_url_from_metrics(QUICK) == "https://bright-owl-tango.trycloudflare.com"
    assert quick_url_from_metrics({"hostname": "localhost"}) is None
    assert quick_url_from_metrics({"hostname": "evil.example.com"}) is None
    assert quick_url_from_metrics({}) is None
    assert quick_url_from_metrics(None) is None


@respx.mock
async def test_named_tunnel_wins_over_a_running_quick_tunnel() -> None:
    respx.get(f"{METRICS}/quicktunnel").mock(return_value=httpx.Response(200, json=QUICK))
    s = _settings(
        public_preview_base_url="https://preview.example.com/", cloudflare_tunnel_token="t"
    )
    status = await preview_base(s)
    assert (status.mode, status.base_url) == ("named", "https://preview.example.com")


@respx.mock
async def test_quick_tunnel_is_used_when_nothing_is_configured() -> None:
    respx.get(f"{METRICS}/quicktunnel").mock(return_value=httpx.Response(200, json=QUICK))
    status = await preview_base(_settings())
    assert status.mode == "quick"
    assert status.base_url == "https://bright-owl-tango.trycloudflare.com"
    assert "changes when the tunnel restarts" in status.note
    link = preview_public_url(_settings(), "a" * 32, status.base_url)
    assert link == f"https://bright-owl-tango.trycloudflare.com/p/{'a' * 32}/"


@respx.mock
async def test_no_tunnel_means_no_link() -> None:
    respx.get(f"{METRICS}/quicktunnel").mock(side_effect=httpx.ConnectError("tunnel down"))
    status = await preview_base(_settings())
    assert (status.mode, status.base_url) == ("none", None)
    assert preview_public_url(_settings(), "a" * 32, status.base_url) is None


@respx.mock
async def test_a_token_without_a_hostname_is_not_a_quick_tunnel() -> None:
    route = respx.get(f"{METRICS}/quicktunnel").mock(return_value=httpx.Response(200, json=QUICK))
    status = await preview_base(_settings(cloudflare_tunnel_token="t"))
    assert (status.mode, status.base_url) == ("none", None)
    assert "PUBLIC_PREVIEW_BASE_URL" in status.note
    assert not route.called


@pytest.mark.parametrize(
    "base", ["http://localhost:8090", "http://127.0.0.1:8090", "http://abc.preview.localhost:8080"]
)
@respx.mock
async def test_a_local_address_is_never_a_preview_link(base: str) -> None:
    respx.get(f"{METRICS}/quicktunnel").mock(side_effect=httpx.ConnectError("tunnel down"))
    status = await preview_base(_settings(public_preview_base_url=base))
    assert status.base_url is None
    assert preview_public_url(_settings(public_preview_base_url=base), "a" * 32, base) is None


def test_tunnel_points_only_at_the_preview_port() -> None:
    """The tunnel's origin is Caddy's preview-only port, never the dashboard or the API."""
    if not (ROOT / "docker-compose.yml").is_file():
        pytest.skip("repo files are not inside the api container; run on the host")
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    block = compose.split("\n  tunnel:\n", 1)[1].split("\n\n", 1)[0]
    assert "--url http://caddy:8090" in block
    assert "dashboard" not in block and "api:8000" not in block and "ports:" not in block
    assert "TUNNEL_TOKEN: ${CLOUDFLARE_TUNNEL_TOKEN" in block  # token never on the command line
    caddy = (ROOT / "caddy" / "Caddyfile").read_text(encoding="utf-8")
    port = caddy.split(":8090 {", 1)[1]
    assert "reverse_proxy" not in port  # static files only, no proxying to the api/dashboard
