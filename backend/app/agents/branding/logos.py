"""Logo concepts designed by the LLM as SVG code.

The SVG is untrusted model output: it is sanitised against a strict allowlist and normalised
before it is rendered to PNG in a network-blocked browser.
"""

from __future__ import annotations

import re
from typing import Any, ClassVar, Literal, Self

from lxml import etree
from pydantic import BaseModel, Field

MAX_SVG_BYTES = 60_000
SVG_NS = "http://www.w3.org/2000/svg"

ALLOWED_TAGS = {
    "svg", "g", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text",
    "tspan", "defs", "linearGradient", "radialGradient", "stop", "title", "desc", "clipPath",
    "mask", "use", "symbol",
}  # fmt: skip
ALLOWED_ATTRS = {
    "viewBox", "width", "height", "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry",
    "d", "points", "fill", "fill-opacity", "fill-rule", "stroke", "stroke-width",
    "stroke-linecap", "stroke-linejoin", "stroke-opacity", "stroke-dasharray", "opacity",
    "transform", "font-family", "font-size", "font-weight", "font-style", "letter-spacing",
    "text-anchor", "dominant-baseline", "id", "offset", "stop-color", "stop-opacity",
    "gradientUnits", "gradientTransform", "clip-path", "mask", "href", "dx", "dy",
    "preserveAspectRatio", "xmlns", "rotate", "textLength", "lengthAdjust", "clip-rule",
    "paint-order",
}  # fmt: skip
_URL_REF = re.compile(r"url\(\s*['\"]?\s*#[\w-]+\s*['\"]?\s*\)")
_ANY_URL = re.compile(r"url\(", re.I)

#: The three sets every lead gets (V2: wordmark, monogram and icon sets).
STYLES: list[tuple[str, str]] = [
    ("wordmark", "a confident wordmark: the business name set in distinctive custom-feeling "
     "lettering, optionally with one small graphic accent"),
    ("monogram", "a monogram: the business initials (one to three letters) interlocked or "
     "set inside a simple shape (circle, shield or rounded square), with the full business "
     "name beside or beneath it"),
    ("icon", "an icon lockup: a simple geometric symbol that hints at the trade (no clip-art, "
     "no stock symbols) placed beside or above the business name"),
]  # fmt: skip
#: What the square mark is for each style (the app icon / favicon of the set).
MARK_DESC = {
    "wordmark": "the first letter of the name in the same lettering, inside a simple shape",
    "monogram": "the monogram badge alone, without the full name",
    "icon": "the symbol alone, without any wording",
}


class SvgRejectedError(ValueError):
    pass


