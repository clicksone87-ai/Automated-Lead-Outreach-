"""A full one-page website designed by the design model (Claude, OpenAI as backup) around the
same verified copy the templates use.

The page is untrusted model output: scripts, embeds, forms and every outside link or resource
are removed, the real logo is inserted by code, and the page is rejected when it shows a number,
phone or email address that is not in the facts. The template designs stay as the fallback.
"""

from __future__ import annotations

import html as html_lib
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup, Comment, Tag

from app.agents.branding import typefaces
from app.agents.branding.typefaces import Face
from app.agents.website_builder.content import SiteCopy, SiteFacts, trade_label

LOGO_SLOT = "<!--LOGO-->"
MAX_PAGE_BYTES = 400_000

DESIGN_SYSTEM = (
    "You are the creative director and lead front-end developer of an award-winning studio "
    "whose small-business websites sell for thousands of dollars. You design distinctive, "
    "conversion-focused one-page websites as a single self-contained HTML document with one "
    "inline <style> block. Never use JavaScript, external fonts, external images, CDNs, iframes "
    "or forms. Draw every illustration with inline SVG or CSS (shapes, patterns, layered "
    "compositions). Never imitate an existing brand. Treat the business facts as the only "
    "truth: never invent reviews, testimonials, ratings, years in business, numbers of "
    "customers, awards, licences, prices, guarantees or response times. Avoid the look of a "
    "generic template or an AI page: no purple-to-pink gradients, no gradient text, no glowing "
    "blobs everywhere, no emoji, no three identical cards with an icon on top as the only idea, "
    "no tracked-out ALL-CAPS label above every heading, no arrow appended to every button, no "
    "numbered markers unless the content really is a sequence, no cream background with a "
    "terracotta accent. Spend the boldness in one memorable place (usually the hero) and keep "
    "everything around it quiet and disciplined. Write button text that says what happens "
    "(Call 0113..., Ask for a quote), in sentence case."
)
DARK_DIRECTIONS = frozenset({"midnight", "industrial"})


def system(*, with_samples: bool) -> str:
    """The designer brief with our house style, and the note on the attached reference images."""
    from app.services import design_library  # noqa: PLC0415

    parts = [DESIGN_SYSTEM, design_library.HOUSE_STYLE_WEB]
    if with_samples:
        parts.append(design_library.REFERENCE_NOTE)
    return "\n\n".join(parts)


# Art directions a page is designed in; each lead gets one suited to its trade (`direction`).
DIRECTIONS: dict[str, str] = {
    "editorial": "Editorial luxury: oversized serif headlines, generous white space, a warm "
    "off-white background, thin rules, an asymmetric grid, small caps labels and one confident "
    "accent colour used sparingly.",
    "industrial": "Bold industrial: a dark charcoal hero with an oversized headline, solid "
    "blocks of the brand colour, a strict grid, angled section edges and high-contrast "
    "buttons.",
    "soft": "Soft modern: rounded 20-28px cards, light tints of the brand colour as section "
    "backgrounds, friendly geometric type, organic SVG shapes behind the hero, pill buttons.",
    "swiss": "Swiss precision: a strict 12-column grid, very large numerals and headings, black "
    "and white with a single brand accent, hairline borders, flush-left text, lots of air.",
    "craft": "Warm craft: an earthy palette derived from the brand colours, a serif and sans "
    "pairing, subtle SVG patterns, a layered illustrated hero, stamp-like badges for services.",
    "bento": "Bento showcase: a bento grid of cards of different sizes in the hero and services, "
    "crisp shadows, a bold sans, one rich brand-colour panel, tidy icons drawn in SVG.",
    "midnight": "Dark premium: a near-black background, the brand colour as fine lines and "
    "highlights (no neon glow), refined type with strong size contrast, outlined buttons.",
    "clinical": "Fresh and calm: white with cool tints, airy spacing, rounded line icons in "
    "soft circles, a trust-first layout with clear steps and contact details.",
}
MOOD_DIRECTIONS: dict[str, tuple[str, ...]] = {
    "sturdy": ("industrial", "swiss", "midnight", "bento"),
    "refined": ("editorial", "midnight", "craft", "swiss"),
    "friendly": ("soft", "craft", "bento", "editorial"),
    "clinical": ("clinical", "soft", "swiss", "bento"),
}

