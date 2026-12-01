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

from app.agents.website_builder.content import SiteCopy, SiteFacts, trade_label

LOGO_SLOT = "<!--LOGO-->"
MAX_PAGE_BYTES = 400_000

DESIGN_SYSTEM = (
    "You are an award-winning web designer and front-end developer. You design modern, "
    "distinctive, conversion-focused one-page websites for small local businesses as a single "
    "self-contained HTML document with one inline <style> block. Never use JavaScript, external "
    "fonts, external images, CDNs, iframes or forms. Draw any illustration with inline SVG or "
    "CSS (gradients, shapes, patterns). Never imitate an existing brand. Treat the business "
    "facts as the only truth: never invent reviews, testimonials, ratings, years in business, "
    "numbers of customers, awards, licences, prices, guarantees or response times."
)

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


@dataclass(slots=True)
class AiPage:
    html: str
    problems: list[str]


def design_task(
    facts: SiteFacts, copy: SiteCopy, *, colours: list[str], fonts: list[str], has_logo: bool
) -> str:
    services = "\n".join(f"- {s.title}: {s.description}" for s in copy.services)
    contact = "\n".join(
        f"{label}: {value}"
        for label, value in (("Phone", facts.phone), ("Email", facts.email),
                             ("Address", facts.address))
        if value
    ) or "No phone, email or address is known: point every call to action at #contact."  # fmt: skip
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
        f"{', '.join(fonts[:2]) or 'none'} (use a system font stack that matches the mood).\n\n"
        "PAGE REQUIREMENTS:\n"
        f"- A sticky header with {'the comment ' + LOGO_SLOT + ' exactly where the logo goes' if has_logo else 'the business name as a text logo'}, "
        "anchor links to the sections, and a prominent call-to-action button.\n"
        "- Sections in this order, each with an id: hero (id=top), services (id=services), "
        "why choose us built only from the facts above (id=why), how it works in 3 simple "
        "steps (id=process), about (id=about), areas served (id=areas, skip if none), a "
        "closing call to action, contact (id=contact), footer.\n"
        "- Calls to action link to tel: or mailto: with exactly the details above, or to "
        "#contact.\n"
        "- Fully responsive (mobile first, CSS grid/flex, media queries), accessible contrast, "
        "semantic HTML, one <h1>. Rich visual design: layered hero with an inline SVG or CSS "
        "illustration that fits the trade, cards, icons drawn in inline SVG, subtle shadows, "
        "generous spacing, hover states. Content must be visible without any animation.\n"
        f"- Footer: © {datetime.now(UTC).year} {facts.name}.\n"
        "Return ONLY the HTML document, starting with <!doctype html>."
    )


def _clean_css(css: str) -> str:
    css = _CSS_IMPORT.sub("", css)
    css = _CSS_URL.sub("none", css)
    return _CSS_EXPRESSION.sub("", css)


def sanitize_page(raw: str, *, logo_svg: str, title: str, banner: str) -> str:
    """Strip everything active or external, then add the logo, noindex and the preview banner."""
    m = re.search(r"<!doctype html[\s\S]*</html>|<html[\s\S]*</html>", raw, re.I)
    text = m.group(0) if m else raw
    if len(text.encode()) > MAX_PAGE_BYTES:
        raise ValueError("page too large")
    text = text.replace(LOGO_SLOT, '<span data-logo-slot=""></span>')
    soup = BeautifulSoup(text, "lxml")
    for c in soup.find_all(string=lambda s: isinstance(s, Comment)):
        c.extract()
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
    for tag_html in (
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta name="robots" content="noindex, nofollow">',
        f"<title>{html_lib.escape(title)}</title>",
    ):
        head.insert(0, BeautifulSoup(tag_html, "html.parser"))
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
    problems: list[str] = []
    for match in _DIGITS.findall(visible + " " + links):
        d = _digits(match)
        if not d or d == year or d in _STEP_NUMBERS:  # "how it works" steps and the © year
            continue
        if d not in allowed_digits:
            problems.append(f"unverified number: {match.strip()[:40]}")
    known = {facts.email.lower()} if facts.email else set()
    for email in _EMAIL.findall(visible + " " + links):
        if email.lower() not in known:
            problems.append(f"unverified email: {email[:60]}")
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
) -> AiPage:
    page = sanitize_page(
        raw,
        logo_svg=logo_svg,
        title=copy.seo_title or facts.name,
        banner=banner_html(notice, agency, designs),
    )
    return AiPage(page, fact_problems(page, facts, copy))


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


def describe(problems: list[str]) -> dict[str, Any]:
    return {"name": "ai_design_facts", "passed": not problems,
            "detail": "; ".join(problems[:5]) or "only verified facts"}  # fmt: skip