class LogoSpec(BaseModel):
    """Structured output of one logo concept."""

    concept_name: str = Field(max_length=60)
    svg: str = Field(description="A complete, self-contained <svg> document.")
    palette: list[str] = Field(description="Hex colours used, most prominent first.", max_length=6)
    font_family: str = Field(description="CSS font family used for the wording (web-safe stack).")
    font_weight: int = Field(ge=100, le=900, default=700)
    text_in_logo: str = Field(description="The exact wording drawn in the logo.")
    rationale: str = Field(max_length=400)
    mark_svg: str | None = Field(
        default=None,
        description="Square mark (viewBox 0 0 160 160): the symbol/initials alone, same colours.",
    )

    @classmethod
    def mock(cls, context: dict[str, Any]) -> Self:
        name = str(context.get("text", "Acme"))
        colour = str(context.get("colour", "#1d4ed8"))
        svg = (
            f'<svg xmlns="{SVG_NS}" viewBox="0 0 400 160">'
            f'<rect x="10" y="30" width="100" height="100" rx="20" fill="{colour}"/>'
            f'<text x="130" y="95" font-family="Arial, sans-serif" font-size="34" '
            f'font-weight="700" fill="#111827">{name}</text></svg>'
        )
        return cls(
            concept_name=f"{context.get('style', 'wordmark').title()} concept",
            svg=svg,
            palette=[colour, "#111827"],
            font_family="Arial, sans-serif",
            text_in_logo=name,
            rationale="Fixture concept for tests.",
            mark_svg=(
                f'<svg xmlns="{SVG_NS}" viewBox="0 0 160 160">'
                f'<rect x="10" y="10" width="140" height="140" rx="32" fill="{colour}"/>'
                f'<text x="80" y="104" text-anchor="middle" font-family="Arial, sans-serif" '
                f'font-size="72" font-weight="700" fill="#ffffff">{name[:1]}</text></svg>'
            ),
        )


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def sanitize_svg(svg: str) -> str:
    """Return a safe, normalised SVG string or raise SvgRejectedError."""
    raw = svg.strip()
    m = re.search(r"<svg[\s\S]*</svg>", raw, re.I)
    if not m:
        raise SvgRejectedError("no <svg> element")
    raw = m.group(0)
    if len(raw.encode()) > MAX_SVG_BYTES:
        raise SvgRejectedError("svg too large")
    parser = etree.XMLParser(resolve_entities=False, no_network=True, remove_comments=True,
                             remove_pis=True, huge_tree=False, load_dtd=False)  # fmt: skip
    try:
        root = etree.fromstring(raw.encode(), parser=parser)
    except etree.XMLSyntaxError as exc:
        raise SvgRejectedError(f"invalid xml: {exc}") from exc
    if _local(root.tag) != "svg":
        raise SvgRejectedError("root is not <svg>")
    for el in list(root.iter()):
        if not isinstance(el.tag, str):
            el.getparent().remove(el)
            continue
        tag = _local(el.tag)
        if tag not in ALLOWED_TAGS:
            parent = el.getparent()
            if parent is not None:
                parent.remove(el)
            continue
        for attr in list(el.attrib):
            name = _local(attr)
            value = el.attrib[attr]
            if name.lower().startswith("on") or name not in ALLOWED_ATTRS:
                del el.attrib[attr]
                continue
            if name == "href" and not value.startswith("#"):
                del el.attrib[attr]
                continue
            if _ANY_URL.search(value) and not _URL_REF.fullmatch(value.strip()):
                del el.attrib[attr]
    if not root.get("viewBox"):
        w = re.sub(r"[^\d.]", "", root.get("width") or "") or "400"
        h = re.sub(r"[^\d.]", "", root.get("height") or "") or "160"
        root.set("viewBox", f"0 0 {w} {h}")
    for attr in ("width", "height"):
        root.attrib.pop(attr, None)
    if not any(_local(e.tag) in {"path", "rect", "circle", "ellipse", "polygon", "text",
                                 "line", "polyline"} for e in root.iter() if isinstance(e.tag, str)):  # fmt: skip
        raise SvgRejectedError("svg draws nothing")
    out: str = etree.tostring(root, encoding="unicode")
    return out


_NUM = re.compile(r"-?\d+(?:\.\d+)?")
_COPY_ATTRS = ("fill", "fill-opacity", "fill-rule", "stroke", "stroke-width", "stroke-opacity",
               "stroke-linejoin", "opacity", "transform", "clip-path", "mask", "paint-order")  # fmt: skip


def _first_number(value: str | None, default: float) -> float:
    m = _NUM.search(value or "")
    return float(m.group(0)) if m else default


