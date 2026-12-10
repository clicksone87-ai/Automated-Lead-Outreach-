"""Application configuration.

Environment values are initial values; runtime-editable settings live in the `settings` table.
A missing API key never crashes the system: `integration_status()` reports it, the adapter is
disabled and the dashboard shows "Needs API key".
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)


class AppMode(StrEnum):
    LOCAL = "local"
    SERVER = "server"
    TEST = "test"


class AppTier(StrEnum):
    """`free`: providers run on their free plans until those are used up; paid-only
    integrations stay off. `paid` switches them on."""

    FREE = "free"
    PAID = "paid"


# The automated test suite (APP_MODE=test, set before import) never reads the real .env:
# tests are hermetic and can never pick up live keys or local limits.
_ENV_FILES: tuple[str, ...] | None = (
    None if os.environ.get("APP_MODE") == "test" else (".env", "../.env")
)


# Public Overpass instances, in the order they are tried after OVERPASS_API_URL.
DEFAULT_OVERPASS_MIRRORS: tuple[str, ...] = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_ENV_FILES,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Runtime
    app_mode: AppMode = AppMode.LOCAL
    app_tier: AppTier = AppTier.FREE
    # Local estimated quota switch; provider-reported balances and actual API limits remain.
    provider_quota_enforcement: bool = True
    log_level: str = "INFO"
    # Fixture-backed mocks for integrations without keys. Honoured ONLY when APP_MODE=test
    # (the automated test suite); the running system never uses mock adapters or mock data.
    demo_mode: bool = False

    # Provider selection
    llm_provider: str = "gemini"  # Groq answers when Gemini's quota is used up
    search_provider: str = "serper"  # first in SEARCH_PROVIDER_ORDER's fallback chain
    email_provider: str = "gmail"  # gmail (drafts in the owner's Gmail) | resend

    # Gemini (free tier) — model names from config, never hard-coded in agents
    gemini_api_key: SecretStr | None = None
    gemini_text_model: str = "gemini-3.5-flash-lite"
    gemini_vision_model: str = "gemini-3.5-flash-lite"
    gemini_logo_model: str = "gemini-3.5-flash"
    gemini_fallback_models: str = (
        "gemini-3.5-flash,gemini-3.8-flash,gemini-3.7-flash,gemini-3.6-flash,gemini-3-flash-preview"
    )
    gemini_rpm: int = Field(default=10, ge=1)
    gemini_daily_request_cap: int = Field(default=500, ge=0)  # per key
    # Extra keys (comma separated), used in turn when a key's daily limit for a model runs out.
    # The owner's decision (2026-12-04), at the owner's risk: Google's terms forbid using several
    # keys to get around its free limits, and it may suspend the accounts behind them.
    gemini_api_keys: SecretStr | None = None

    # Serper (Google results via API: web + local) and Exa (fallback search)
    serper_api_key: SecretStr | None = None
    serper_free_credits: int = Field(default=2500, ge=0)
    exa_api_key: SecretStr | None = None
    exa_free_credit_usd: float = Field(default=10.0, ge=0)

    # Apify (licensed third-party provider; Facebook and Instagram posts only, one token)
    apify_api_token: SecretStr | None = None
    apify_monthly_cap_usd: float = Field(default=5.0, ge=0)

    # Scout profiles: official APIs (both optional; free)
    twitch_client_id: SecretStr | None = None
    twitch_client_secret: SecretStr | None = None
    github_token: SecretStr | None = None

    # PageSpeed free quota guard (Google's own limit is far higher)
    pagespeed_daily_cap: int = Field(default=400, ge=0)

    database_url: str = "postgresql+psycopg://leads:leads@localhost:5432/leads"
    # Host port docker compose publishes Postgres on (read by compose; listed for 1:1 mapping)
    postgres_port: int = 5432
    redis_url: str = "redis://localhost:6379/0"
    data_dir: Path = Path("./data")
    # Website templates (mounted read-only at /site-templates in the containers)
    site_templates_dir: Path = Path("/site-templates")
    email_templates_dir: Path = Path("/email-templates")
    # Template dependencies and compiled bundles. Empty = DATA_DIR/site-builder. Compose puts
    # it on a Docker volume: thousands of small files are slow on a Windows bind mount.
    site_builder_dir: Path | None = None
    # Signs unsubscribe links (and other tokens). Set a long random value on a server.
    app_secret: SecretStr | None = None
    dashboard_origin: str = "http://localhost:3000"
    # Optional bearer token for the API (recommended when moving to a server). Empty = off.
    api_token: SecretStr | None = None

    # Markets: every country is a target except these (ISO 3166-1 alpha-2, comma separated)
    excluded_countries: str = "PK,IN,BD"
    all_countries_outreach_enabled: bool = True
    # Social posts older than this (or without a timestamp) are dropped
    social_max_post_age_hours: int = Field(default=8, ge=1, le=168)

    # Design models: logo concepts and the AI-designed website page, tried in
    # DESIGN_PROVIDER_ORDER. Claude and OpenAI are paid (within the budget caps); Gemini is the
    # free one. With none available, logos are designed in code and websites use the templates.
    anthropic_api_key: SecretStr | None = None
    claude_design_model: str = "claude-opus-5-5"
    claude_design_effort: str = Field(default="medium", pattern=r"^(low|medium|high|xhigh|max)$")
    openai_api_key: SecretStr | None = None
    openai_design_model: str = "gpt-5"
    design_provider_order: str = "claude,openai,gemini,openrouter"
    # OpenRouter's free models (one account, its own free limits) design when Gemini cannot
    openrouter_api_key: SecretStr | None = None
    openrouter_design_model: str = "openrouter/free"
    ai_website_design: bool = True
    # Website previews stay off until a person enables them after the outreach phase.
    website_builder_enabled: bool = False
    # Disable all asset generation during the current email and manual outreach phase.
    asset_generation_enabled: bool = False
    # Gemini heavy-lane requests the free asset backfill leaves for real leads each day
    free_design_reserve: int = Field(default=30, ge=0)
    # Our own past work as design references (private, never committed): the raw sample
    # folders and the library built from them (`python -m app.cli build-design-library`)
    # Photos for the AI website, tried in this order: Pexels and Pixabay when their free keys
    # are set, then Openverse (no key), then a generated scene from Pollinations (no key)
    pexels_api_key: SecretStr | None = None
    pixabay_api_key: SecretStr | None = None
    design_library_dir: Path = Path("design-library")
    design_samples_dir: Path = Path("Design Samples")
    website_samples_dir: Path = Path("Websites Samples")

    # LLM fallback when Gemini's daily cap is used up (scoring and drafting only)
    llm_fallback_provider: str = "groq"  # groq | "" (off)
    groq_api_key: SecretStr | None = None
    groq_model: str = ""  # empty = DEFAULT_GROQ_MODEL
    groq_daily_request_cap: int = Field(default=900, ge=0)

    # Search router: tried in this order, each within its own cap
    search_provider_order: str = "serper,serpapi,scrapingdog,searlo,tavily,exa"
    serper_api_key_fallback: SecretStr | None = None
    # The free credits are one-time, so a daily ceiling spreads them over weeks.
    serper_daily_cap: int = Field(default=60, ge=0)
    serpapi_api_key: SecretStr | None = None
    serpapi_monthly_cap: int = Field(default=90, ge=0)
    scrapingdog_api_key: SecretStr | None = None
    scrapingdog_monthly_cap: int = Field(default=900, ge=0)
    searlo_api_key: SecretStr | None = None
    searlo_monthly_cap: int = Field(default=100, ge=0)
    tavily_api_key: SecretStr | None = None
    tavily_monthly_cap: int = Field(default=900, ge=0)
    exa_monthly_cap: int = Field(default=500, ge=0)

    # Open data and registries (no keys)
    overpass_api_url: str = "https://overpass-api.de/api/interpreter"
    # Comma separated, tried in order after the main URL. Empty = the public mirrors in
    # DEFAULT_OVERPASS_MIRRORS; "none" = no fallback.
    overpass_fallback_urls: str = ""
    overpass_max_requests_per_minute: int = Field(default=2, ge=1)
    # Sent in the User-Agent so mirror operators can reach us. Empty = GMAIL_SENDER.
    overpass_contact_email: str = ""
    geofabrik_base_url: str = "https://download.geofabrik.de"
    geofabrik_enabled: bool = False
    fr_recherche_entreprises_url: str = "https://recherche-entreprises.api.gouv.fr"
    fr_recherche_max_rps: int = Field(default=5, ge=1, le=7)
    no_brreg_api_url: str = "https://data.brreg.no/enhetsregisteret/api"
    osm_attribution: str = "© OpenStreetMap contributors (ODbL)"

    # Weekly world sweep: the most populous cities of every market, one seventh of the
    # countries per day, searched on OpenStreetMap.
    osm_sweep_enabled: bool = True
    osm_sweep_cities_per_country: int = Field(default=10, ge=1, le=50)
    osm_sweep_radius_m: int = Field(default=8000, ge=500, le=25000)
    # Attempts per city and day before it is marked failed (backoff between attempts)
    osm_sweep_max_attempts: int = Field(default=5, ge=1, le=20)
    # New leads per day from the sweep (every business found is still stored)
    osm_sweep_daily_lead_cap: int = Field(default=300, ge=0)
    # A sweep day starts at this local time (owner decision 2026-11-28: 07:00 Pakistan time);
    # before it, the previous day's cities are finished.
    osm_sweep_day_start: str = Field(default="07:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    osm_sweep_timezone: str = "Asia/Karachi"
    geonames_cities_url: str = "https://download.geonames.org/export/dump/cities15000.zip"
    geonames_refresh_days: int = Field(default=30, ge=1)
    geonames_attribution: str = "GeoNames (geonames.org), CC BY 4.0"

    # Social providers (all on; each platform falls back to the next provider)
    social_sources_enabled: bool = True
    social_platforms: str = "instagram,tiktok,facebook,x,reddit,youtube,linkedin,threads,linktree"
    ensembledata_api_token: SecretStr | None = None
    scrapecreators_api_key: SecretStr | None = None
    socialcrawl_api_key: SecretStr | None = None
    social_provider_daily_cap: int = Field(default=50, ge=0)

    # Outreach email from the owner's Gmail (compose link, IMAP draft, or SMTP send); replies
    # are read from the same inbox over IMAP
    outreach_email_mode: str = "gmail"  # gmail | provider (EMAIL_PROVIDER=resend)
    gmail_sender: str = ""
    gmail_app_password: SecretStr | None = None
    gmail_delivery: str = "draft"  # draft | send
    gmail_imap_host: str = "imap.gmail.com"
    gmail_imap_port: int = 993
    gmail_smtp_host: str = "smtp.gmail.com"
    gmail_smtp_port: int = 587
    gmail_smtp_ssl_port: int = 465  # fallback when STARTTLS on 587 fails
    gmail_daily_send_cap: int = Field(default=400, ge=0)
    gmail_daily_draft_cap: int = Field(default=1000, ge=0)
    reply_to_email: str = ""
    zerobounce_monthly_cap: int = Field(default=90, ge=0)

    # Google PageSpeed Insights
    google_pagespeed_api_key: SecretStr | None = None

    # Email sending + sender identity
    resend_api_key: SecretStr | None = None
    sending_domain: str = ""
    sender_name: str = ""
    sender_business_name: str = ""
    portfolio_url: str = ""
    # True facts about the agency that emails may state (the owner's own description).
    agency_pitch: str = (
        "Clicksone is a full-service digital agency with more than 140 services: websites, "
        "redesigns, logos and branding, SEO, marketing and advertising."
    )
    # The one package every email offers: logo with source files, website with source code,
    # development, hosting and deployment, all for this price (owner decision 2026-12-03).
    offer_price_usd: int = Field(default=100, ge=1)

    # Email verification: local (syntax + MX, free) | zerobounce
    email_verification_provider: str = "local"
    email_verification_api_key: SecretStr | None = None

    # Registries
    companies_house_api_key: SecretStr | None = None

    # Public URLs
    public_preview_base_url: str = ""
    public_api_base_url: str = ""
    # Cloudflare Tunnel in front of the preview-only Caddy port: a token = named tunnel with a
    # stable hostname (PUBLIC_PREVIEW_BASE_URL); none = quick tunnel, read from its metrics.
    cloudflare_tunnel_token: SecretStr | None = None
    # cloudflared metrics inside the compose network (.env sets http://tunnel:2000); empty = off
    tunnel_metrics_url: str = ""

    # Initial limits (seeded into the `settings` table)
    monthly_budget_usd: float = Field(default=120.0, ge=0)
    daily_budget_usd: float = Field(default=4.0, ge=0)
    min_intent_score: int = Field(default=60, ge=0, le=100)
    cooldown_days: int = Field(default=90, ge=0)
    daily_send_limit: int = Field(default=10, ge=0)
    autonomy_stage: int = Field(default=1, ge=1, le=3)
    max_job_attempts: int = Field(default=4, ge=1, le=10)

    # Crawler identity
    crawler_user_agent: str = (
        "LeadsSystemBot/0.1 (+contact via sender website; respects robots.txt)"
    )

    @property
    def mocks_allowed(self) -> bool:
        """Mock adapters exist for the automated test suite only."""
        return self.demo_mode and self.app_mode == AppMode.TEST

    @property
    def testing_tier(self) -> bool:
        return self.app_tier == AppTier.FREE

    @property
    def sender_domain(self) -> str:
        """The sending domain (Resend), else the Gmail address's domain."""
        gmail_domain = self.gmail_sender.strip().rpartition("@")[2]
        # a reserved .local name when neither is set: never routable, never a local link
        return self.sending_domain or gmail_domain or "test-agency.local"

    @property
    def gmail_mode(self) -> str:
        """draft | send (App Password set), compose (link only), or "" when Gmail is not used."""
        if self.outreach_email_mode != "gmail" or not self.gmail_sender.strip():
            return ""
        if not _has(self.gmail_app_password):
            return "compose"
        return "send" if self.gmail_delivery == "send" else "draft"

    @property
    def from_address(self) -> str:
        name = self.sender_business_name or self.sender_name or "Outreach"
        if self.gmail_mode:
            return f"{name} <{self.gmail_sender.strip()}>"
        return f"{name} <outreach@{self.sender_domain}>"

    @property
    def reply_address(self) -> str:
        if self.gmail_mode:
            return self.reply_to_email.strip() or self.gmail_sender.strip()
        return f"replies@{self.sender_domain}"

    @property
    def site_builder_root(self) -> Path:
        return self.site_builder_dir or self.data_dir / "site-builder"

    @property
    def excluded_country_set(self) -> frozenset[str]:
        return frozenset(c.strip().upper() for c in self.excluded_countries.split(",") if c.strip())

    @property
    def overpass_urls(self) -> list[str]:
        """Main Overpass URL first, then the fallback mirrors (never the same URL twice)."""
        raw = self.overpass_fallback_urls.strip()
        if raw.lower() == "none":
            extra: list[str] = []
        elif raw:
            extra = [u.strip() for u in raw.split(",") if u.strip()]
        else:
            extra = list(DEFAULT_OVERPASS_MIRRORS)
        return list(dict.fromkeys(u for u in (self.overpass_api_url.strip(), *extra) if u))

    @property
    def overpass_contact(self) -> str:
        return self.overpass_contact_email.strip() or self.gmail_sender.strip()

    @property
    def search_order(self) -> list[str]:
        return [p.strip().lower() for p in self.search_provider_order.split(",") if p.strip()]

    @property
    def design_order(self) -> list[str]:
        return [p.strip().lower() for p in self.design_provider_order.split(",") if p.strip()]

    @property
    def social_platform_list(self) -> list[str]:
        return [p.strip().lower() for p in self.social_platforms.split(",") if p.strip()]

    @property
    def gemini_fallbacks(self) -> list[str]:
        return [m.strip() for m in self.gemini_fallback_models.split(",") if m.strip()]

    @property
    def gemini_extra_keys(self) -> list[str]:
        raw = self.gemini_api_keys.get_secret_value() if self.gemini_api_keys else ""
        return [k.strip() for k in raw.split(",") if k.strip()]

    @property
    def gemini_key_count(self) -> int:
        main = self.gemini_api_key.get_secret_value().strip() if self.gemini_api_key else ""
        return max(1, len({*self.gemini_extra_keys, *([main] if main else [])}))

    @property
    def public_links_enabled(self) -> bool:
        """True when previews can be linked publicly (screenshots are attached either way)."""
        from app.services.email_links import public_base  # noqa: PLC0415 - avoids an import cycle

        return public_base(self.public_preview_base_url) is not None


