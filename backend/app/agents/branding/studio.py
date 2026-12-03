"""Logo concepts designed in code, used when no design model is available and for the free asset
backfill of manual-outreach leads, so every matched lead gets logos without waiting.

Three original concepts per lead (a wordmark, a monogram and a trade symbol lockup). Each lead
gets its own combination of layout, typeface and colours, chosen from the business's trade and a
stable seed, so two businesses rarely share a look and the same lead always gets the same set.
The lettering is drawn as vector outlines from the bundled open-licence typefaces
(`typefaces.py`), so a logo looks the same on any computer; names in other scripts fall back to
<text> with a web-safe font.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from xml.sax.saxutils import escape

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen

from app.agents.branding import typefaces
from app.agents.branding.logo_sets import luminance
from app.agents.branding.logos import SVG_NS, LogoSpec
from app.agents.trades import Trade, trade_of

__all__ = ["Trade", "specs", "trade_of"]

WHITE = "#ffffff"
INKS = ("#14213d", "#111827", "#1c1917", "#0f172a")
TAG_FACE = "inter-semibold"
# (primary, accent): each primary reads well as text on white.
PALETTES = (
    ("#1d4ed8", "#f59e0b"), ("#0f766e", "#f97316"), ("#14532d", "#84cc16"),
    ("#9a3412", "#0ea5e9"), ("#334155", "#ef4444"), ("#6d28d9", "#14b8a6"),
    ("#0e7490", "#eab308"), ("#881337", "#d97706"), ("#1e3a8a", "#38bdf8"),
    ("#7c2d12", "#facc15"), ("#065f46", "#fbbf24"), ("#312e81", "#f472b6"),
    ("#0f172a", "#22d3ee"), ("#3f6212", "#f59e0b"), ("#155e75", "#fb7185"),
    ("#4c1d95", "#fbbf24"),
)  # fmt: skip
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")

# Trade symbols on a 48x48 grid: original geometric drawings. {p} primary, {a} accent, {w} the
# colour of the shape behind (cut-outs).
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
    "fencing": '<path d="M7 17l4-7 4 7v25H7zM20 17l4-7 4 7v25h-8zM33 17l4-7 4 7v25h-8z" fill="{p}"/>'
    '<rect x="3" y="21" width="42" height="4" rx="2" fill="{a}"/><rect x="3" y="33" width="42" height="4" rx="2" fill="{a}"/>',
    "roofing": '<path d="M4 27 24 9l20 18" fill="none" stroke="{p}" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/>'
    '<path d="M33 10h5v9l-5-4z" fill="{p}"/><path d="M12 29 24 19l12 10v12H12z" fill="{a}"/>',
    "pest": '<path d="M24 5 40 11v12c0 10-7 17-16 20C15 40 8 33 8 23V11z" fill="{p}"/>'
    '<ellipse cx="24" cy="25" rx="5" ry="8" fill="{w}"/><path d="M17 19l-4-3M31 19l4-3M17 26h-5M31 26h5M17 32l-4 3M31 32l4 3" stroke="{w}" stroke-width="2.500" stroke-linecap="round"/>',
    "generic": '<circle cx="19" cy="24" r="13" fill="{p}"/><circle cx="31" cy="24" r="13" fill="{a}" fill-opacity="0.850"/>',
}


def palette_for(colours: list[str], seed: str) -> tuple[str, str]:
    """The lead's own colours when they work on white, otherwise a curated pair."""
    primary, accent = typefaces.pick(seed, PALETTES, "palette")
    own = [c.lower() for c in colours if _HEX.match(c)]
    readable = [c for c in own if 0.02 <= luminance(c) <= 0.35]
    if readable:
        primary = readable[0]
        others = [c for c in own if c != primary and luminance(c) < 0.85]
        accent = others[0] if others else accent
    return primary, accent


# ── lettering ───────────────────────────────────────────────────────────────


def _cased(text: str, key: str) -> str:
    return text.upper() if typefaces.FACES[key].caps else text


def cap_height(key: str) -> float:
    """Height of a capital letter as a fraction of the font size."""
    f = typefaces.font(key)
    cap = getattr(f.get("OS/2"), "sCapHeight", 0) or 0
    return (cap / f["head"].unitsPerEm) if cap else 0.7


