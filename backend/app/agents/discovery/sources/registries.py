"""Business registries → newly registered businesses (trigger: new_business).

- Companies House (UK): free API key, advanced company search by incorporation date + SIC.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any, ClassVar

import httpx

from app.agents.discovery.base import RawBusiness, RawLead, SourceContext
from app.db.models import EvidenceKind, TriggerType

# UK SIC 2007 codes for home services / trades
UK_SIC_HOME_SERVICES = [
    "43210",
    "43220",
    "43290",
    "43310",
    "43320",
    "43330",
    "43341",
    "43342",
    "43390",
    "43910",
    "43999",
    "81210",
    "81221",
    "81229",
    "81291",
    "81300",
    "80200",
    "95220",
]


def _since(ctx: SourceContext, default_days: int) -> date:
    raw = ctx.state.get("since")
    if raw:
        return date.fromisoformat(raw)
    return (datetime.now(UTC) - timedelta(days=default_days)).date()


class CompaniesHouseSource:
    key: ClassVar[str] = "companies_house"
    label: ClassVar[str] = "Companies House (UK)"
    description: ClassVar[str] = "Newly incorporated UK companies in the active industry."
    integration: ClassVar[str] = "companies_house"
    default_enabled: ClassVar[bool] = True
    default_schedule_minutes: ClassVar[int] = 360
    constraints: ClassVar[str] = "Official API; data used under Companies House terms."
    default_config: ClassVar[dict[str, Any]] = {"lookback_days": 7, "max_results": 100}
    ENDPOINT = "https://api.company-information.service.gov.uk/advanced-search/companies"

    async def fetch(self, ctx: SourceContext) -> list[RawLead]:
        key = ctx.settings.companies_house_api_key
        if key is None:
            return []
        since = _since(ctx, int(ctx.config.get("lookback_days", 7)))
        today = datetime.now(UTC).date()
        params = {
            "incorporated_from": since.isoformat(),
            "incorporated_to": today.isoformat(),
            "sic_codes": ",".join(UK_SIC_HOME_SERVICES),
            "company_status": "active",
            "size": str(ctx.config.get("max_results", 100)),
        }
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(self.ENDPOINT, params=params, auth=(key.get_secret_value(), ""))
        if resp.status_code == 404:  # no results
            return []
        resp.raise_for_status()
        ctx.state["since"] = today.isoformat()
        leads = []
        for item in resp.json().get("items", []):
            number = item.get("company_number")
            name = item.get("company_name")
            if not number or not name:
                continue
            addr = item.get("registered_office_address", {}) or {}
            address = ", ".join(
                str(addr[k]) for k in ("address_line_1", "locality", "postal_code") if addr.get(k)
            )
            url = f"https://find-and-update.company-information.service.gov.uk/company/{number}"
            leads.append(
                RawLead(
                    source_item_id=f"ch:{number}",
                    source_url=url,
                    trigger_type=TriggerType.NEW_BUSINESS,
                    title=f"New company: {name}",
                    text=f"{name} incorporated {item.get('date_of_creation')} "
                    f"(SIC {', '.join(item.get('sic_codes', []))}). {address}",
                    business=RawBusiness(
                        name=name,
                        address=address or None,
                        country_hint="GB",
                        registry_number=number,
                        registry_source="companies_house",
                        industry=ctx.runtime.active_industry,
                    ),
                    evidence_kind=EvidenceKind.REGISTRY_RECORD,
                    evidence_data={"registry": "companies_house", "record": item},
                )
            )
        return leads
