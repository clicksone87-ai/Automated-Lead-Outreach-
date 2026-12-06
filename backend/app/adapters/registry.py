"""Builds the adapter set: the real adapter when an integration is ready, otherwise a disabled one
that raises AdapterUnavailableError.

Mock adapters are only used by the test suite (APP_MODE=test and DEMO_MODE=true).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from pydantic import SecretStr

from app.adapters.apify import ApifyClient
from app.adapters.base import AdapterUnavailableError
from app.adapters.claude import ClaudeDesigner
from app.adapters.design import DesignLLM
from app.adapters.email import DisabledEmail, EmailAdapter, MockEmail, ResendEmail
from app.adapters.email_free import LocalVerifier
from app.adapters.email_render import EmailRenderer, FixtureRenderer, ReactEmailRenderer
from app.adapters.fetcher import SafeFetcher
from app.adapters.gemini import GeminiDesigner, GeminiLLM
from app.adapters.gmail import GmailComposeLink, GmailEmail
from app.adapters.google import (
    DisabledPageSpeed,
    DisabledPlaces,
    GooglePageSpeed,
    MockPageSpeed,
    MockPlaces,
    PageSpeedAdapter,
    PlacesAdapter,
)
from app.adapters.groq import FallbackLLM, GroqLLM
from app.adapters.llm import LLMAdapter, MockLLM
from app.adapters.mailbox import DisabledMailbox, ImapMailbox, MailboxAdapter, MockMailbox
from app.adapters.openai_design import OpenAIDesigner, OpenRouterDesigner
from app.adapters.search import DisabledSearch, MockSearch, SearchAdapter
from app.adapters.search_free import ExaSearch, FallbackSearch, SerperPlaces, SerperSearch
from app.adapters.search_router import (
    ScrapingDogSearch,
    SearloSearch,
    SerpApiSearch,
    TavilySearch,
)
from app.adapters.storage import LocalStorage, StorageAdapter
from app.adapters.verification import (
    DisabledVerifier,
    FallbackVerifier,
    MockVerifier,
    VerificationAdapter,
    ZeroBounceVerifier,
)
from app.config import Settings, get_settings, integration_status

logger = logging.getLogger(__name__)


class _DisabledLLM:
    name = "llm_disabled"
    is_mock = False

    def __init__(self, env: tuple[str, ...] = ("GEMINI_API_KEY",)) -> None:
        self._env = env

    async def structured(self, session: Any, request: Any, schema: Any) -> Any:
        raise AdapterUnavailableError("LLM", self._env)


@dataclass
class Adapters:
    llm: LLMAdapter
    search: SearchAdapter
    verification: VerificationAdapter
    pagespeed: PageSpeedAdapter
    places: PlacesAdapter
    email: EmailAdapter
    mailbox: MailboxAdapter
    storage: StorageAdapter
    fetcher: SafeFetcher
    apify: ApifyClient | None = None
    serper: SerperSearch | None = None
    renderer: EmailRenderer | None = None
    #: logo concepts and the AI website page; None = in-house logos and templates only
    designer: DesignLLM | None = None
    mocks_in_use: set[str] = field(default_factory=set)

    def uses_mock(self, *names: str) -> bool:
        return any(n in self.mocks_in_use for n in names)


def _key(v: SecretStr | None) -> str:
    return v.get_secret_value() if v else ""


def _designer(
    s: Settings, ready: Callable[[str], bool], gemini: GeminiLLM | None
) -> DesignLLM | None:
    """Design models in DESIGN_PROVIDER_ORDER, only those with a key; never in tests. Gemini
    shares the LLM's client so its request pacing covers both."""
    builders: dict[str, Callable[[], Any]] = {
        "claude": lambda: ClaudeDesigner(
            _key(s.anthropic_api_key), s.claude_design_model, effort=s.claude_design_effort
        ),
        "openai": lambda: OpenAIDesigner(_key(s.openai_api_key), s.openai_design_model),
        "gemini": lambda: GeminiDesigner(gemini) if gemini is not None else None,
        "openrouter": lambda: OpenRouterDesigner(
            _key(s.openrouter_api_key), s.openrouter_design_model
        ),
    }
    designers = [
        d for n in s.design_order if n in builders and ready(n) and (d := builders[n]()) is not None
    ]
    return DesignLLM(designers) if designers and not s.mocks_allowed else None