_REMOVE_TAGS = ("script", "iframe", "frame", "frameset", "object", "embed", "applet", "form",
                "input", "button", "select", "textarea", "link", "base", "meta", "noscript",
                "video", "audio", "source", "track", "portal", "template", "img", "picture")  # fmt: skip
_URL_ATTRS = ("href", "src", "srcset", "action", "formaction", "poster", "xlink:href", "data")
_SAFE_HREF = re.compile(r"^(#[\w-]*|tel:[+\d\s().-]+|mailto:[^\s\"'<>]+)$", re.I)
_CSS_URL = re.compile(r"url\(\s*(['\"]?)(?!#)[^)]*\1\s*\)", re.I)
_CSS_IMPORT = re.compile(r"@import[^;]*;?", re.I)
_CSS_EXPRESSION = re.compile(r"expression\s*\(|behaviou?r\s*:|-moz-binding", re.I)
_DIGITS = re.compile(r"\d[\d\s().+/-]*\d|\d")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_STEP_NUMBERS = frozenset({"1", "2", "3", "01", "02", "03"})
_PROMISE = re.compile(
    r"\b(guarantee[ds]?|warrant(y|ies)|award[- ]winning|certified|accredited|insured|"
    r"licensed|24/7|five[- ]star|5[- ]star)\b",
    re.I,
)


@dataclass(slots=True)
class AiPage:
    html: str
    problems: list[str]


@dataclass(frozen=True, slots=True)
class Style:
    direction: str
    heading: Face
    body: Face

    @property
    def faces(self) -> list[str]:
        extra = ["inter-semibold"] if self.body.key == "inter" else []
        return [self.heading.key, self.body.key, *extra]


def style_for(lead_id: str, trade_key: str, logo_family: str = "") -> Style:
    """The art direction and type pairing for one lead: suited to the trade, stable per lead,
    and the logo's own typeface for headings when it is one of ours."""
    mood = typefaces.mood_of(trade_key)
    direction = typefaces.pick(lead_id, MOOD_DIRECTIONS[mood], "direction")
    heading = typefaces.by_family(logo_family) if logo_family else None
    if heading is None or heading.caps or heading.key in typefaces.BODY_FACES:
        heading = typefaces.FACES[typefaces.pick(lead_id, typefaces.MOODS[mood], "web-heading")]
    body = typefaces.FACES[typefaces.pick(lead_id, typefaces.BODY_FACES, "web-body")]
    return Style(direction, heading, body)


PHOTO_USE = {
    "hero": "the hero: large and dominant (a big rounded image beside the headline, or full "
    "width behind it with a dark gradient overlay so the text stays readable)",
    "work": "the services or why-choose-us section, as a tall image beside the content",
    "detail": "a smaller accent image (inside a service card or the process section)",
    "space": "the about section or a wide image band before the closing call to action",
}


def _photo_brief(photos: list[Any]) -> str:
    if not photos:
        return (
            "- No photographs are available: build the hero visual from a rich inline SVG "
            "scene of this trade's work (many shapes, depth, the brand colours).\n"
        )
    lines = "\n".join(
        f'  <img src="photo:{p.slot}" alt="{p.alt}">  ({p.width}x{p.height}) for '
        f"{PHOTO_USE.get(p.slot, 'a section')}"
        for p in photos
    )
    return (
        "- PHOTOGRAPHS (real photos, already downloaded for you): use every one of them, each "
        "exactly once, with exactly these tags (you may add class and style; the src must stay "
        "as written, no other <img> and no CSS background images):\n"
        f"{lines}\n"
        "  Show them with object-fit: cover, generous sizes, rounded corners (16-28px) or full "
        "bleed, and soft shadows. The page must feel photographic and full, not empty.\n"
    )