def text_width(text: str, key: str, size: float, spacing: float = 0.0) -> float:
    text = _cased(text, key)
    if not typefaces.covers(key, text):
        return len(text) * size * 0.6 + spacing * max(0, len(text) - 1)
    font = typefaces.font(key)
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
    text = _cased(text, key)
    x, y = at
    width = text_width(text, key, size, spacing)
    left = x - width / 2 if anchor == "middle" else x - width if anchor == "end" else x
    face = typefaces.FACES[key]
    if not typefaces.covers(key, text):
        return (
            f'<text x="{left:.1f}" y="{y:.1f}" font-family="{face.stack}" '
            f'font-weight="{face.weight}" font-size="{size:.1f}" letter-spacing="{spacing:.1f}" '
            f'fill="{fill}">{escape(text)}</text>'
        )
    font = typefaces.font(key)
    glyphs, cmap, metrics = font.getGlyphSet(), font.getBestCmap(), font["hmtx"].metrics
    scale = size / font["head"].unitsPerEm
    pen = SVGPathPen(glyphs, ntos=lambda v: f"{v:.1f}".rstrip("0").rstrip("."))
    cursor = left
    for ch in text:
        name = cmap.get(ord(ch), cmap[ord(" ")])
        if not ch.isspace():
            glyphs[name].draw(TransformPen(pen, (scale, 0, 0, -scale, cursor, y)))
        cursor += metrics[name][0] * scale + spacing
    return f'<path d="{pen.getCommands()}" fill="{fill}"/>'


def wrap(name: str, limit: int = 16) -> list[str]:
    """One line, or two balanced lines for longer names."""
    words = name.split()
    if len(name) <= limit or len(words) < 2:
        return [name]
    cut = min(
        range(1, len(words)), key=lambda i: max(len(" ".join(words[:i])), len(" ".join(words[i:])))
    )
    return [" ".join(words[:cut]), " ".join(words[cut:])]


def fit(
    lines: list[str], key: str, max_width: float, max_size: float, spacing: float = 0.0
) -> float:
    widest = max(text_width(line, key, 100, spacing * 100) for line in lines)
    return min(max_size, max_width * 100 / max(1.0, widest))


def initials(name: str) -> str:
    words = [w for w in re.split(r"[\s&+/.,-]+", name) if w and w.casefold() not in
             ("the", "and", "ltd", "limited", "llc", "inc", "co", "gmbh", "sarl")]  # fmt: skip
    letters = "".join(w[0] for w in words[:2]) or name[:1]
    return letters.upper()


def _stack(
    lines: list[str], key: str, size: float, at: tuple[float, float], fills: list[str], *,
    anchor: str = "start", spacing: float = 0.0,
) -> tuple[str, float]:  # fmt: skip
    """Lines centred vertically on at[1]; returns the markup and the last baseline."""
    x, mid = at
    step = size * 1.14
    first = mid - step * (len(lines) - 1) / 2 + size * cap_height(key) / 2
    out = "".join(
        lettering(line, key, size, (x, first + i * step), fills[i % len(fills)], anchor=anchor,
                  spacing=spacing)
        for i, line in enumerate(lines)
    )  # fmt: skip
    return out, first + step * (len(lines) - 1)


def _svg(body: str, title: str, view: str = "0 0 400 160") -> str:
    return f'<svg xmlns="{SVG_NS}" viewBox="{view}"><title>{escape(title)}</title>{body}</svg>'


def _shade(colour: str, factor: float = 0.62) -> str:
    r, g, b = (int(colour[i : i + 2], 16) for i in (1, 3, 5))
    return f"#{int(r * factor):02x}{int(g * factor):02x}{int(b * factor):02x}"


def _gradient(gid: str, colour: str) -> str:
    return (
        f'<defs><linearGradient id="{gid}" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0" stop-color="{colour}"/><stop offset="1" stop-color="{_shade(colour)}"/>'
        "</linearGradient></defs>"
    )


