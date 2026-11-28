"""Logo concepts designed in code, used when the free LLM quota is used up and for the free
asset backfill of manual-outreach leads, so every matched lead gets logos without waiting.

Three original concepts per lead (wordmark, monogram, trade symbol), in the lead's own brand
colours when the website had them. The lettering is drawn as vector outlines from bundled
open-licence fonts (Poppins and DM Serif Display, SIL OFL), so a logo looks the same on any
computer; names using other scripts fall back to <text> with a web-safe font.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from xml.sax.saxutils import escape

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

from app.agents.branding.logo_sets import luminance
from app.agents.branding.logos import SVG_NS, LogoSpec

FONT_DIR = Path(__file__).parent / "fonts"
FONTS = {
    "bold": ("Poppins-Bold.ttf", "Poppins, Arial, sans-serif", 700),
    "medium": ("Poppins-Medium.ttf", "Poppins, Arial, sans-serif", 500),
    "serif": ("DMSerifDisplay-Regular.ttf", "'DM Serif Display', Georgia, serif", 400),
}
INK = "#14213d"
WHITE = "#ffffff"
# (primary, accent): each primary reads well as text on white.
PALETTES = (
    ("#1d4ed8", "#f59e0b"),
    ("#0f766e", "#f97316"),
    ("#14532d", "#84cc16"),
    ("#9a3412", "#0ea5e9"),
    ("#334155", "#ef4444"),
    ("#6d28d9", "#14b8a6"),
    ("#0e7490", "#eab308"),
    ("#881337", "#d97706"),
)
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")

# Trade symbols on a 48x48 grid: original geometric drawings. {p} primary, {a} accent.
SYMBOLS: dict[str, str] = {
    "plumbing": '<path d="M24 6c-6 9-11 14.5-11 21a11 11 0 0 0 22 0c0-6.500-5-12-11-21z" fill="{p}"/>'
    '<path d="M19 28a5 5 0 0 0 5 6" fill="none" stroke="{w}" stroke-width="3" stroke-linecap="round"/>',
    "electrical": '<path d="M27 5 12 27h11l-3 16 16-23H25z" fill="{p}"/>',
    "garden": '<path d="M40 8C22 8 10 18 10 32c0 3 1 6 2 8 2-12 9-19 20-23-9 6-14 13-16 24 14 2 26-9 24-33z" fill="{p}"/>',
    "building": '<path d="M6 23 24 8l18 15" fill="none" stroke="{a}" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>'
    '<path d="M12 24h24v16H28V30h-8v10h-8z" fill="{p}"/>',
    "cleaning": '<path d="M22 6l4 11 11 4-11 4-4 11-4-11-11-4 11-4z" fill="{p}"/>'
    '<path d="M36 28l2 6 6 2-6 2-2 6-2-6-6-2 6-2z" fill="{a}"/>',
    "food": '<path d="M14 6v12a4 4 0 0 0 3 4v20h4V22a4 4 0 0 0 3-4V6h-2v11h-2V6h-2v11h-2V6z" fill="{p}"/>'
    '<path d="M33 6c-4 2-6 8-6 15 0 3 2 5 4 5v16h4V6z" fill="{a}"/>',
    "dental": '<path d="M15 8c4 0 6 2 9 2s5-2 9-2c6 0 8 6 7 12-1 5-3 7-4 13-1 5-2 9-5 9-4 0-3-12-7-12s-3 12-7 12c-3 0-4-4-5-9-1-6-3-8-4-13-1-6 1-12 7-12z" fill="{p}"/>',
    "beauty": '<circle cx="13" cy="35" r="6" fill="none" stroke="{p}" stroke-width="4"/>'
    '<circle cx="35" cy="35" r="6" fill="none" stroke="{p}" stroke-width="4"/>'
    '<path d="M17 31 34 7M31 31 14 7" fill="none" stroke="{p}" stroke-width="4" stroke-linecap="round"/>',
    "auto": '<path d="M8 27l4-11c1-3 3-4 6-4h12c3 0 5 1 6 4l4 11v12h-6v-4H14v4H8z" fill="{p}"/>'
    '<path d="M14 24l3-7h14l3 7z" fill="{w}"/><circle cx="15" cy="29" r="2.500" fill="{a}"/><circle cx="33" cy="29" r="2.500" fill="{a}"/>',
    "painting": '<rect x="8" y="8" width="28" height="12" rx="3" fill="{p}"/>'
    '<path d="M36 14h5v12H24v6" fill="none" stroke="{a}" stroke-width="3" stroke-linejoin="round"/>'
    '<rect x="21" y="31" width="6" height="12" rx="2" fill="{p}"/>',
    "security": '<path d="M24 5 40 11v12c0 10-7 17-16 20C15 40 8 33 8 23V11z" fill="{p}"/>'
    '<path d="M17 24l5 5 9-10" fill="none" stroke="{w}" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>',
    "moving": '<path d="M4 13h24v20H4z" fill="{p}"/><path d="M30 19h8l6 8v6H30z" fill="{a}"/>'
    '<circle cx="13" cy="35" r="5" fill="{p}"/><circle cx="36" cy="35" r="5" fill="{p}"/>',
    "heating": '<path d="M25 5c2 9 13 13 13 24a14 14 0 0 1-28 0c0-6 3-10 7-13 0 4 2 6 4 6 3-5 0-10 4-17z" fill="{p}"/>'
    '<path d="M24 26c3 4 6 6 6 10a6 6 0 0 1-12 0c0-4 4-6 6-10z" fill="{a}"/>',
    "health": '<circle cx="24" cy="24" r="19" fill="{p}"/><path d="M20 12h8v8h8v8h-8v8h-8v-8h-8v-8h8z" fill="{w}"/>',
    "education": '<path d="M24 9 45 18 24 27 3 18z" fill="{p}"/><path d="M12 24v9c4 4 8 5 12 5s8-1 12-5v-9l-12 5z" fill="{a}"/>',
    "generic": '<circle cx="19" cy="24" r="13" fill="{p}"/><circle cx="31" cy="24" r="13" fill="{a}" fill-opacity="0.850"/>',
}
# Words (several languages) that point to a trade, checked in the name first, then the industry.
TRADE_WORDS: tuple[tuple[str, str, str], ...] = (
    ("plumbing", "Plumbing", r"plumb|plomb|klempner|idraulic|fontaner|loodgiet|drain"),
    ("electrical", "Electrical", r"electr|elektr|électr|elettric|solar"),
    ("heating", "Heating", r"heat|boiler|hvac|chauffage|heizung|climat|air con"),
    ("garden", "Gardens", r"garden|landscap|lawn|tree|jardin|garten|tuin"),
    ("cleaning", "Cleaning", r"clean|nettoy|reinig|limpie|pulizi|hygien"),
    (
        "food",
        "Kitchen",
        r"restaurant|cafe|café|bistro|pizz|bakery|boulang|bar\b|kitchen|catering|food",
    ),
    ("dental", "Dental", r"dental|dentist|zahn|denti"),
    ("beauty", "Studio", r"salon|beauty|hair|barber|coiff|spa\b|nail|friseur"),
    ("auto", "Motors", r"\bauto|garage|\bcar\b|motor|tyre|vehicle|mechanic"),
    ("painting", "Decorating", r"paint|decor|peint|maler|pittur"),
    ("security", "Security", r"secur|lock|alarm|guard"),
    ("moving", "Logistics", r"moving|removal|transport|logistic|courier|umzug"),
    ("health", "Health", r"health|clinic|pharm|veterin|physio|medical|therap"),
    ("education", "Academy", r"school|academy|tutor|training|college|institut"),
    (
        "building",
        "Building",
        r"roof|build|construct|carpent|joinery|window|door|floor|kitchen fit|property|home_services|contractor",
    ),
)


@dataclass(frozen=True)
class Trade:
    key: str
    label: str


def trade_of(name: str, industry: str) -> Trade:
    for text in (name, industry):
        lowered = text.casefold()
        for key, label, pattern in TRADE_WORDS:
            if re.search(pattern, lowered):
                return Trade(key, label)
    return Trade("generic", "")


def palette_for(colours: list[str], seed: str) -> tuple[str, str]:
    """The lead's own colours when they work on white, otherwise a curated pair."""
    n = int(hashlib.sha1(seed.encode(), usedforsecurity=False).hexdigest(), 16)
    primary, accent = PALETTES[n % len(PALETTES)]
    own = [c.lower() for c in colours if _HEX.match(c)]
    readable = [c for c in own if 0.02 <= luminance(c) <= 0.35]
    if readable:
        primary = readable[0]
        others = [c for c in own if c != primary and luminance(c) < 0.85]
        accent = others[0] if others else accent
    return primary, accent