def outline_text(svg: str) -> str:
    """The sanitised SVG with every <text> set in a bundled typeface drawn as outlines, so the
    logo looks as designed on any computer. Text in other fonts or with per-letter positions is
    left as it is."""
    from app.agents.branding import studio, typefaces  # noqa: PLC0415  (studio imports this module)

    try:
        root = etree.fromstring(svg.encode())
    except etree.XMLSyntaxError:
        return svg
    changed = False
    for el in list(root.iter()):
        if not isinstance(el.tag, str) or _local(el.tag) != "text":
            continue
        parts = [el, *(c for c in el.iter() if c is not el)]
        if any(_local(c.tag) != "tspan" for c in parts[1:] if isinstance(c.tag, str)):
            continue
        if any(c.get(a) for c in parts[1:] for a in ("x", "y", "dx", "dy", "rotate")):
            continue
        if el.get("textLength") or el.get("rotate") or el.get("dx") or el.get("dy"):
            continue
        weight = el.get("font-weight", "")
        face = typefaces.by_family(
            el.get("font-family", ""),
            int(weight) if weight.isdigit() else (700 if weight == "bold" else None),
        )
        text = " ".join("".join(el.itertext()).split())
        if face is None or not text or not typefaces.covers(face.key, text):
            continue
        size = _first_number(el.get("font-size"), 16.0)
        x, y = _first_number(el.get("x"), 0.0), _first_number(el.get("y"), 0.0)
        baseline = el.get("dominant-baseline", "")
        if baseline in ("middle", "central"):
            y += size * studio.cap_height(face.key) / 2
        elif baseline in ("hanging", "text-before-edge"):
            y += size * studio.cap_height(face.key)
        anchor = el.get("text-anchor", "start")
        spacing = _first_number(el.get("letter-spacing"), 0.0)
        drawn = studio.lettering(text, face.key, size, (x, y), el.get("fill") or "#000000",
                                 anchor=anchor if anchor in ("middle", "end") else "start",
                                 spacing=spacing)  # fmt: skip
        # Parsed inside an <svg> so the path is in the SVG namespace like its new siblings.
        path = etree.fromstring(f'<svg xmlns="{SVG_NS}">{drawn}</svg>'.encode())[0]
        if el.get("fill") is None:
            del path.attrib["fill"]  # inherit from the group, as the text did
        for attr in _COPY_ATTRS:
            if attr != "fill" and el.get(attr) is not None:
                path.set(attr, el.get(attr))
        el.getparent().replace(el, path)
        changed = True
    return etree.tostring(root, encoding="unicode") if changed else svg


_SHAPES = {"path", "rect", "circle", "ellipse", "polygon", "polyline", "line", "text", "use"}


def _background(root: Any) -> Any | None:
    """The first shape drawn, when it is a rectangle covering (almost) the whole canvas."""
    box = [float(v) for v in _NUM.findall(root.get("viewBox") or "")][:4]
    if len(box) < 4 or box[2] <= 0 or box[3] <= 0:
        return None
    first = next(
        (el for el in root.iter() if isinstance(el.tag, str) and _local(el.tag) in _SHAPES), None
    )
    if first is None or _local(first.tag) != "rect":
        return None
    x, y = _first_number(first.get("x"), 0.0), _first_number(first.get("y"), 0.0)
    w, h = _first_number(first.get("width"), 0.0), _first_number(first.get("height"), 0.0)
    covers = w * h >= 0.9 * box[2] * box[3]
    near = abs(x - box[0]) <= box[2] * 0.05 and abs(y - box[1]) <= box[3] * 0.05
    return first if covers and near else None


def has_background(svg: str) -> bool:
    try:
        return _background(etree.fromstring(svg.encode())) is not None
    except etree.XMLSyntaxError:
        return False


def strip_background(svg: str) -> str:
    """The logo without a canvas-filling background rectangle: a logo must sit on any colour
    (the model sometimes draws a white card behind it, which hid the name on dark versions)."""
    try:
        root = etree.fromstring(svg.encode())
    except etree.XMLSyntaxError:
        return svg
    bg = _background(root)
    if bg is None:
        return svg
    bg.getparent().remove(bg)
    return str(etree.tostring(root, encoding="unicode"))


def svg_texts(svg: str) -> list[str]:
    """Wording drawn with <text>/<tspan> (whitespace-normalised)."""
    try:
        root = etree.fromstring(svg.encode())
    except etree.XMLSyntaxError:
        return []
    out = []
    for el in root.iter():
        if isinstance(el.tag, str) and _local(el.tag) == "text":
            t = " ".join("".join(el.itertext()).split())
            if t:
                out.append(t)
    return out


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().casefold()


def text_matches(svg: str, expected: str) -> Literal["exact", "missing", "mismatch", "paths"]:
    """Does the logo spell `expected` correctly? 'paths' = wording drawn as outlines."""
    texts = svg_texts(svg)
    if not texts:
        return "paths"
    joined = _norm(" ".join(texts))
    target = _norm(expected)
    if target in joined or (joined in target and len(joined) >= len(target) * 0.9):
        return "exact"
    words = set(target.split())
    return "mismatch" if words & set(joined.split()) else "missing"