def _symbol(
    key: str, box: tuple[float, float, float], primary: str, accent: str, white: str = WHITE
) -> str:
    x, y, side = box
    art = SYMBOLS[key].format(p=primary, a=accent, w=white)
    return f'<g transform="translate({x:.1f} {y:.1f}) scale({side / 48:.3f})">{art}</g>'


# ── shapes (a badge holding initials or a symbol) ──────────────────────────


def _shape(kind: str, cx: float, cy: float, r: float, fill: str) -> str:
    """A filled container of half-size `r` centred on (cx, cy)."""
    if kind == "circle":
        return f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="{fill}"/>'
    if kind == "shield":
        x, y, w, h = cx - r, cy - r * 1.08, r * 2, r * 2.16
        return (
            f'<path d="M{cx:.1f} {y:.1f}L{x + w:.1f} {y + h * 0.15:.1f}V{y + h * 0.5:.1f}'
            f"C{x + w:.1f} {y + h * 0.78:.1f} {x + w * 0.78:.1f} {y + h * 0.94:.1f} {cx:.1f} {y + h:.1f}"
            f"C{x + w * 0.22:.1f} {y + h * 0.94:.1f} {x:.1f} {y + h * 0.78:.1f} {x:.1f} {y + h * 0.5:.1f}"
            f'V{y + h * 0.15:.1f}Z" fill="{fill}"/>'
        )
    if kind == "hex":
        pts = " ".join(
            f"{cx + r * c:.1f},{cy + r * s:.1f}"
            for c, s in (
                (0, -1),
                (0.866, -0.5),
                (0.866, 0.5),
                (0, 1),
                (-0.866, 0.5),
                (-0.866, -0.5),
            )
        )
        return f'<polygon points="{pts}" fill="{fill}"/>'
    return (
        f'<rect x="{cx - r:.1f}" y="{cy - r:.1f}" width="{2 * r:.1f}" height="{2 * r:.1f}" '
        f'rx="{r * 0.28:.1f}" fill="{fill}"/>'
    )


@dataclass(frozen=True, slots=True)
class Look:
    name: str
    face: str
    primary: str
    accent: str
    ink: str
    label: str
    trade: str
    uid: str


def _initials_in(look: Look, circle: tuple[float, float, float], colour: str, letters: str) -> str:
    cx, cy, r = circle
    size = fit([letters], look.face, r * 1.25, r * 1.15)
    return lettering(letters, look.face, size, (cx, cy + size * cap_height(look.face) / 2),
                     colour, anchor="middle")  # fmt: skip


def _name_beside(look: Look, x: float, mid: float, *, max_width: float = 236,
                 spaced: bool = False, two_tone: bool = True) -> str:  # fmt: skip
    """The name (one or two lines) left-aligned at x, the trade label underneath."""
    lines = wrap(look.name)
    spacing = 0.08 if spaced else 0.0
    size = fit(lines, look.face, max_width, 40 if len(lines) == 1 else 32, spacing)
    centre = mid - (9 if look.label else 0)
    fills = [look.ink, look.primary] if two_tone else [look.ink]
    body, last = _stack(lines, look.face, size, (x, centre), fills, spacing=size * spacing)
    if look.label:
        body += lettering(look.label.upper(), TAG_FACE, 11.5, (x + 1, last + 22), look.primary,
                          spacing=3.2)  # fmt: skip
    return body


def _mark(look: Look, kind: str, content: str) -> str:
    """The square 160x160 version: the container with initials or the symbol."""
    gid = f"m{look.uid}{kind}"
    body = _gradient(gid, look.primary) + _shape(kind, 80, 80, 70, f"url(#{gid})")
    if content == "symbol":
        body += _symbol(look.trade, (36, 36, 88), WHITE, look.accent, look.primary)
    else:
        letters = initials(look.name) if content == "letters" else initials(look.name)[:1]
        body += _initials_in(look, (80, 82, 56), WHITE, letters)
    body += f'<circle cx="{132 if kind != "circle" else 128}" cy="28" r="9" fill="{look.accent}"/>'
    return _svg(body, look.name, "0 0 160 160")


# ── wordmarks ───────────────────────────────────────────────────────────────