# Paid-only integrations: off while APP_TIER=free, keys or not.
PAID_ONLY: frozenset[str] = frozenset({"resend"})


@dataclass(frozen=True, slots=True)
class IntegrationStatus:
    key: str
    label: str
    env_vars: tuple[str, ...]
    has_keys: bool
    paid: bool
    signup_url: str
    #: "ready" | "needs_api_key" | "off_paid_plan" | "off"
    state: str = "ready"
    note: str = ""

    @property
    def configured(self) -> bool:
        """Usable right now: keys present, provider selected, not forced off."""
        return self.state == "ready"


def _has(value: SecretStr | str | None) -> bool:
    if value is None:
        return False
    raw = value.get_secret_value() if isinstance(value, SecretStr) else value
    return bool(raw.strip())


_PLACEHOLDER_HOSTS = ("example.com", "example.org", "example.net")
#: status_reason of an approved lead held until the sender identity is real
SENDER_HOLD = "sender identity missing: waiting for real sender details before any Gmail draft"


def _is_placeholder(name: str, value: str) -> bool:
    lowered = value.lower()
    host = lowered.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]
    return (
        lowered == "test"
        or lowered.startswith("test ")
        or (name == "PORTFOLIO_URL" and any(host == h or host.endswith("." + h)
                                            for h in _PLACEHOLDER_HOSTS))
    )  # fmt: skip