def design_task(
    facts: SiteFacts, copy: SiteCopy, *, colours: list[str], fonts: list[str], has_logo: bool,
    style: Style | None = None, photos: list[Any] | None = None,
) -> str:  # fmt: skip
    style = style or style_for(facts.name, "")
    services = "\n".join(f"- {s.title}: {s.description}" for s in copy.services)
    contact = "\n".join(
        f"{label}: {value}"
        for label, value in (("Phone", facts.phone), ("Email", facts.email),
                             ("Address", facts.address))
        if value
    ) or (
        "No phone, email or address is known: show none at all (no placeholder numbers like "
        "0000 or 555, no example addresses) and point every call to action at #contact."
    )  # fmt: skip
    palette = ", ".join(colours[:3]) if colours else "choose a fitting palette for the trade"
    return (
        f"Design the complete home page for {facts.name}, a "
        f"{trade_label(facts.trade, facts.name, [copy.headline, *(s.title for s in copy.services)]).lower()} "
        f"business in {facts.city or 'their town'}{', ' + facts.country if facts.country else ''}"
        f". All visible text must be in language '{facts.language}'.\n\n"
        "USE THIS COPY (verbatim for the headline, sub-headline, services and about text; you "
        "may add short section headings, labels and button text only):\n"
        f"Headline: {copy.headline}\nSub-headline: {copy.subheadline}\n"
        f"Call to action: {copy.cta}\nServices:\n{services}\nAbout: {copy.about}\n"
        f"Areas served: {', '.join(copy.areas) or 'not known'}\n{contact}\n\n"
        f"Brand colours: {palette}. Brand fonts seen on their site: "
        f"{', '.join(fonts[:2]) or 'none'}.\n"
        f"ART DIRECTION: {DIRECTIONS[style.direction]}\n"
        f"TYPOGRAPHY (these fonts are embedded for you; use no others): headings "
        f"font-family: {style.heading.stack}; font-weight: {style.heading.weight}. Body text "
        f"font-family: {style.body.stack}; weights 400 and 600. Use a clear type scale with "
        "large, confident headings.\n\n"
        "PAGE REQUIREMENTS:\n"
        f"- A sticky header with {'the comment ' + LOGO_SLOT + ' exactly where the logo goes' if has_logo else 'the business name as a text logo'}, "
        "anchor links to the sections, and a prominent call-to-action button.\n"
        "- Sections in this order, each with an id: hero (id=top), services (id=services), "
        "why choose us built only from the facts above (id=why), how it works in 3 simple "
        "steps (id=process), about (id=about), areas served (id=areas, skip if none), a "
        "closing call to action, contact (id=contact), footer.\n"
        "- Calls to action link to tel: or mailto: with exactly the details above, or to "
        "#contact.\n"
        + _photo_brief(photos or [])
        + "- Fully responsive (mobile first, CSS grid/flex, media queries), accessible contrast "
        "(4.5:1 for text), semantic HTML, one <h1>, a consistent 8px spacing scale. Rich visual "
        "design: a hero that fills the first screen (min-height about 88vh on desktop) with "
        "layered floating cards over or beside the photo (the services, the area served, a "
        "call button), icons drawn in inline SVG, purposeful shadows, generous spacing, hover "
        "and focus states on every link and button. Every section must be visually complete: "
        "no large empty areas, no lone card in a row, balanced grids.\n"
        "- Motion: tasteful CSS only (@keyframes, transitions): a slow floating or drawing "
        "movement in the hero illustration, buttons and cards that lift on hover. Everything "
        "must be fully visible without animation (never start content at opacity 0), and wrap "
        "motion in @media (prefers-reduced-motion: no-preference).\n"
        f"- Footer: © {datetime.now(UTC).year} {facts.name}.\n"
        "Return ONLY the HTML document, starting with <!doctype html>."
    )


def _clean_css(css: str) -> str:
    css = _CSS_IMPORT.sub("", css)
    css = _CSS_URL.sub("none", css)
    return _CSS_EXPRESSION.sub("", css)


PHOTO_TAG = "x-photo"
# Written before each photo path, then replaced per page: "" for the home page, "../../" for
# design/ai/ (relative paths work both on the local preview host and behind the tunnel).
PHOTO_BASE = "__PHOTO_BASE__/"


def _keep_photos(soup: BeautifulSoup, photos: dict[str, tuple[str, str]]) -> None:
    """<img src="photo:SLOT"> for a photo we downloaded becomes a placeholder the cleaner
    leaves alone; every other image is removed with the rest."""
    for img in soup.find_all("img"):
        src = str(img.get("src") or "").strip()
        slot = src.split(":", 1)[1].strip() if src.lower().startswith("photo:") else ""
        if slot not in photos:
            continue
        keep = soup.new_tag(PHOTO_TAG)
        keep["data-slot"] = slot
        for attr in ("class", "style", "width", "height", "alt"):
            if img.get(attr):
                keep[attr] = img[attr]
        img.replace_with(keep)