def _wm_bar(look: Look) -> tuple[str, str]:
    lines = wrap(look.name)
    size = fit(lines, look.face, 344, 56 if len(lines) == 1 else 42)
    mid = 64 if look.label else 72
    body, last = _stack(
        lines, look.face, size, (200, mid), [look.primary, look.ink], anchor="middle"
    )
    bar_y = last + 14
    body += f'<rect x="174" y="{bar_y:.1f}" width="52" height="6" rx="3" fill="{look.accent}"/>'
    if look.label:
        body += lettering(look.label.upper(), TAG_FACE, 12, (200, bar_y + 26), look.ink,
                          anchor="middle", spacing=4)  # fmt: skip
    return _svg(body, look.name), _mark(look, "rounded", "letter")


def _wm_split(look: Look) -> tuple[str, str]:
    words = look.name.split()
    head, rest = (
        (words[0], " ".join(words[1:])) if len(words) > 1 else (look.name[:1], look.name[1:])
    )
    joiner = " " if len(words) > 1 else ""
    size = fit([look.name], look.face, 352, 58)
    mid = 70 if look.label else 80
    base = mid + size * cap_height(look.face) / 2
    head_w = text_width(head + joiner, look.face, size)
    left = 200 - text_width(look.name, look.face, size) / 2
    body = lettering(head, look.face, size, (left, base), look.primary)
    body += lettering(rest, look.face, size, (left + head_w, base), look.ink)
    if look.label:
        body += f'<rect x="{left:.1f}" y="{base + 16:.1f}" width="10" height="10" rx="2" fill="{look.accent}"/>'
        body += lettering(look.label.upper(), TAG_FACE, 12, (left + 20, base + 25.5), look.ink,
                          spacing=3.5)  # fmt: skip
    return _svg(body, look.name), _mark(look, "circle", "letter")


def _wm_frame(look: Look) -> tuple[str, str]:
    lines = wrap(look.name.upper(), 18)
    spacing = 0.14
    size = fit(lines, look.face, 300, 40 if len(lines) == 1 else 30, spacing)
    cap = size * cap_height(look.face)
    height = cap + size * 1.14 * (len(lines) - 1)
    mid = 66 if look.label else 78
    width = max(text_width(line, look.face, size, size * spacing) for line in lines)
    fx, fy, fw, fh = 200 - width / 2 - 24, mid - height / 2 - 18, width + 48, height + 36
    body = (
        f'<rect x="{fx:.1f}" y="{fy:.1f}" width="{fw:.1f}" height="{fh:.1f}" rx="4" fill="none" '
        f'stroke="{look.primary}" stroke-width="3"/>'
        f'<rect x="{196:.1f}" y="{fy - 4:.1f}" width="8" height="8" fill="{look.accent}" '
        f'transform="rotate(45 200 {fy:.1f})"/>'
    )
    text, _ = _stack(lines, look.face, size, (200, mid), [look.ink], anchor="middle",
                     spacing=size * spacing)  # fmt: skip
    body += text
    if look.label:
        body += lettering(look.label.upper(), TAG_FACE, 11, (200, fy + fh + 20), look.primary,
                          anchor="middle", spacing=4.5)  # fmt: skip
    return _svg(body, look.name), _mark(look, "hex", "letter")


def _wm_dot(look: Look) -> tuple[str, str]:
    text = look.name if typefaces.FACES[look.face].caps else look.name.lower()
    lines = wrap(text)
    size = fit(lines, look.face, 330, 60 if len(lines) == 1 else 44)
    mid = 68 if look.label else 78
    width = max(text_width(line, look.face, size) for line in lines)
    left = 200 - (width + size * 0.3) / 2
    body, last = _stack(lines, look.face, size, (left, mid), [look.ink, look.primary])
    end = left + text_width(lines[-1], look.face, size) + size * 0.16
    r = max(4.0, size * 0.1)
    body += f'<circle cx="{end + r:.1f}" cy="{last - r:.1f}" r="{r:.1f}" fill="{look.accent}"/>'
    if look.label:
        body += lettering(look.label.upper(), TAG_FACE, 12, (left + 2, last + 28), look.primary,
                          spacing=3.5)  # fmt: skip
    return _svg(body, look.name), _mark(look, "circle", "letter")