def sender_placeholders(s: Settings) -> list[str]:
    """Sender fields that are still empty or a "Test …" / example.com placeholder. While any is
    left, no Gmail draft is created and nothing is sent (owner decision). The business works
    virtually, so no postal address is used (owner decision 2026-11-28)."""
    required = {
        "SENDER_NAME": s.sender_name,
        "SENDER_BUSINESS_NAME": s.sender_business_name,
        "PORTFOLIO_URL": s.portfolio_url,
    }
    return [
        name
        for name, raw in required.items()
        if not (value := (raw or "").strip()) or _is_placeholder(name, value)
    ]


def integration_status(s: Settings) -> dict[str, IntegrationStatus]:
    """Every external integration with its current state (Sources page, adapter registry)."""
    search, email = s.search_provider, s.email_provider
    sender_ok = not sender_placeholders(s)
    gmail_ok = _has(s.gmail_sender) and _has(s.gmail_app_password)
    # key, label, env vars, keys present, paid, signup url, selected (active) provider
    keyed: list[tuple[str, str, str, SecretStr | None, str]] = [
        ("gemini", "Gemini", "GEMINI_API_KEY", s.gemini_api_key,
         "https://aistudio.google.com/apikey"),
        ("groq", "Groq (when Gemini's quota is used up)", "GROQ_API_KEY", s.groq_api_key,
         "https://console.groq.com/keys"),
        ("serpapi", "SerpAPI search", "SERPAPI_API_KEY", s.serpapi_api_key,
         "https://serpapi.com/manage-api-key"),
        ("scrapingdog", "ScrapingDog search", "SCRAPINGDOG_API_KEY", s.scrapingdog_api_key,
         "https://www.scrapingdog.com"),
        ("searlo", "Searlo search", "SEARLO_API_KEY", s.searlo_api_key, "https://searlo.tech"),
        ("tavily", "Tavily search", "TAVILY_API_KEY", s.tavily_api_key, "https://app.tavily.com"),
        ("ensembledata", "EnsembleData (social posts)", "ENSEMBLEDATA_API_TOKEN",
         s.ensembledata_api_token, "https://ensembledata.com"),
        ("scrapecreators", "ScrapeCreators (social posts)", "SCRAPECREATORS_API_KEY",
         s.scrapecreators_api_key, "https://scrapecreators.com"),
        ("socialcrawl", "SocialCrawl (social posts)", "SOCIALCRAWL_API_KEY",
         s.socialcrawl_api_key, "https://socialcrawl.dev"),
        ("gmail_draft", "Gmail drafts (App Password)", "GMAIL_APP_PASSWORD",
         s.gmail_app_password, "https://myaccount.google.com/apppasswords"),
        ("apify", "Apify (Facebook and Instagram posts)", "APIFY_API_TOKEN", s.apify_api_token,
         "https://console.apify.com/account/integrations"),
        ("pagespeed", "PageSpeed Insights", "GOOGLE_PAGESPEED_API_KEY",
         s.google_pagespeed_api_key,
         "https://developers.google.com/speed/docs/insights/v5/get-started"),
        ("companies_house", "Companies House", "COMPANIES_HOUSE_API_KEY",
         s.companies_house_api_key, "https://developer.company-information.service.gov.uk"),
    ]  # fmt: skip
    specs: list[tuple[str, str, tuple[str, ...], bool, bool, str, bool]] = [
        (key, label, (env,), _has(value), False, url, True) for key, label, env, value, url in keyed
    ]
    specs += [
        ("serper", "Serper (Google results)", ("SERPER_API_KEY",), _has(s.serper_api_key), False,
         "https://serper.dev", search in ("serper", "exa")),
        ("exa", "Exa search", ("EXA_API_KEY",), _has(s.exa_api_key), False, "https://exa.ai",
         search in ("serper", "exa")),
        ("resend", "Resend", ("RESEND_API_KEY", "SENDING_DOMAIN"),
         _has(s.resend_api_key) and _has(s.sending_domain), True, "https://resend.com",
         email == "resend"),
        ("mailbox", "Reply inbox (Gmail IMAP)", ("GMAIL_SENDER", "GMAIL_APP_PASSWORD"), gmail_ok,
         False, "https://myaccount.google.com/apppasswords", True),
        ("sender_identity", "Sender identity", ("SENDER_NAME", "SENDER_BUSINESS_NAME",
         "PORTFOLIO_URL"), sender_ok, False, "", True),
        ("verification", "Email check (syntax + MX)", ("EMAIL_VERIFICATION_PROVIDER",), True,
         False, "", s.email_verification_provider == "local"),
        ("zerobounce", "ZeroBounce email check", ("EMAIL_VERIFICATION_API_KEY",),
         _has(s.email_verification_api_key), False, "https://www.zerobounce.net",
         s.email_verification_provider == "zerobounce"),
        ("claude", "Claude (logo and website design)", ("ANTHROPIC_API_KEY",),
         _has(s.anthropic_api_key), True, "https://console.anthropic.com/settings/keys",
         "claude" in s.design_order),
        ("openai", "OpenAI (logo and website design)", ("OPENAI_API_KEY",),
         _has(s.openai_api_key), True, "https://platform.openai.com/api-keys",
         "openai" in s.design_order),
        ("openrouter", "OpenRouter free models (design after Gemini)", ("OPENROUTER_API_KEY",),
         _has(s.openrouter_api_key), False, "https://openrouter.ai/keys",
         "openrouter" in s.design_order),
        # Open data sources that need no key
        ("rss", "RSS / Atom feeds", (), True, False, "", True),
        ("web", "Public websites & directories", (), True, False, "", True),
    ]  # fmt: skip
    out: dict[str, IntegrationStatus] = {}
    for key, label, env, has_keys, paid, url, selected in specs:
        if s.testing_tier and key in PAID_ONLY:
            state, note = "off_paid_plan", "Paid plan: off for now"
        elif not selected:
            state, note = "off", "Inactive provider"
        elif not has_keys:
            state, note = "needs_api_key", f"Set {', '.join(env)}"
        else:
            state, note = "ready", ""
        out[key] = IntegrationStatus(key, label, env, has_keys, paid, url, state, note)
    # Derived: the licensed social providers (any one with a key runs the social source).
    social = [out[k] for k in ("ensembledata", "scrapecreators", "socialcrawl")]
    ready = [x for x in social if x.configured]
    out["social_providers"] = IntegrationStatus(
        "social_providers", "Social data providers", tuple(e for x in social for e in x.env_vars),
        bool(ready), False, "", "ready" if ready else "needs_api_key",
        "" if ready else "Set at least one social provider key",
    )  # fmt: skip
    return out


def log_missing_integrations(s: Settings) -> None:
    for status in integration_status(s).values():
        if status.state == "needs_api_key":
            logger.warning(
                "integration disabled: %s (set %s)", status.label, ", ".join(status.env_vars)
            )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
