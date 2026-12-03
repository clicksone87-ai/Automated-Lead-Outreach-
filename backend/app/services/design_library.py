"""Our studio's own past work, used as design references for every logo and website.

The samples (brand boards, logo mockups and website screenshots) are private: they live in
DESIGN_LIBRARY_DIR, which is never committed. `build` turns the raw sample folders into small
reference images plus an index (dark or light, colourful or calm), and `categories.json` in the
library files each sample under a category (brand: luxury, bold, fresh, tech, corporate;
websites: clean, dark, bold-colour, warm, people). Each design request sends two references
from the categories that suit the lead's trade (one from the closest, one from the next) with
the house style below, so any design model, free or paid, aims at the same level and look as
our designers' work, and leads of the same trade still get different references. Nothing from a sample is
copied: the model is told to match the craft, never the names, text or exact layouts.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from functools import lru_cache
from itertools import zip_longest
from pathlib import Path
from typing import Literal

from PIL import Image, ImageStat

logger = logging.getLogger(__name__)
Image.MAX_IMAGE_PIXELS = None  # full-page website screenshots are very tall

Kind = Literal["brand", "website"]
INDEX = "index.json"
IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".webp")
BRAND_BOX = 1400  # longest side of a brand reference
WEB_WIDTH = 1280  # website references: the top of the page (hero and the next section)
WEB_RATIO = 1.4  # crop height = width x this
TALL = 2.6  # an image this much taller than wide is a full web page, wherever it was filed

HOUSE_STYLE_BRAND = (
    "HOUSE STYLE (from our studio's past brand work): premium identities that look expensive. "
    "Either an emblem or monogram built from the interlocking initials, often merged with one "
    "simple symbol of the trade, with the name as a refined wordmark beneath or beside it "
    "(generous letter-spacing, a small tagline line); or a bold wordmark with a custom cut, "
    "slant or ligature. Three moods we use: luxury (metallic gold or champagne gradients on "
    "matte black, deep green or navy, elegant serif or spaced sans), bold (heavy italic sans, "
    "speed cuts and angled shapes in red, orange or electric blue on black) and fresh (friendly "
    "rounded type, a bright confident palette, a playful symbol). Strong silhouette, perfect "
    "symmetry or a deliberate grid, crisp at app-icon size, equally good on dark and light."
)
HOUSE_STYLE_WEB = (
    "HOUSE STYLE (from our studio's past websites): premium modern landing pages. A large, "
    "tight headline (letter-spacing about -0.02em, line-height about 1.05) with one key phrase "
    "set on a soft rounded highlight or in the brand colour; a short supporting line; one pill "
    "primary button and one quiet secondary button. Hero: headline beside or above a rich "
    "visual built from layered floating cards (rounded 16-24px, white or glass panels, soft "
    "real shadows) that show the business's real services, area and contact, never invented "
    "numbers. Backgrounds: crisp white or very light grey with one soft blurred glow of the "
    "brand colours behind the hero, or a deep navy or charcoal base lit by the brand colour; "
    "one full-width band in the brand colour for rhythm. Sticky navigation with the logo left, "
    "four or five links and a pill button right. Services in a bento grid of different card "
    "sizes with icons in tinted rounded squares. Generous spacing (96-128px between sections), "
    "a 1200px container, thin 1px borders, line icons, a dark multi-column footer."
)
REFERENCE_NOTE = (
    "The attached images are examples of our studio's own past work. Match their level of "
    "craft, polish, composition and detail for this business. Never copy their names, text, "
    "logos, products or exact layouts: design something new that would sit naturally in the "
    "same portfolio."
)


CATEGORIES = "categories.json"  # sample file name -> category; edit it to move a sample
# Which categories of our past work suit each kind of business (the trade's mood), closest
# first. Brand: luxury, bold, fresh, tech, corporate. Websites: clean, dark, bold-colour,
# warm, people.
BRAND_FOR_MOOD: dict[str, tuple[str, ...]] = {
    "sturdy": ("bold", "luxury", "corporate"),
    "refined": ("luxury", "fresh"),
    "friendly": ("fresh", "corporate", "luxury"),
    "clinical": ("corporate", "fresh", "tech"),
}
WEB_FOR_MOOD: dict[str, tuple[str, ...]] = {
    "sturdy": ("people", "bold-colour", "clean"),
    "refined": ("warm", "clean", "people"),
    "friendly": ("warm", "people", "bold-colour"),
    "clinical": ("clean", "people"),
}


@dataclass(frozen=True, slots=True)
class Sample:
    file: str
    kind: Kind
    tone: Literal["dark", "light"]
    colourful: bool
    category: str = "general"


def _kind(folder_kind: Kind, width: int, height: int) -> Kind:
    return "website" if height / max(1, width) >= TALL else folder_kind


def _reference(path: Path, kind: Kind) -> Image.Image:
    with Image.open(path) as src:
        im = src.convert("RGB")
    if kind == "website":
        crop = min(im.height, int(im.width * WEB_RATIO))
        im = im.crop((0, 0, im.width, crop))
        if im.width > WEB_WIDTH:
            im = im.resize(
                (WEB_WIDTH, int(im.height * WEB_WIDTH / im.width)), Image.Resampling.LANCZOS
            )
    else:
        im.thumbnail((BRAND_BOX, BRAND_BOX), Image.Resampling.LANCZOS)
    return im


def _describe(im: Image.Image) -> tuple[Literal["dark", "light"], bool]:
    small = im.resize((64, 64))
    lum = ImageStat.Stat(small.convert("L")).mean[0]
    sat = ImageStat.Stat(small.convert("HSV")).mean[1]
    return ("dark" if lum < 110 else "light"), sat > 70


def build(sources: dict[Kind, Path], library: Path) -> dict[str, int]:
    """(Re)build the library from the raw sample folders: one small JPEG per sample and the
    index. Unchanged samples are not processed again."""
    library.mkdir(parents=True, exist_ok=True)
    old = {s["file"]: s for s in json.loads((library / INDEX).read_text("utf-8"))} if (
        library / INDEX
    ).exists() else {}  # fmt: skip
    samples: list[dict[str, object]] = []
    counts = {"brand": 0, "website": 0, "new": 0}
    for folder_kind, folder in sources.items():
        if not folder.is_dir():
            logger.warning("design samples folder missing: %s", folder)
            continue
        for path in sorted(p for p in folder.rglob("*") if p.suffix.lower() in IMAGE_TYPES):
            digest = hashlib.sha1(
                f"{path.name}:{path.stat().st_size}".encode(), usedforsecurity=False
            ).hexdigest()[:12]
            name = f"{digest}.jpg"
            if name in old and (library / name).exists():
                samples.append(old[name])
                counts[str(old[name]["kind"])] += 1
                continue
            try:
                with Image.open(path) as probe:
                    kind = _kind(folder_kind, probe.width, probe.height)
                im = _reference(path, kind)
            except (OSError, ValueError) as exc:
                logger.warning("design sample skipped (%s): %s", path.name, exc)
                continue
            tone, colourful = _describe(im)
            im.save(library / name, "JPEG", quality=86, optimize=True, progressive=True)
            samples.append({"file": name, "kind": kind, "tone": tone, "colourful": colourful,
                            "source": path.name})  # fmt: skip
            counts[kind] += 1
            counts["new"] += 1
    (library / INDEX).write_text(json.dumps(samples, indent=1), "utf-8")
    _load.cache_clear()
    return counts


def summary(library: Path) -> dict[str, int]:
    """How many samples each kind and category holds (for the build command's report)."""
    out: dict[str, int] = {}
    for s in load(library):
        key = f"{s.kind}:{s.category}"
        out[key] = out.get(key, 0) + 1
    return dict(sorted(out.items()))


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def load(library: Path) -> tuple[Sample, ...]:
    """The library's samples; re-read when the index or the category file changes."""
    return _load(library, _mtime(library / INDEX), _mtime(library / CATEGORIES))


@lru_cache(maxsize=8)
def _load(library: Path, _index_mtime: float, _categories_mtime: float) -> tuple[Sample, ...]:
    index = library / INDEX
    if not index.exists():
        return ()
    try:
        rows = json.loads(index.read_text("utf-8"))
        cats = (
            json.loads((library / CATEGORIES).read_text("utf-8"))
            if (library / CATEGORIES).exists()
            else {}
        )
    except (OSError, ValueError) as exc:
        logger.warning("design library unreadable: %s", exc)
        return ()
    return tuple(
        Sample(
            str(r["file"]),
            r["kind"],
            r["tone"],
            bool(r["colourful"]),
            str(cats.get(str(r.get("source", "")), "general")),
        )
        for r in rows
        if (library / str(r["file"])).exists()
    )


def references(
    library: Path, kind: Kind, seed: str, *, categories: tuple[str, ...] = (),
    tone: str | None = None, count: int = 2,
) -> list[bytes]:  # fmt: skip
    """`count` reference images for one lead: of the given kind, from the categories that
    suit the business (closest first, then the next), otherwise by tone. The choice is stable
    per lead, so its redesigns stay consistent, and differs between leads, so designs vary."""

    def rank(s: Sample) -> str:
        return hashlib.sha1(f"{seed}:{s.file}".encode(), usedforsecurity=False).hexdigest()

    pool = [s for s in load(library) if s.kind == kind]
    groups = [sorted((s for s in pool if s.category == c), key=rank) for c in categories]
    groups = [g for g in groups if g]
    if groups:  # one from the closest category, one from the next, and so on
        chosen = [s for row in zip_longest(*groups) for s in row if s is not None]
    else:
        chosen = sorted(([s for s in pool if s.tone == tone] or pool) if tone else pool, key=rank)
    out: list[bytes] = []
    for s in chosen[:count]:
        try:
            out.append((library / s.file).read_bytes())
        except OSError:
            continue
    return out