# ── lettering ───────────────────────────────────────────────────────────────


@lru_cache(maxsize=4)
def _font(key: str) -> TTFont:
    return TTFont(FONT_DIR / FONTS[key][0])


def _covers(key: str, text: str) -> bool:
    cmap = _font(key).getBestCmap()
    return all(ch == " " or ord(ch) in cmap for ch in text)


def text_width(text: str, key: str, size: float, spacing: float = 0.0) -> float:
    if not _covers(key, text):
        return len(text) * size * 0.6 + spacing * max(0, len(text) - 1)
    font = _font(key)
    cmap, metrics = font.getBestCmap(), font["hmtx"].metrics
    units = font["head"].unitsPerEm
    advance = sum(metrics[cmap.get(ord(c), cmap[ord(" ")])][0] for c in text)
    return float(advance * size / units + spacing * max(0, len(text) - 1))


def lettering(
    text: str, key: str, size: float, at: tuple[float, float], fill: str, *,
    anchor: str = "start", spacing: float = 0.0,
) -> str:  # fmt: skip
    """`text` with its baseline at `at` = (x, y), as one outlined <path> (or <text> for
    other scripts)."""
    x, y = at
    width = text_width(text, key, size, spacing)
    left = x - width / 2 if anchor == "middle" else x
    if not _covers(key, text):
        _, family, weight = FONTS[key]
        return (
            f'<text x="{left:.1f}" y="{y:.1f}" font-family="{family}" font-weight="{weight}" '
            f'font-size="{size:.1f}" letter-spacing="{spacing:.1f}" fill="{fill}">{escape(text)}</text>'
        )
    font = _font(key)
    glyphs, cmap, metrics = font.getGlyphSet(), font.getBestCmap(), font["hmtx"].metrics
    scale = size / font["head"].unitsPerEm
    pen = SVGPathPen(glyphs, ntos=lambda v: f"{v:.1f}".rstrip("0").rstrip("."))
    cursor = left
    for ch in text:
        name = cmap.get(ord(ch), cmap[ord(" ")])
        if ch != " ":
            glyphs[name].draw(TransformPen(pen, (scale, 0, 0, -scale, cursor, y)))
        cursor += metrics[name][0] * scale + spacing
    return f'<path d="{pen.getCommands()}" fill="{fill}"/>'


