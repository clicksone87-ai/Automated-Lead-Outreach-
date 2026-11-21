"""The outdated-site search rotates countries, so every market is reached within a few runs."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from app.agents.discovery.proactive_triggers.local_sites import CITIES, LocalSitesSource


def _ctx(countries: list[str], **config: Any) -> Any:
    runtime = SimpleNamespace(active_industry="home_services", target_countries=countries)
    return SimpleNamespace(runtime=runtime, config=config)


def test_countries_take_turns() -> None:
    countries = [c for c in ("US", "GB", "DE", "FR", "IE") if c in CITIES]
    queries = LocalSitesSource().queries(_ctx(countries, pages=1))
    first = [country for _, country, _ in queries[: len(countries)]]
    assert first == countries  # one query per market before any market repeats
    assert {c for _, c, _ in queries} == set(countries)
    assert len(queries) == len(set(queries))