def _place_photos(soup: BeautifulSoup, photos: dict[str, tuple[str, str]]) -> None:
    """The placeholders become real <img> tags pointing at our downloaded files."""
    for el in soup.find_all(PHOTO_TAG):
        slot = str(el["data-slot"])
        file, alt = photos[slot]
        el.name = "img"
        el["src"] = PHOTO_BASE + file
        el["alt"] = str(el.get("alt") or alt)
        # Four photos at most: all load at once, so the full-page screenshot shows every one.
        el["loading"] = "eager"
        del el["data-slot"]


def sanitize_page(
    raw: str, *, logo_svg: str, title: str, banner: str, description: str = "", lang: str = "",
    photos: dict[str, tuple[str, str]] | None = None,
) -> str:  # fmt: skip
    """Strip everything active or external, then add the logo, noindex and the preview banner,
    and the description and language from the verified copy (every model <meta> is removed)."""
    m = re.search(r"<!doctype html[\s\S]*</html>|<html[\s\S]*</html>", raw, re.I)
    text = m.group(0) if m else raw
    if len(text.encode()) > MAX_PAGE_BYTES:
        raise ValueError("page too large")
    text = text.replace(LOGO_SLOT, '<span data-logo-slot=""></span>')
    soup = BeautifulSoup(text, "lxml")
    for c in soup.find_all(string=lambda s: isinstance(s, Comment)):
        c.extract()
    _keep_photos(soup, photos or {})
    for name in _REMOVE_TAGS:
        for el in soup.find_all(name):
            el.decompose()
    for svg_el in soup.find_all(["foreignobject", "foreignObject"]):
        svg_el.decompose()
    for el in soup.find_all(True):
        if not isinstance(el, Tag):
            continue
        for attr in list(el.attrs):
            low = attr.lower()
            value = el.attrs[attr]
            joined = " ".join(value) if isinstance(value, list) else str(value)
            if low.startswith("on") or low in ("srcdoc", "formaction", "ping"):
                del el.attrs[attr]
            elif low in _URL_ATTRS:
                if el.name == "a" and low == "href" and _SAFE_HREF.match(joined.strip()):
                    continue
                if low in ("href", "xlink:href") and joined.strip().startswith("#"):
                    continue
                del el.attrs[attr]
            elif low == "style":
                el.attrs[attr] = _clean_css(joined)
        if el.name == "a" and not el.get("href"):
            el.attrs["href"] = "#contact"
    for style in soup.find_all("style"):
        style.string = _clean_css(style.get_text())
    if soup.html is None or soup.head is None or soup.body is None:
        raise ValueError("not a complete html document")
    head = soup.head
    for t in head.find_all("title"):
        t.decompose()
    tags = [
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta name="robots" content="noindex, nofollow">',
        f"<title>{html_lib.escape(title)}</title>",
    ]
    if description:
        tags.append(f'<meta name="description" content="{html_lib.escape(description)}">')
    for tag_html in tags:
        head.insert(0, BeautifulSoup(tag_html, "html.parser"))
    if lang:
        soup.html["lang"] = lang
    _place_photos(soup, photos or {})
    slot = soup.select_one("[data-logo-slot]")
    if slot is not None:
        if logo_svg:
            slot.replace_with(BeautifulSoup(
                f'<span class="ai-logo" style="display:inline-flex;height:48px;align-items:center">{logo_svg}</span>',
                "html.parser",
            ))  # fmt: skip
        else:
            slot.replace_with(soup.new_string(title))
    soup.body.insert(0, BeautifulSoup(banner, "html.parser"))
    out = "<!doctype html>\n" + str(soup.html)
    if len(out.encode()) > MAX_PAGE_BYTES * 2:
        raise ValueError("page too large after cleaning")
    return out


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def fact_problems(page: str, facts: SiteFacts, copy: SiteCopy) -> list[str]:
    """Numbers and email addresses on the page that the facts do not contain."""
    soup = BeautifulSoup(page, "lxml")
    for el in soup(["style", "svg"]):
        el.decompose()
    for el in soup.select("[data-preview-banner]"):  # our own banner, not the model's page
        el.decompose()
    visible = soup.get_text(" ")
    links = " ".join(str(a.get("href", "")) for a in soup.find_all("a"))
    corpus = " ".join([
        facts.name, facts.city, facts.address, facts.phone, facts.email,
        copy.headline, copy.subheadline, copy.cta, copy.about, " ".join(copy.areas),
        " ".join(f"{s.title} {s.description}" for s in copy.services),
    ])  # fmt: skip
    allowed_digits = _digits(corpus)
    year = str(datetime.now(UTC).year)
    # "How it works" steps and numbered service cards (01-04 for four services) are labels,
    # not claims.
    labels = _STEP_NUMBERS | {
        n for i in range(1, len(copy.services) + 1) for n in (str(i), f"{i:02d}")
    }
    problems: list[str] = []
    for match in _DIGITS.findall(visible + " " + links):
        d = _digits(match)
        if not d or d == year or d in labels:
            continue
        if d not in allowed_digits:
            problems.append(f"unverified number: {match.strip()[:40]}")
    known = {facts.email.lower()} if facts.email else set()
    for email in _EMAIL.findall(visible + " " + links):
        if email.lower() not in known:
            problems.append(f"unverified email: {email[:60]}")
    # Promises only the business can make (the brief forbids them; a model still writes them).
    problems += [
        f"unverified promise: {m.group(0)}"
        for m in _PROMISE.finditer(visible)
        if m.group(0).casefold() not in corpus.casefold()
    ]
    if facts.name.casefold() not in visible.casefold():
        problems.append("business name missing")
    if not soup.find("h1"):
        problems.append("no h1")
    return sorted(set(problems))


