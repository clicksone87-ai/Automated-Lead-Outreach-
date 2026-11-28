"""Business search API: start a no-website / outdated-website search and read its results, the
countries and cities to choose from, and the progress of the weekly OpenStreetMap sweep."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.adapters.opendata import CATEGORIES, ROUTES, WebsiteStatus
from app.api.deps import SessionDep, SettingsDep
from app.db.models import DiscoveryJob, GeoCity
from app.services import business_search, osm_sweep, runtime_settings

router = APIRouter(prefix="/api/discovery", tags=["discovery"])


class SearchIn(BaseModel):
    country: str = Field(min_length=2, max_length=2, description="ISO 3166-1 alpha-2")
    city: str = Field(min_length=1, max_length=200)
    category: str = Field(min_length=1, max_length=100)
    max_results: int = Field(default=50, ge=1, le=business_search.MAX_PER_SEARCH)
    sources: list[str] | None = None


@router.get("/options")
async def options(settings: SettingsDep) -> dict[str, Any]:
    return {
        "categories": sorted(CATEGORIES),
        "routes": {k: list(v) for k, v in ROUTES.items()},
        "default_route": ["osm"],
        "excluded_countries": sorted(settings.excluded_country_set),
        "website_statuses": [s.value for s in WebsiteStatus],
        "osm_attribution": settings.osm_attribution,
        "max_per_search": business_search.MAX_PER_SEARCH,
    }


@router.get("/countries")
async def countries(session: SessionDep, settings: SettingsDep) -> list[dict[str, Any]]:
    """Every country with known cities (GeoNames), excluded markets left out. The dashboard
    shows the full country name."""
    rows = (
        await session.execute(
            select(GeoCity.country, func.count())
            .group_by(GeoCity.country)
            .order_by(GeoCity.country)
        )
    ).all()
    excluded = settings.excluded_country_set
    return [{"code": code, "cities": int(n)} for code, n in rows if code not in excluded]


@router.get("/cities")
async def cities(
    session: SessionDep,
    country: str = Query(min_length=2, max_length=2),
    q: str = Query(default="", max_length=100),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict[str, Any]]:
    """A country's cities, largest first; `q` narrows them to names starting with it."""
    stmt = select(GeoCity.name, GeoCity.population).where(GeoCity.country == country.upper())
    prefix = q.strip().replace("\\", "").replace("%", "").replace("_", "")
    if prefix:
        stmt = stmt.where(
            or_(GeoCity.name.ilike(f"{prefix}%"), GeoCity.ascii_name.ilike(f"{prefix}%"))
        )
    rows = (await session.execute(stmt.order_by(GeoCity.population.desc()).limit(limit))).all()
    return [{"name": name, "population": int(pop)} for name, pop in rows]


@router.post("/search", status_code=status.HTTP_202_ACCEPTED)
async def search(
    body: SearchIn, session: SessionDep, settings: SettingsDep, background: BackgroundTasks
) -> dict[str, Any]:
    try:
        job = await business_search.start_job(
            session, settings, country=body.country, city=body.city, category=body.category,
            max_results=body.max_results, sources=body.sources, requested_by="dashboard",
        )  # fmt: skip
    except ValueError as exc:  # includes ExcludedMarketError
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    rs = await runtime_settings.load(session)
    await session.commit()
    background.add_task(business_search.run_job, job.id, settings, industry=rs.active_industry)
    return business_search.job_out(job)


@router.get("/jobs")
async def jobs(session: SessionDep, limit: int = 50) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(DiscoveryJob).order_by(DiscoveryJob.created_at.desc()).limit(min(limit, 200))
        )
    ).scalars()
    return [business_search.job_out(j) for j in rows]


@router.get("/jobs/{job_id}")
async def job(job_id: uuid.UUID, session: SessionDep) -> dict[str, Any]:
    j = await session.get(DiscoveryJob, job_id)
    if j is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "job not found")
    return {**business_search.job_out(j), "results": await business_search.job_results(session, j)}


@router.get("/sweep")
async def sweep(session: SessionDep, settings: SettingsDep) -> dict[str, Any]:
    """Today's countries and cities (done / failed / pending), businesses per country this
    week, and the GeoNames and OpenStreetMap attributions."""
    return await osm_sweep.status(session, settings, datetime.now(UTC))