def build_adapters(s: Settings) -> Adapters:
    st = integration_status(s)
    mocks: set[str] = set()

    def ready(name: str) -> bool:
        return st[name].configured

    def fallback(name: str, mock: Any, disabled: Any) -> Any:
        if s.mocks_allowed:
            mocks.add(name)
            return mock
        return disabled

    # LLM
    gemini = (
        GeminiLLM(
            _key(s.gemini_api_key),
            text_model=s.gemini_text_model,
            vision_model=s.gemini_vision_model,
            logo_model=s.gemini_logo_model,
            fallback_models=s.gemini_fallbacks,
            rpm=s.gemini_rpm,
            extra_keys=s.gemini_extra_keys,
        )
        if ready("gemini")
        else None
    )
    llm: Any = gemini or fallback("gemini", MockLLM(), _DisabledLLM(("GEMINI_API_KEY",)))

    if s.llm_fallback_provider == "groq" and ready("groq") and not getattr(llm, "is_mock", False):
        fallbacks: list[Any] = [GroqLLM(_key(s.groq_api_key), s.groq_model)]
        if ready("openrouter"):
            fallbacks.append(
                OpenRouterDesigner(_key(s.openrouter_api_key), s.openrouter_design_model)
            )
        llm = FallbackLLM(llm, *fallbacks)

    # Search router: SEARCH_PROVIDER_ORDER, each provider within its own cap
    serper = (
        SerperSearch(_key(s.serper_api_key), fallback_key=_key(s.serper_api_key_fallback))
        if ready("serper")
        else None
    )
    builders: dict[str, Any] = {
        "serper": lambda: serper,
        "serpapi": lambda: SerpApiSearch(_key(s.serpapi_api_key)) if ready("serpapi") else None,
        "scrapingdog": lambda: (
            ScrapingDogSearch(_key(s.scrapingdog_api_key)) if ready("scrapingdog") else None
        ),
        "searlo": lambda: SearloSearch(_key(s.searlo_api_key)) if ready("searlo") else None,
        "tavily": lambda: TavilySearch(_key(s.tavily_api_key)) if ready("tavily") else None,
        "exa": lambda: ExaSearch(_key(s.exa_api_key)) if ready("exa") else None,
    }
    chain: list[SearchAdapter] = []
    for name in s.search_order:
        adapter = builders.get(name, lambda: None)()
        if adapter is not None and adapter not in chain:
            chain.append(adapter)
    search: Any = (
        FallbackSearch(chain) if chain else fallback("serper", MockSearch(), DisabledSearch())
    )

    # Verification
    verification: Any
    if ready("verification"):
        verification = LocalVerifier()
    elif ready("zerobounce"):
        verification = FallbackVerifier(
            ZeroBounceVerifier(_key(s.email_verification_api_key), free_tier=s.testing_tier),
            LocalVerifier(),
        )
    else:
        verification = fallback("verification", MockVerifier(), DisabledVerifier())

    pagespeed: Any = (
        GooglePageSpeed(_key(s.google_pagespeed_api_key))
        if ready("pagespeed")
        else fallback("pagespeed", MockPageSpeed(), DisabledPageSpeed())
    )

    # Business lookups (Google Business Profile) go through Serper's places endpoint.
    places: Any
    if serper is not None:
        places = SerperPlaces(serper)
    else:
        places = fallback("places", MockPlaces(), DisabledPlaces())

    email: Any
    if s.gmail_mode in ("draft", "send"):
        email = GmailEmail(
            s.gmail_sender.strip(),
            _key(s.gmail_app_password),
            delivery=s.gmail_mode,
            imap_host=s.gmail_imap_host,
            imap_port=s.gmail_imap_port,
            smtp_host=s.gmail_smtp_host,
            smtp_port=s.gmail_smtp_port,
            smtp_ssl_port=s.gmail_smtp_ssl_port,
        )
    elif s.gmail_mode == "compose":
        email = GmailComposeLink(s.gmail_sender.strip())
    elif ready("resend"):
        email = ResendEmail(_key(s.resend_api_key))
    else:
        email = fallback("resend", MockEmail(), DisabledEmail())

    # Replies are read from the same Gmail inbox the drafts go to.
    mailbox: Any
    if ready("mailbox"):
        mailbox = ImapMailbox(
            s.gmail_imap_host,
            s.gmail_sender.strip(),
            _key(s.gmail_app_password),
            port=s.gmail_imap_port,
        )
    else:
        mailbox = fallback("mailbox", MockMailbox(), DisabledMailbox())

    adapters = Adapters(
        llm=llm,
        search=search,
        verification=verification,
        pagespeed=pagespeed,
        places=places,
        email=email,
        mailbox=mailbox,
        storage=LocalStorage(s.data_dir),
        fetcher=SafeFetcher(s.crawler_user_agent),
        apify=ApifyClient(_key(s.apify_api_token)) if ready("apify") else None,
        serper=serper,
        renderer=FixtureRenderer()
        if s.mocks_allowed
        # beside the site builder: node_modules on a Windows bind mount make a render take ~10 s
        else ReactEmailRenderer(s.email_templates_dir, s.site_builder_root / "email-renderer"),
        designer=_designer(s, ready, gemini),
        mocks_in_use=mocks,
    )
    if mocks:
        logger.warning("TEST SUITE: using mock adapters for %s", sorted(mocks))
    return adapters


@lru_cache(maxsize=1)
def get_adapters() -> Adapters:
    return build_adapters(get_settings())