def render_page(svg: str, size: int) -> str:
    """Trusted wrapper page that centres the (already sanitised) SVG on a transparent canvas."""
    return (
        "<!doctype html><html><head><meta charset='utf-8'><style>"
        "html,body{margin:0;background:transparent}"
        f"body{{width:{size}px;height:{size // 2}px;display:flex;align-items:center;"
        "justify-content:center}"
        f"svg{{width:{int(size * 0.92)}px;height:{int(size * 0.46)}px}}"
        "</style></head><body>" + svg + "</body></html>"
    )


class LogoPrompt:
    """Builds the design brief sent to the model (trusted text only; site text is not sent)."""

    SYSTEM: ClassVar[str] = (
        "You are the lead designer at an internationally known branding studio whose logos sell "
        "for thousands of dollars. You design original logos as clean, valid, self-contained SVG "
        "code: no <script>, no <image>, no <style>, no external fonts or links, no "
        "foreignObject, no CSS @import. Use only basic shapes, paths, gradients and <text>. "
        "Never imitate an existing trademark or famous logo. Return only the JSON object asked "
        "for."
    )

    @classmethod
    def system(cls, *, with_samples: bool) -> str:
        """The brief with our house style, and the note on the attached reference images."""
        from app.services import design_library  # noqa: PLC0415

        parts = [cls.SYSTEM, design_library.HOUSE_STYLE_BRAND]
        if with_samples:
            parts.append(design_library.REFERENCE_NOTE)
        parts.append(
            "Metallic finishes are drawn with linearGradient fills of three or four stops "
            "(for gold: deep amber, bright pale gold, mid gold); shadows and depth with "
            "overlapping shapes, never filters."
        )
        return "\n\n".join(parts)

    @staticmethod
    def task(
        *,
        text: str,
        language: str,
        industry: str,
        style: str,
        style_desc: str,
        colours: list[str],
        fonts: list[str],
        avoid_colours: list[str],
    ) -> str:
        from app.agents.branding import typefaces  # noqa: PLC0415

        palette = ", ".join(colours) if colours else "choose a fitting, accessible palette"
        avoid = ", ".join(avoid_colours) if avoid_colours else "none"
        faces = ", ".join(
            f"'{f.family}' {f.weight}" + (" (capitals only)" if f.caps else "")
            for f in typefaces.FACES.values()
            if f.key not in typefaces.BODY_FACES and f.key != "poppins-medium"
        )
        return (
            f"Design logo concept '{style}' for a {industry.replace('_', ' ')} business.\n"
            f"Style: {style_desc}.\n"
            f"The logo must contain exactly this wording, spelled exactly, as SVG <text>: "
            f'"{text}". Any extra tagline must be in language "{language}".\n'
            f"Existing brand colours to respect: {palette}. "
            f"Existing fonts on their website: {', '.join(fonts) or 'unknown'}.\n"
            f"Avoid looking like competitors whose main colours are: {avoid}.\n"
            f"Typefaces: set every <text> in exactly one of these (font-family and font-weight "
            f"as written; they are installed): {faces}. Choose the one whose character fits this "
            "business; use letter-spacing and size contrast deliberately.\n"
            "Canvas: viewBox 0 0 400 160 (wide). Keep it simple enough to work at 64px wide, "
            "with strong contrast on a white background, and keep everything inside the canvas "
            "with a comfortable margin.\n"
            "Quality bar: it must look like a logo a premium branding studio would charge "
            "thousands for. A distinctive symbol or letterform built from custom paths (not a "
            "stock icon, not clip-art), clever use of negative space or a shared stroke where it "
            "fits, a balanced composition on a clear grid, deliberate spacing and weight "
            "contrast, at most three colours plus a dark neutral. Avoid the clichés: globes, "
            "swooshes, light bulbs, generic houses, gears, plain circles with initials, or the "
            "name in a plain font with a line or dot under it.\n"
            f"Also return mark_svg: a square version (viewBox 0 0 160 160) that is "
            f"{MARK_DESC.get(style, 'the symbol alone')}; it must read clearly at 32px as an "
            "app icon or favicon. Return both SVGs and the metadata."
        )