def _wm_swash(look: Look) -> tuple[str, str]:
    lines = wrap(look.name)
    size = fit(lines, look.face, 340, 54 if len(lines) == 1 else 40)
    mid = 62 if look.label else 70
    body, last = _stack(lines, look.face, size, (200, mid), [look.primary], anchor="middle")
    width = max(text_width(line, look.face, size) for line in lines)
    x1, x2, y = 200 - width * 0.46, 200 + width * 0.46, last + 14
    body += (
        f'<path d="M{x1:.1f} {y + 4:.1f}Q200 {y + 16:.1f} {x2:.1f} {y - 3:.1f}" fill="none" '
        f'stroke="{look.accent}" stroke-width="4.5" stroke-linecap="round"/>'
    )
    if look.label:
        body += lettering(look.label.upper(), TAG_FACE, 11.5, (200, y + 34), look.ink,
                          anchor="middle", spacing=4)  # fmt: skip
    return _svg(body, look.name), _mark(look, "shield", "letter")


# ── monograms ───────────────────────────────────────────────────────────────


def _mono_container(look: Look, kind: str) -> tuple[str, str]:
    gid = f"g{look.uid}{kind}"
    body = _gradient(gid, look.primary) + _shape(kind, 72, 80, 56, f"url(#{gid})")
    body += _initials_in(look, (72, 82, 46), WHITE, initials(look.name))
    body += f'<circle cx="{118 if kind == "rounded" else 114}" cy="{34:.1f}" r="6" fill="{look.accent}"/>'
    body += _name_beside(look, 148, 80, spaced=kind == "shield", two_tone=kind != "hex")
    return _svg(body, look.name), _mark(look, kind, "letters")


def _mono_ring(look: Look) -> tuple[str, str]:
    body = (
        f'<circle cx="72" cy="80" r="56" fill="none" stroke="{look.primary}" stroke-width="5"/>'
        f'<circle cx="72" cy="80" r="46" fill="none" stroke="{look.accent}" stroke-width="1.5"/>'
    )
    body += _initials_in(look, (72, 82, 40), look.primary, initials(look.name))
    body += _name_beside(look, 148, 80, two_tone=False)
    return _svg(body, look.name), _mark(look, "circle", "letters")


def _mono_stacked(look: Look) -> tuple[str, str]:
    letters = initials(look.name)
    size = fit([letters], look.face, 150, 74)
    base = 22 + size * cap_height(look.face)
    body = lettering(letters, look.face, size, (200, base), look.primary, anchor="middle")
    name = look.name.upper()
    nsize = fit([name], TAG_FACE, 250, 17, 0.2)
    width = text_width(name, TAG_FACE, nsize, nsize * 0.2)
    y = base + 32
    body += lettering(
        name, TAG_FACE, nsize, (200, y), look.ink, anchor="middle", spacing=nsize * 0.2
    )
    for x1, x2 in (
        (200 - width / 2 - 44, 200 - width / 2 - 12),
        (200 + width / 2 + 12, 200 + width / 2 + 44),
    ):
        body += f'<rect x="{x1:.1f}" y="{y - nsize * 0.42:.1f}" width="{x2 - x1:.1f}" height="2.5" fill="{look.accent}"/>'
    if look.label:
        body += lettering(look.label.upper(), TAG_FACE, 10.5, (200, y + 24), look.primary,
                          anchor="middle", spacing=4)  # fmt: skip
    return _svg(body, look.name), _mark(look, "rounded", "letters")


# ── trade symbol lockups ────────────────────────────────────────────────────


def _icon_container(look: Look, kind: str) -> tuple[str, str]:
    gid = f"i{look.uid}{kind}"
    body = _gradient(gid, look.primary) + _shape(kind, 72, 80, 56, f"url(#{gid})")
    body += _symbol(look.trade, (38, 46, 68), WHITE, look.accent, look.primary)
    body += f'<circle cx="114" cy="36" r="7" fill="{look.accent}"/>'
    body += _name_beside(look, 148, 80)
    return _svg(body, look.name), _mark(look, kind, "symbol")