def wrap(name: str) -> list[str]:
    """One line, or two balanced lines for longer names."""
    words = name.split()
    if len(name) <= 16 or len(words) < 2:
        return [name]
    cut = min(
        range(1, len(words)), key=lambda i: max(len(" ".join(words[:i])), len(" ".join(words[i:])))
    )
    return [" ".join(words[:cut]), " ".join(words[cut:])]


def fit(lines: list[str], key: str, max_width: float, max_size: float) -> float:
    widest = max(text_width(line, key, 100) for line in lines)
    return min(max_size, max_width * 100 / max(1.0, widest))


def initials(name: str) -> str:
    words = [w for w in re.split(r"[\s&+/.,-]+", name) if w and w.casefold() not in
             ("the", "and", "ltd", "limited", "llc", "inc", "co", "gmbh", "sarl")]  # fmt: skip
    letters = "".join(w[0] for w in words[:2]) or name[:1]
    return letters.upper()


def _stack(lines: list[str], key: str, size: float, at: tuple[float, float], fills: list[str],
           *, anchor: str = "start") -> str:  # fmt: skip
    x, mid = at
    step = size * 1.12
    first = mid - step * (len(lines) - 1) / 2 + size * 0.34
    return "".join(
        lettering(line, key, size, (x, first + i * step), fills[i % len(fills)], anchor=anchor)
        for i, line in enumerate(lines)
    )


def _svg(body: str, title: str, view: str = "0 0 400 160") -> str:
    return f'<svg xmlns="{SVG_NS}" viewBox="{view}"><title>{escape(title)}</title>{body}</svg>'


def _badge(gid: str, primary: str, box: tuple[float, float, float], radius: float) -> str:
    x, y, side = box
    return (
        f'<defs><linearGradient id="{gid}" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0" stop-color="{primary}"/><stop offset="1" stop-color="{_shade(primary)}"/>'
        f'</linearGradient></defs><rect x="{x}" y="{y}" width="{side}" height="{side}" '
        f'rx="{radius}" fill="url(#{gid})"/>'
    )


def _shade(colour: str, factor: float = 0.62) -> str:
    r, g, b = (int(colour[i : i + 2], 16) for i in (1, 3, 5))
    return f"#{int(r * factor):02x}{int(g * factor):02x}{int(b * factor):02x}"


def _symbol(key: str, box: tuple[float, float, float], primary: str, accent: str) -> str:
    x, y, side = box
    art = SYMBOLS[key].format(p=primary, a=accent, w=WHITE)
    return f'<g transform="translate({x:.1f} {y:.1f}) scale({side / 48:.3f})">{art}</g>'


# ── the three concepts ──────────────────────────────────────────────────────


