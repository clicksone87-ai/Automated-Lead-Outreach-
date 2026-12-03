"""The typefaces bundled with the system (all SIL Open Font License, see fonts/OFL-*.txt).

Logos draw their wording as outlines from these files, so a logo looks the same everywhere, and
the AI-designed website page gets the two it uses embedded, so previews never fall back to the
default system font. Each file holds one weight, subset to the Latin alphabets.
"""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TypeVar

from fontTools.ttLib import TTFont

FONT_DIR = Path(__file__).parent / "fonts"
T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class Face:
    key: str
    file: str
    family: str  # the CSS font-family name
    fallback: str  # generic stack after it
    weight: int
    caps: bool = False  # the font has capitals only

    @property
    def stack(self) -> str:
        return f"'{self.family}', {self.fallback}"


_SANS, _SERIF = "Arial, sans-serif", "Georgia, serif"
FACES: dict[str, Face] = {
    f.key: f
    for f in (
        Face("poppins", "Poppins-Bold.ttf", "Poppins", _SANS, 700),
        Face("poppins-medium", "Poppins-Medium.ttf", "Poppins", _SANS, 500),
        Face("dmserif", "DMSerifDisplay-Regular.ttf", "DM Serif Display", _SERIF, 400),
        Face("montserrat", "Montserrat-ExtraBold.ttf", "Montserrat", _SANS, 800),
        Face("playfair", "PlayfairDisplay-Bold.ttf", "Playfair Display", _SERIF, 700),
        Face("oswald", "Oswald-SemiBold.ttf", "Oswald", "'Arial Narrow', " + _SANS, 600),
        Face("bebas", "BebasNeue-Regular.ttf", "Bebas Neue", "Impact, " + _SANS, 400, caps=True),
        Face("archivo", "ArchivoBlack-Regular.ttf", "Archivo Black", _SANS, 900),
        Face("spacegrotesk", "SpaceGrotesk-Bold.ttf", "Space Grotesk", _SANS, 700),
        Face("fraunces", "Fraunces-SemiBold.ttf", "Fraunces", _SERIF, 600),
        Face("outfit", "Outfit-SemiBold.ttf", "Outfit", _SANS, 600),
        Face("cormorant", "CormorantGaramond-SemiBold.ttf", "Cormorant Garamond", _SERIF, 600),
        Face("josefin", "JosefinSans-Bold.ttf", "Josefin Sans", _SANS, 700),
        Face("abril", "AbrilFatface-Regular.ttf", "Abril Fatface", _SERIF, 400),
        Face("righteous", "Righteous-Regular.ttf", "Righteous", _SANS, 400),
        Face("inter", "Inter-Regular.ttf", "Inter", _SANS, 400),
        Face("inter-semibold", "Inter-SemiBold.ttf", "Inter", _SANS, 600),
        Face("dmsans", "DMSans-Regular.ttf", "DM Sans", _SANS, 400),
    )
}

# Display faces that suit each kind of business; the first trades in a list are the closest fit.
MOODS: dict[str, tuple[str, ...]] = {
    "sturdy": ("montserrat", "oswald", "bebas", "archivo", "spacegrotesk", "poppins"),
    "refined": ("playfair", "cormorant", "dmserif", "fraunces", "josefin", "abril"),
    "friendly": ("outfit", "fraunces", "poppins", "righteous", "josefin", "dmserif"),
    "clinical": ("outfit", "josefin", "spacegrotesk", "montserrat", "dmserif", "poppins"),
}
TRADE_MOOD: dict[str, str] = {
    "plumbing": "sturdy", "electrical": "sturdy", "heating": "sturdy", "fencing": "sturdy",
    "roofing": "sturdy", "building": "sturdy", "auto": "sturdy", "moving": "sturdy",
    "security": "sturdy", "pest": "sturdy", "beauty": "refined", "food": "friendly",
    "garden": "friendly", "cleaning": "friendly", "painting": "friendly",
    "education": "friendly", "dental": "clinical", "health": "clinical",
}  # fmt: skip
BODY_FACES = ("inter", "dmsans")


def mood_of(trade_key: str) -> str:
    return TRADE_MOOD.get(trade_key, "friendly")


def pick(seed: str, options: Sequence[T], salt: str = "") -> T:
    """A stable choice per lead: the same lead always gets the same one, leads differ."""
    n = int(hashlib.sha1(f"{seed}:{salt}".encode(), usedforsecurity=False).hexdigest(), 16)
    return options[n % len(options)]


@lru_cache(maxsize=32)
def font(key: str) -> TTFont:
    return TTFont(FONT_DIR / FACES[key].file)


def covers(key: str, text: str) -> bool:
    cmap = font(key).getBestCmap()
    return all(ch.isspace() or ord(ch) in cmap for ch in text)


def by_family(family: str, weight: int | None = None) -> Face | None:
    """The bundled face for a CSS family name (quotes and case ignored), nearest weight."""
    name = family.split(",", 1)[0].strip().strip("'\"").casefold()
    matches = [f for f in FACES.values() if f.family.casefold() == name]
    if not matches:
        return None
    if weight is None:
        return max(matches, key=lambda f: f.weight)
    return min(matches, key=lambda f: abs(f.weight - weight))


@lru_cache(maxsize=32)
def _data_uri(key: str) -> str:
    data = (FONT_DIR / FACES[key].file).read_bytes()
    return "data:font/ttf;base64," + base64.b64encode(data).decode()


def css_font_faces(keys: list[str]) -> str:
    """@font-face rules embedding the given faces (for a self-contained page)."""
    rules = []
    for key in dict.fromkeys(keys):
        f = FACES[key]
        rules.append(
            f"@font-face{{font-family:'{f.family}';font-weight:{f.weight};font-style:normal;"
            f"font-display:swap;src:url({_data_uri(key)}) format('truetype')}}"
        )
    return "".join(rules)