def _icon_stacked(look: Look) -> tuple[str, str]:
    body = _symbol(look.trade, (166, 2, 68), look.primary, look.accent, WHITE)
    lines = wrap(look.name, 22)
    size = fit(lines, look.face, 340, 34 if len(lines) == 1 else 26)
    text, last = _stack(lines, look.face, size, (200, 100 if len(lines) == 1 else 98),
                        [look.ink, look.primary], anchor="middle")  # fmt: skip
    body += text
    if look.label:
        body += lettering(look.label.upper(), TAG_FACE, 11, (200, last + 22), look.primary,
                          anchor="middle", spacing=4)  # fmt: skip
    return _svg(body, look.name), _mark(look, "circle", "symbol")


def _icon_inline(look: Look) -> tuple[str, str]:
    body = _symbol(look.trade, (22, 44, 72), look.primary, look.accent, WHITE)
    body += f'<rect x="112" y="46" width="2" height="68" fill="{look.ink}" fill-opacity="0.2"/>'
    body += _name_beside(look, 132, 80, max_width=250)
    return _svg(body, look.name), _mark(look, "rounded", "symbol")


Layout = Callable[[Look], tuple[str, str]]
# For each concept slot, the layouts a lead's concept is chosen from.
LAYOUTS: dict[str, tuple[tuple[str, Layout], ...]] = {
    "wordmark": (
        ("Signature wordmark", _wm_bar), ("Two-tone wordmark", _wm_split),
        ("Framed wordmark", _wm_frame), ("Modern lowercase wordmark", _wm_dot),
        ("Script-line wordmark", _wm_swash),
    ),
    "monogram": (
        ("Monogram badge", lambda lk: _mono_container(lk, "rounded")),
        ("Crest monogram", lambda lk: _mono_container(lk, "shield")),
        ("Hexagon monogram", lambda lk: _mono_container(lk, "hex")),
        ("Ring monogram", _mono_ring), ("Stacked monogram", _mono_stacked),
    ),
    "icon": (
        ("Trade symbol badge", lambda lk: _icon_container(lk, "rounded")),
        ("Round symbol badge", lambda lk: _icon_container(lk, "circle")),
        ("Stacked symbol lockup", _icon_stacked), ("Symbol and divider lockup", _icon_inline),
    ),
}  # fmt: skip


class StudioSpec(LogoSpec):
    """A concept designed here (its outlined wording is the name itself: nothing to read)."""


def specs(
    name: str, *, industry: str, colours: list[str], seed: str, language: str
) -> dict[str, StudioSpec]:
    """One LogoSpec per logo style ("wordmark", "monogram", "icon")."""
    trade = trade_of(name, industry)
    primary, accent = palette_for(colours, seed)
    ink = typefaces.pick(seed, INKS, "ink")
    # Gradient ids stay unique when several logos share one page.
    uid = hashlib.sha1(f"{seed}{name}".encode(), usedforsecurity=False).hexdigest()[:8]
    # The descriptor is an English word, so it is only added to English logos.
    label = (
        trade.label if language == "en" and trade.label.casefold() not in name.casefold() else ""
    )
    mood = list(typefaces.MOODS[typefaces.mood_of(trade.key)])
    out: dict[str, StudioSpec] = {}
    used: set[str] = set()
    for style, options in LAYOUTS.items():
        free = [f for f in mood if f not in used] or mood
        face = typefaces.pick(seed, free, f"face:{style}")
        used.add(face)
        concept, layout = typefaces.pick(seed, options, f"layout:{style}")
        look = Look(name, face, primary, accent, ink, label, trade.key, f"{uid}{style[0]}")
        svg, mark = layout(look)
        f = typefaces.FACES[face]
        out[style] = StudioSpec(
            concept_name=concept, svg=svg, mark_svg=mark, palette=[primary, accent, ink],
            font_family=f.stack, font_weight=f.weight, text_in_logo=name,
            rationale=f"{concept} in {f.family}, in {primary} with a {accent} accent.",
        )  # fmt: skip
    return out