def _wordmark(name: str, trade: str, primary: str, accent: str, uid: str) -> tuple[str, str]:
    lines = wrap(name)
    size = fit(lines, "bold", 344, 52 if len(lines) == 1 else 42)
    mid = 66 if trade else 72
    body = _stack(lines, "bold", size, (200, mid), [INK, primary], anchor="middle")
    if len(lines) == 1:
        body = lettering(name, "bold", size, (200, mid + size * 0.34), primary, anchor="middle")
    bar_y = mid + (size * 1.12 * len(lines)) / 2 + 8
    body += f'<rect x="176" y="{bar_y:.1f}" width="48" height="6" rx="3" fill="{accent}"/>'
    if trade:
        body += lettering(
            trade.upper(), "medium", 13, (200, bar_y + 26), INK, anchor="middle", spacing=4
        )
    mark = _badge(f"wm{uid}", primary, (8, 8, 144), 36) + lettering(
        initials(name)[:1], "bold", 92, (80, 112), WHITE, anchor="middle"
    )
    mark += f'<rect x="56" y="124" width="48" height="8" rx="4" fill="{accent}"/>'
    return _svg(body, name), _svg(mark, name, "0 0 160 160")


def _monogram(name: str, trade: str, primary: str, accent: str, uid: str) -> tuple[str, str]:
    letters = initials(name)
    lsize = fit([letters], "serif", 76, 66)
    badge = _badge(f"mg{uid}", primary, (16, 24, 112), 28) + lettering(
        letters, "serif", lsize, (72, 80 + lsize * 0.34), WHITE, anchor="middle"
    )
    badge += f'<circle cx="114" cy="38" r="5" fill="{accent}"/>'
    lines = wrap(name)
    size = fit(lines, "serif", 232, 38)
    mid = 72 if trade else 80
    text = _stack(lines, "serif", size, (148, mid), [INK])
    if trade:
        below = mid + size * 1.12 * len(lines) / 2 + 20
        text += lettering(trade.upper(), "medium", 12, (149, below), primary, spacing=4)
    mark = _badge(f"mm{uid}", primary, (8, 8, 144), 40) + lettering(
        letters, "serif", fit([letters], "serif", 100, 86), (80, 110), WHITE, anchor="middle"
    )
    mark += f'<circle cx="128" cy="32" r="8" fill="{accent}"/>'
    return _svg(badge + text, name), _svg(mark, name, "0 0 160 160")


def _icon(name: str, key: str, trade: str, primary: str, accent: str) -> tuple[str, str]:
    body = f'<circle cx="72" cy="80" r="56" fill="{primary}" fill-opacity="0.100"/>'
    body += _symbol(key, (38, 46, 68), primary, accent)
    lines = wrap(name)
    size = fit(lines, "bold", 232, 36)
    mid = 72 if trade else 80
    body += _stack(lines, "bold", size, (148, mid), [INK, primary])
    if trade:
        below = mid + size * 1.12 * len(lines) / 2 + 20
        body += lettering(trade.upper(), "medium", 12, (149, below), INK, spacing=4)
    mark = f'<rect x="8" y="8" width="144" height="144" rx="36" fill="{primary}" fill-opacity="0.120"/>'
    mark += _symbol(key, (32, 32, 96), primary, accent)
    return _svg(body, name), _svg(mark, name, "0 0 160 160")


class StudioSpec(LogoSpec):
    """A concept designed here (its outlined wording is the name itself: nothing to read)."""


def specs(
    name: str, *, industry: str, colours: list[str], seed: str, language: str
) -> dict[str, StudioSpec]:
    """One LogoSpec per logo style ("wordmark", "monogram", "icon")."""
    trade = trade_of(name, industry)
    primary, accent = palette_for(colours, seed)
    # Gradient ids stay unique when several logos share one page.
    uid = hashlib.sha1(f"{seed}{name}".encode(), usedforsecurity=False).hexdigest()[:8]
    # The descriptor is an English word, so it is only added to English logos.
    label = (
        trade.label if language == "en" and trade.label.casefold() not in name.casefold() else ""
    )
    made: dict[str, tuple[str, str, str, str, str]] = {
        "wordmark": (*_wordmark(name, label, primary, accent, uid), "bold",
                     "Signature wordmark", "The name in confident lettering with one accent bar."),
        "monogram": (*_monogram(name, label, primary, accent, uid), "serif",
                     "Monogram badge", "The initials in a gradient badge beside an elegant serif name."),
        "icon": (*_icon(name, trade.key, label, primary, accent), "bold",
                 "Trade symbol lockup", "A simple symbol of the trade next to the name."),
    }  # fmt: skip
    out: dict[str, StudioSpec] = {}
    for style, (svg, mark, font, concept, why) in made.items():
        _, family, weight = FONTS[font]
        out[style] = StudioSpec(
            concept_name=concept, svg=svg, mark_svg=mark, palette=[primary, accent, INK],
            font_family=family, font_weight=weight, text_in_logo=name, rationale=why,
        )  # fmt: skip
    return out
