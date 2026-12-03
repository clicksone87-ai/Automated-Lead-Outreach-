"""Branding agent: brand extraction and logo concepts.

Extracts colours, fonts, logo and social links from the business's site (each value records its
source) and collects competitor logos. The LLM then designs three SVG logo concepts, which are
sanitised, rendered and checked for wording and similarity to the competitor logos.
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
import uuid
from dataclasses import dataclass, field
from typing import Any, ClassVar

from PIL import Image, UnidentifiedImageError
from sqlalchemy import select

from app.adapters.base import AdapterUnavailableError
from app.adapters.fetcher import FetchError, RobotsDisallowedError
from app.adapters.llm import LLMOutputError, LLMRequest
from app.agents.audit.browser import GuardedBrowser
from app.agents.branding import board, logo_sets, studio, typefaces
from app.agents.branding.extract import BrandExtraction, extract
from app.agents.branding.logos import (
    STYLES,
    LogoPrompt,
    LogoSpec,
    SvgRejectedError,
    has_background,
    outline_text,
    render_page,
    sanitize_svg,
    strip_background,
    text_matches,
)
from app.agents.trades import trade_of
from app.db.models import (
    Audit,
    BrandProfile,
    Brief,
    Business,
    EvidenceKind,
    Lead,
    LeadStatus,
    LogoConcept,
)
from app.db.session import session_scope
from app.orchestrator import quota
from app.orchestrator.agents import AgentContext, AgentOutcome, register
from app.orchestrator.budget import BudgetExceededError
from app.orchestrator.errors import TransientAgentError
from app.orchestrator.steps import FREE_ASSETS
from app.policy.engine import PolicyEngine
from app.quality.images import compare
from app.services import design_library, evidence
from app.services.competitors import competitor_domains
from app.services.not_useful import NotUsefulReason
from app.services.not_useful_leads import stop

logger = logging.getLogger(__name__)

COMPETITOR_LIMIT = 3
MAX_LOGO_BYTES = 2 * 1024 * 1024
MIN_LOGO_SIDE = 16
_PIL_EXT = {"PNG": "png", "JPEG": "jpg", "GIF": "gif", "WEBP": "webp", "ICO": "ico", "BMP": "bmp"}
ROLES = ("primary", "accent", "secondary", "extra", "extra")
LOGO_SIZES = (1024, 512)
# Free-tier logo models are sometimes slow or overloaded; concepts not ready by then are
# dropped rather than holding up the whole heavy lane.
LOGO_PHASE_BUDGET_S = 300.0


async def within_budget(coros: list[Any], budget_s: float) -> list[Any]:
    """Run concurrently; results in order, an exception per failure, TimeoutError if late."""
    tasks = [asyncio.ensure_future(c) for c in coros]
    _, pending = await asyncio.wait(tasks, timeout=budget_s)
    for t in pending:
        t.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    out: list[Any] = []
    for t in tasks:
        if t in pending:
            out.append(TimeoutError(f"not ready within {budget_s:.0f}s"))
        elif t.exception() is not None:
            out.append(t.exception())
        else:
            out.append(t.result())
    return out


MARK_SIZES = (512, 192, 64)  # app icon, Android icon, favicon


_LEGAL_SUFFIX = re.compile(
    r"[,\s]+(ltd\.?|limited|llc|l\.l\.c\.|inc\.?|incorporated|co\.?|corp\.?|plc|gmbh|"
    r"s\.?l\.?|s\.?a\.?r\.?l\.?)$",
    re.I,
)


def logo_text(name: str) -> str:
    """The wording for the logo: the business name without legal suffixes."""
    text = name.strip()
    while True:
        stripped = _LEGAL_SUFFIX.sub("", text).strip()
        if stripped == text or not stripped:
            return text
        text = stripped


@dataclass(slots=True)
class LogoAsset:
    path: str
    evidence_id: str
    url: str | None
    how: str
    format: str


@dataclass(slots=True)
class SiteBrand:
    url: str
    extraction: BrandExtraction
    page_evidence_id: str
    logo: LogoAsset | None = None
    stylesheet_evidence: dict[str, str] = field(default_factory=dict)


def logo_format(content: bytes) -> str | None:
    """'svg' or a raster extension if the bytes really are a usable logo image, else None."""
    if len(content) > MAX_LOGO_BYTES or not content:
        return None
    head = content[:2048].lstrip().lower()
    if head.startswith((b"<svg", b"<?xml")) and b"<svg" in content[:4096].lower():
        return "svg"
    if head.startswith((b"<!doctype", b"<html")):
        return None  # soft-404 page served with status 200
    try:
        with Image.open(io.BytesIO(content)) as img:
            img.verify()
        with Image.open(io.BytesIO(content)) as img:
            if min(img.size) < MIN_LOGO_SIDE:
                return None
            return _PIL_EXT.get(img.format or "")
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
        return None


class BrandingAgent:
    name: ClassVar[str] = "branding"
    expensive: ClassVar[bool] = True  # logo generation spends money

    def __init__(self, browser_factory: Any = None) -> None:
        self._browser_factory = browser_factory or GuardedBrowser

    async def run(self, ctx: AgentContext, lead_id: uuid.UUID) -> AgentOutcome:
        s = ctx.session
        lead = await s.get(Lead, lead_id)
        brief_row = await s.get(Brief, lead_id)
        if lead is None or brief_row is None or lead.business_id is None:
            return AgentOutcome(False, None, "missing lead/brief")
        brief = brief_row.data
        if "branding" not in brief.get("agents_to_run", []):
            return AgentOutcome(True, None, "branding not needed for this lead")
        if not lead.pipeline_state.get("contact_id"):
            return stop(lead, NotUsefulReason.NO_CONTACT, "no contact route: branding skipped")
        verdict = await PolicyEngine(s).evaluate_drafting(lead)
        if not verdict.allowed:
            return AgentOutcome(False, None, f"policy: {verdict.failures[0].reason}")
        business = await s.get(Business, lead.business_id)
        assert business is not None

        url = brief.get("existing_website") or (
            f"https://{business.domain}" if business.domain else None
        )
        own = await self._site_brand(ctx, lead, business, url) if url else None
        competitors = await self._competitors(ctx, lead, business, brief)
        profile = await self._save_profile(ctx, business, brief, own, competitors)

        found = (
            f"{len(profile.colors)} colours, {len(profile.fonts)} fonts, "
            f"logo {'found' if profile.logo_path else 'not found'}"
            if own
            else "no website — brand built from brief"
        )
        concepts = await self._logo_concepts(ctx, lead, profile)
        flagged = sum(1 for c in concepts if (c.similarity or {}).get("too_similar"))
        output = {
            "brand_profile_id": str(profile.id),
            "colors": [c["hex"] for c in profile.colors],
            "fonts": [f["family"] for f in profile.fonts],
            "logo_path": profile.logo_path,
            "competitors": [c["domain"] for c in competitors],
            "logo_concepts": [str(c.id) for c in concepts],
        }
        reason = (
            f"brand extracted: {found}; {len(competitors)} competitor styles; "
            f"{len(concepts)} logo concepts"
            + (f" ({flagged} too similar to a competitor)" if flagged else "")
        )
        if not concepts:
            return AgentOutcome(True, None, reason + " — logo generation failed", output=output)
        return AgentOutcome(True, LeadStatus.BRANDED, reason, output=output, paid=True)

    # ── logo concepts ────────────────────────────────────────────────────

    async def _logo_concepts(
        self, ctx: AgentContext, lead: Lead, profile: BrandProfile
    ) -> list[LogoConcept]:
        text = logo_text(profile.brand_name or "")
        if not text:
            return []
        language = lead.language or "en"
        colours = [c["hex"] for c in profile.colors if c.get("role") != "neutral"][:3]
        fonts = [f["family"] for f in profile.fonts][:2]
        avoid = sorted({c for comp in profile.competitor_styles for c in comp.get("colors", [])})[
            :6
        ]
        industry = profile.industry or "local business"
        references = await self._reference_logos(ctx, profile)
        # Designed in code when the free LLM quota is used up, or for the free asset backfill.
        in_house = studio.specs(text, industry=f"{industry} {profile.brand_name or ''}", colours=colours,
                                seed=lead.id.hex, language=language)  # fmt: skip
        jobs = [
            (
                variant,
                style,
                LogoPrompt.task(
                    text=text,
                    language=language,
                    industry=industry,
                    style=style,
                    style_desc=style_desc,
                    colours=colours,
                    fonts=fonts,
                    avoid_colours=avoid,
                ),
                {"text": text, "style": style, "colour": colours[0] if colours else "#1d4ed8"},
            )
            for variant, (style, style_desc) in enumerate(STYLES, start=1)
        ]
        free = bool(lead.pipeline_state.get(FREE_ASSETS))
        designer = ctx.adapters.designer
        if free and designer and not await quota.free_design_room(ctx.session, ctx.settings):
            designer = None  # today's design requests are kept for new leads
        # Two pieces of our own past brand work suited to the trade go with every request.
        trade = trade_of(text, industry)
        mood = typefaces.mood_of(trade.key)
        tagline = trade.label if language == "en" else ""  # the trade label is English
        samples = design_library.references(
            ctx.settings.design_library_dir, "brand", lead.id.hex,
            categories=design_library.BRAND_FOR_MOOD[mood],
            tone="dark" if mood in ("sturdy", "refined") else "light",
        ) if designer else []  # fmt: skip
        # The slow part is the model writing each SVG, so all concepts are requested at once;
        # rendering and saving stay sequential on this session and one browser.
        asks = [
            self._spec(
                ctx,
                lead,
                designer,
                task=task,
                style=style,
                mock=mock,
                fallback=in_house[style],
                samples=samples,
            )
            for _, style, task, mock in jobs
        ]
        specs = await within_budget(asks, LOGO_PHASE_BUDGET_S)
        failures = [r for r in specs if isinstance(r, BaseException)]
        if (
            failures
            and len(failures) == len(specs)
            and not all(isinstance(f, TimeoutError) for f in failures)
        ):
            raise failures[0]
        made: list[LogoConcept] = []
        async with self._browser_factory() as browser:
            for (variant, style, task, _), result in zip(jobs, specs, strict=True):
                if isinstance(result, BaseException):
                    logger.info("logo %s skipped: %s", style, result)
                    continue
                spec, svg, attempts = result
                if spec is None or svg is None:
                    continue
                made.append(
                    await self._save_concept(
                        ctx, lead, browser, variant=variant, style=style, task=task, text=text,
                        language=language, references=references, spec=spec, svg=svg,
                        attempts=attempts, tagline=tagline,
                    )
                )  # fmt: skip
        return made

    async def _spec(
        self, ctx: AgentContext, lead: Lead, designer: Any, *, task: str, style: str,
        mock: dict[str, Any], fallback: studio.StudioSpec, samples: list[bytes] | None = None,
    ) -> tuple[LogoSpec | None, str | None, int]:  # fmt: skip
        """Ask the design models (DESIGN_PROVIDER_ORDER) for one concept, then the LLM, each
        with one repair attempt; the in-house design stands in when there is no budget or quota
        left or the answers are unusable. Own session: concurrent."""
        free = bool(lead.pipeline_state.get(FREE_ASSETS))
        models = [m for m in (designer, None if free else ctx.adapters.llm) if m]
        attempts = 0
        for model in models:
            # Only the design models see the reference images (the text fallback reads none).
            images = (samples or []) if model is designer else []
            result = await self._ask(
                ctx, lead, model, task=task, style=style, mock=mock, images=images
            )
            attempts += result[2]
            if result[0] is not None and result[1] is not None:
                return result[0], result[1], attempts
        return fallback, sanitize_svg(fallback.svg), attempts

    async def _ask(
        self, ctx: AgentContext, lead: Lead, model: Any, *, task: str, style: str,
        mock: dict[str, Any], images: list[bytes] | None = None,
    ) -> tuple[LogoSpec | None, str | None, int]:  # fmt: skip
        spec: LogoSpec | None = None
        attempts = 0
        for attempts in (1, 2):
            try:
                async with session_scope() as own:
                    spec = await model.structured(
                        own,
                        LLMRequest(
                            agent=self.name,
                            task=task,
                            system=LogoPrompt.system(with_samples=bool(images)),
                            images=list(images or []),
                            kind="logo",
                            lead_id=lead.id,
                            max_output_tokens=6000,
                            mock_context=mock,
                        ),
                        LogoSpec,
                    )
                return spec, sanitize_svg(spec.svg), attempts
            except (LLMOutputError, SvgRejectedError) as exc:
                logger.info("logo %s attempt %d rejected: %s", style, attempts, exc)
            except (BudgetExceededError, AdapterUnavailableError, TransientAgentError) as exc:
                logger.info(
                    "logo %s: %s unavailable: %s", style, getattr(model, "name", "model"), exc
                )
                break
        return None, None, attempts

    async def _save_concept(
        self,
        ctx: AgentContext,
        lead: Lead,
        browser: GuardedBrowser,
        *,
        variant: int,
        style: str,
        task: str,
        text: str,
        language: str,
        references: dict[str, bytes],
        spec: LogoSpec,
        svg: str,
        attempts: int,
        tagline: str = "",
    ) -> LogoConcept:
        owner = lead.id.hex
        # Spelling is checked on the model's own <text>; then the wording is outlined from the
        # bundled typeface so the logo looks as designed on any computer.
        text_check = text_matches(svg, text)
        svg = outline_text(strip_background(svg))
        svg_path = ctx.adapters.storage.save_bytes(
            f"logos/{owner}/concept-{variant}.svg", svg.encode("utf-8")
        )
        png_paths: dict[int, str] = {}
        for size in LOGO_SIZES:
            png = await browser.render_png(render_page(svg, size), width=size, height=size // 2)
            png_paths[size] = ctx.adapters.storage.save_bytes(
                f"logos/{owner}/concept-{variant}-{size}.png", png
            )
        assets = await self._logo_set(
            ctx, browser, owner=owner, variant=variant, svg=svg, svg_path=svg_path,
            full_png=png_paths[LOGO_SIZES[0]], mark_raw=spec.mark_svg,
        )  # fmt: skip
        assets["board"] = await self._board(
            ctx, browser, owner=owner, variant=variant, svg=svg, spec=spec, name=text,
            tagline=tagline,
        )  # fmt: skip
        main_png = ctx.adapters.storage.read_bytes(png_paths[LOGO_SIZES[0]])
        sims = compare(main_png, references)
        nearest = sims[0] if sims else None
        values: dict[str, Any] = {
            "svg_path": svg_path,
            "png_path": png_paths[LOGO_SIZES[0]],
            "palette": spec.palette,
            "typography": {
                "family": spec.font_family,
                "weight": spec.font_weight,
                "concept_name": spec.concept_name,
                "style": style,
                "rationale": spec.rationale,
                "png_512": png_paths[512],
                "designer": "studio" if isinstance(spec, studio.StudioSpec) else "llm",
                "outlined": text_check != "paths" and text_matches(svg, text) == "paths",
            },
            "language": language,
            "text": text,
            "prompt": task,
            "similarity": {
                "checked_against": len(references),
                "nearest": nearest.against if nearest else None,
                "distance": nearest.distance if nearest else None,
                "colour_overlap": nearest.colour_overlap if nearest else None,
                "too_similar": bool(nearest and nearest.too_similar),
                "text_check": text_check,
            },
            "assets": assets,
            "attempts": attempts,
            "qa_status": "pending",
            "qa_report": {},
        }
        row = (
            await ctx.session.execute(
                select(LogoConcept).where(
                    LogoConcept.lead_id == lead.id, LogoConcept.variant == variant
                )
            )
        ).scalar_one_or_none()
        if row is None:
            row = LogoConcept(lead_id=lead.id, variant=variant, **values)
            ctx.session.add(row)
        else:
            for k, v in values.items():
                setattr(row, k, v)
        await ctx.session.flush()
        return row

    @staticmethod
    async def _board(
        ctx: AgentContext, browser: GuardedBrowser, *, owner: str, variant: int, svg: str,
        spec: LogoSpec, name: str, tagline: str,
    ) -> str | None:  # fmt: skip
        """The concept presented as a brand board (JPEG), as our designers present identities."""
        mark = ""
        if spec.mark_svg:
            try:
                mark = outline_text(sanitize_svg(spec.mark_svg))
            except SvgRejectedError:
                mark = ""
        # A mark drawn on its own tile is an app icon already: it is shown as it is, not reversed.
        mark_rev = mark if has_background(mark) else logo_sets.reversed_(mark) if mark else ""
        html = board.board_html(
            name=name, tagline=tagline, logo_svg=svg, logo_reversed=logo_sets.reversed_(svg),
            mark_svg=mark, mark_reversed=mark_rev,
            palette=list(spec.palette), font_family=spec.font_family,
            agency=ctx.settings.sender_business_name or "Clicksone",
        )  # fmt: skip
        try:
            png = await browser.render_png(html, width=board.W, height=board.H, transparent=False)
        except Exception as exc:
            logger.warning("brand board for concept %d not rendered: %s", variant, exc)
            return None
        with Image.open(io.BytesIO(png)) as im:
            buf = io.BytesIO()
            im.convert("RGB").save(buf, "JPEG", quality=90, optimize=True, progressive=True)
        return ctx.adapters.storage.save_bytes(
            f"logos/{owner}/concept-{variant}-board.jpg", buf.getvalue()
        )

    @staticmethod
    async def _logo_set(
        ctx: AgentContext,
        browser: GuardedBrowser,
        *,
        owner: str,
        variant: int,
        svg: str,
        svg_path: str,
        full_png: str,
        mark_raw: str | None,
    ) -> dict[str, Any]:
        """Colour / reversed / mono versions, the square mark in app-icon sizes, and an
        animated SVG — all derived in code from the sanitised concept."""
        store = ctx.adapters.storage
        base = f"logos/{owner}/concept-{variant}"
        out: dict[str, Any] = {
            "set": {"full": {"svg": svg_path, "png": full_png}},
            "mark": {},
        }
        for name, code in (("reversed", logo_sets.reversed_(svg)), ("mono", logo_sets.mono(svg))):
            png = await browser.render_png(logo_sets.wide_page(code, 1024), width=1024, height=512)
            out["set"][name] = {
                "svg": store.save_bytes(f"{base}-{name}.svg", code.encode("utf-8")),
                "png": store.save_bytes(f"{base}-{name}-1024.png", png),
            }
        uid = f"{owner[:8]}{variant}"
        out["animated"] = store.save_bytes(
            f"{base}-animated.svg", logo_sets.animated(svg, uid).encode("utf-8")
        )
        mark: str | None = None
        if mark_raw:
            try:
                mark = outline_text(sanitize_svg(mark_raw))
            except SvgRejectedError as exc:
                logger.info("mark for concept %d rejected: %s", variant, exc)
        if mark is None:
            return out
        versions = (
            ("full", mark, MARK_SIZES),
            ("reversed", logo_sets.reversed_(mark), MARK_SIZES[:1]),
            ("mono", logo_sets.mono(mark), MARK_SIZES[:1]),
        )
        for name, code, sizes in versions:
            pngs: dict[str, str] = {}
            for size in sizes:
                png = await browser.render_png(
                    logo_sets.square_page(code, size), width=size, height=size
                )
                pngs[str(size)] = store.save_bytes(f"{base}-mark-{name}-{size}.png", png)
            out["mark"][name] = {
                "svg": store.save_bytes(f"{base}-mark-{name}.svg", code.encode("utf-8")),
                "png": pngs,
            }
        out["mark_animated"] = store.save_bytes(
            f"{base}-mark-animated.svg", logo_sets.animated(mark, f"{uid}m").encode("utf-8")
        )
        return out

    async def _reference_logos(self, ctx: AgentContext, profile: BrandProfile) -> dict[str, bytes]:
        """Competitor logos as PNG bytes (SVG ones are rendered first) for the similarity check."""
        refs: dict[str, bytes] = {}
        svgs: dict[str, str] = {}
        for path in profile.competitor_logos:
            try:
                data = ctx.adapters.storage.read_bytes(path)
            except (OSError, ValueError):
                continue
            if path.endswith(".svg"):
                try:
                    svgs[path] = sanitize_svg(data.decode("utf-8", errors="replace"))
                except SvgRejectedError:
                    continue
            else:
                refs[path] = data
        if svgs:
            async with self._browser_factory() as browser:
                for path, svg in svgs.items():
                    refs[path] = await browser.render_png(
                        render_page(svg, 512), width=512, height=256
                    )
        return refs

    # ── own site ─────────────────────────────────────────────────────────

    async def _site_brand(
        self, ctx: AgentContext, lead: Lead, business: Business, url: str
    ) -> SiteBrand | None:
        try:
            page = await ctx.adapters.fetcher.get(url)
        except RobotsDisallowedError:
            logger.info("branding: robots.txt disallows %s", url)
            return None
        except FetchError as exc:
            logger.info("branding: %s unreachable: %s", url, exc)
            return None
        if not page.ok:
            return None
        page_ev = await evidence.capture(
            ctx.session,
            ctx.adapters.storage,
            kind=EvidenceKind.PAGE,
            lead_id=lead.id,
            business_id=business.id,
            url=page.final_url,
            content=page.content,
            file_ext="html",
            data={"status": page.status_code, "purpose": "brand_extraction"},
        )
        first = extract(page.text, page.final_url, [])
        css, css_ev = await self._stylesheets(ctx, lead, business, first.stylesheets)
        extraction = extract(page.text, page.final_url, css) if css else first
        site = SiteBrand(page.final_url, extraction, str(page_ev.id), stylesheet_evidence=css_ev)
        site.logo = await self._download_logo(
            ctx, lead, business, extraction, page.final_url, purpose="own_logo"
        )
        return site

    async def _stylesheets(
        self, ctx: AgentContext, lead: Lead, business: Business, urls: list[str]
    ) -> tuple[list[tuple[str, str]], dict[str, str]]:
        css: list[tuple[str, str]] = []
        ev: dict[str, str] = {}
        for css_url in urls:
            try:
                res = await ctx.adapters.fetcher.get(css_url)
            except FetchError:
                continue
            if not res.ok or "html" in res.headers.get("content-type", ""):
                continue
            row = await evidence.capture(
                ctx.session,
                ctx.adapters.storage,
                kind=EvidenceKind.PAGE,
                lead_id=lead.id,
                business_id=business.id,
                url=res.final_url,
                content=res.content,
                file_ext="css",
                data={"purpose": "brand_stylesheet"},
            )
            css.append((res.final_url, res.text))
            ev[res.final_url] = str(row.id)
        return css, ev

    async def _download_logo(
        self,
        ctx: AgentContext,
        lead: Lead,
        business: Business,
        extraction: BrandExtraction,
        page_url: str,
        *,
        purpose: str,
    ) -> LogoAsset | None:
        for cand in extraction.logo_candidates:
            if cand.get("svg"):  # inline SVG in the page markup
                content, fmt, src = cand["svg"].encode("utf-8"), "svg", page_url
            else:
                try:
                    res = await ctx.adapters.fetcher.get(cand["url"])
                except FetchError:
                    continue
                if not res.ok:
                    continue
                content, src = res.content, res.final_url
                fmt = logo_format(content) or ""
                if not fmt:
                    continue
            if fmt == "svg" and logo_format(content) != "svg":
                continue
            row = await evidence.capture(
                ctx.session,
                ctx.adapters.storage,
                kind=EvidenceKind.PAGE,
                lead_id=lead.id,
                business_id=business.id,
                url=src,
                content=content,
                file_ext=fmt,
                data={"purpose": purpose, "asset": "logo", "how": cand["how"]},
            )
            assert row.file_path is not None
            return LogoAsset(row.file_path, str(row.id), cand.get("url"), cand["how"], fmt)
        return None

    # ── competitors ──────────────────────────────────────────────────────

    async def _competitors(
        self, ctx: AgentContext, lead: Lead, business: Business, brief: dict[str, Any]
    ) -> list[dict[str, Any]]:
        audit = (
            await ctx.session.execute(select(Audit).where(Audit.lead_id == lead.id))
        ).scalar_one_or_none()
        domains = [c["domain"] for c in (audit.competitor_comparison if audit else [])]
        # The free backfill spends no search credits on competitor research.
        if not domains and not lead.pipeline_state.get(FREE_ASSETS):
            domains = await competitor_domains(
                ctx.session, ctx.adapters.search, business, brief, agent=self.name
            )
        out: list[dict[str, Any]] = []
        for domain in domains:
            try:
                page = await ctx.adapters.fetcher.get(f"https://{domain}/")
            except FetchError:
                continue
            if not page.ok:
                continue
            ext = extract(page.text, page.final_url, [])
            logo = await self._download_logo(
                ctx, lead, business, ext, page.final_url, purpose="competitor_logo"
            )
            out.append(
                {
                    "domain": domain,
                    "url": page.final_url,
                    "colors": [c["hex"] for c in ext.colors[:3]],
                    "fonts": [f["family"] for f in ext.fonts[:2]],
                    "logo_path": logo.path if logo else None,
                    "logo_evidence_id": logo.evidence_id if logo else None,
                }
            )
            if len(out) >= COMPETITOR_LIMIT:
                break
        return out

    # ── persistence ──────────────────────────────────────────────────────

    async def _save_profile(
        self,
        ctx: AgentContext,
        business: Business,
        brief: dict[str, Any],
        own: SiteBrand | None,
        competitors: list[dict[str, Any]],
    ) -> BrandProfile:
        sources: list[dict[str, Any]] = []
        colors: list[dict[str, Any]] = []
        fonts: list[dict[str, Any]] = []
        social: list[dict[str, str]] = []
        brand_name = business.name
        if own:
            ex = own.extraction
            ev_for = {**own.stylesheet_evidence}

            def evidence_of(source: str) -> str:
                return ev_for.get(source, own.page_evidence_id)

            for i, c in enumerate(ex.colors):
                colors.append({"hex": c["hex"], "role": ROLES[i], "weight": c["weight"]})
                sources.append(
                    {
                        "field": "color",
                        "value": c["hex"],
                        "source": c["sources"][0] if c["sources"] else own.url,
                        "evidence_id": evidence_of(c["sources"][0] if c["sources"] else ""),
                    }
                )
            colors += [{"hex": n, "role": "neutral", "weight": 0} for n in ex.neutrals]
            for f in ex.fonts:
                fonts.append({"family": f["family"], "role": f["role"]})
                sources.append(
                    {
                        "field": "font",
                        "value": f["family"],
                        "source": f["source"],
                        "evidence_id": evidence_of(f["source"]),
                    }
                )
            if own.logo:
                sources.append(
                    {
                        "field": "logo",
                        "value": own.logo.path,
                        "source": own.logo.url or own.url,
                        "how": own.logo.how,
                        "evidence_id": own.logo.evidence_id,
                    }
                )
            social = ex.social_profiles
            if ex.brand_name:
                sources.append(
                    {
                        "field": "brand_name_on_site",
                        "value": ex.brand_name,
                        "source": own.url,
                        "evidence_id": own.page_evidence_id,
                    }
                )

        values: dict[str, Any] = {
            # The registered/known business name is authoritative; the site's wording is kept
            # in `sources` for the logo text decision.
            "brand_name": brand_name,
            "colors": colors,
            "fonts": fonts,
            "logo_path": own.logo.path if own and own.logo else None,
            "logo_evidence_id": uuid.UUID(own.logo.evidence_id) if own and own.logo else None,
            "industry": business.industry or brief.get("business_type"),
            "competitor_styles": competitors,
            "competitor_logos": [c["logo_path"] for c in competitors if c["logo_path"]],
            "social_profiles": social,
            "sources": sources,
        }
        profile = (
            await ctx.session.execute(
                select(BrandProfile).where(BrandProfile.business_id == business.id)
            )
        ).scalar_one_or_none()
        if profile is None:
            profile = BrandProfile(business_id=business.id, **values)
            ctx.session.add(profile)
        else:
            for k, v in values.items():
                setattr(profile, k, v)
        await ctx.session.flush()
        return profile


register(BrandingAgent())