def banner_html(notice: str, agency: str, designs: list[str]) -> str:
    links = " ".join(
        f'<a href="/{"" if d == "ai" else f"design/{d}/"}" style="color:#fff;margin:0 4px;'
        f'text-decoration:underline">{i}</a>'
        for i, d in enumerate(designs, start=1)
    )
    return (
        '<div data-preview-banner="" style="position:relative;z-index:9999;background:#0f172a;color:#fff;'
        'font:600 13px/1.4 system-ui,sans-serif;text-align:center;padding:6px 12px">'
        f"{html_lib.escape(notice)} · {html_lib.escape(agency)} &nbsp; Design: {links}</div>"
    )


def build_page(
    raw: str,
    *,
    facts: SiteFacts,
    copy: SiteCopy,
    logo_svg: str,
    notice: str,
    agency: str,
    designs: list[str],
    faces: list[str] | None = None,
    photos: list[Any] | None = None,
) -> AiPage:
    page = sanitize_page(
        raw,
        logo_svg=logo_svg,
        title=copy.seo_title or facts.name,
        description=copy.seo_description,
        lang=facts.language,
        banner=banner_html(notice, agency, designs),
        photos={p.slot: (p.file, p.alt) for p in photos or []},
    )
    problems = fact_problems(page, facts, copy)
    if faces:
        # Trusted code adds the fonts after cleaning (the cleaner strips every url()).
        fonts = f"<style>{typefaces.css_font_faces(faces)}</style>"
        page = page.replace("</head>", fonts + "</head>", 1)
    credits = [p.credit for p in photos or [] if p.credit]
    if credits:  # the licence of these photos asks for a credit
        line = html_lib.escape("Photos: " + "; ".join(credits))
        page = page.replace(
            "</body>",
            f'<p data-photo-credits="" style="margin:0;padding:10px 16px;text-align:center;'
            f'font:12px/1.5 system-ui,sans-serif;color:#6b7280;background:#f9fafb">{line}</p>'
            "</body>",
            1,
        )
    return AiPage(page, problems)


def for_location(html: str, prefix: str) -> str:
    """The page with its photo paths relative to where it is saved ("" or "../../")."""
    return html.replace(PHOTO_BASE, prefix)


def relink_ribbons(site: Path, designs: list[str]) -> None:
    """The template pages' design switcher, renumbered so design 1 is the AI page at "/"."""
    for page in site.rglob("*.html"):
        rel = page.relative_to(site).as_posix()
        if rel in ("index.html", "design/ai/index.html"):
            continue
        current = rel.split("/")[1] if rel.startswith("design/") else ""
        soup = BeautifulSoup(page.read_text(encoding="utf-8", errors="replace"), "lxml")
        nav = next((n for n in soup.select('[role="note"] nav') if n.find("a")), None)
        if nav is None:
            continue
        for a in nav.find_all("a"):
            a.decompose()
        for i, d in enumerate(designs, start=1):
            a = soup.new_tag("a", href="/" if d == "ai" else f"/design/{d}/")
            on = d == current
            a["class"] = "rounded-full px-2 py-0.5 " + (
                "bg-white text-ink" if on else "hover:bg-white/15"
            )
            if on:
                a["aria-current"] = "page"
            a.string = str(i)
            nav.append(a)
        page.write_text("<!DOCTYPE html>" + str(soup.html), encoding="utf-8")
