"""The trade a business is in, read from its own name and words.

A broad category such as `home_services` covers fencers, roofers and plumbers alike, so it never
decides the trade on its own: guessing from it put "Plumber" on a fencing company's preview.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class Trade:
    key: str  # logo symbol
    label: str  # short English logo tagline ("" = none)
    noun: str  # how the page names the trade ("" = unknown)


# Checked in order, so specific trades come before the catch-all building row.
TRADE_WORDS: tuple[tuple[str, str, str, str], ...] = (
    ("plumbing", "Plumbing", "Plumbing", r"plumb|plomb|klempner|idraulic|fontaner|loodgiet|drain"),
    ("electrical", "Electrical", "Electrical", r"electr|elektr|électr|elettric|solar"),
    ("heating", "Heating", "Heating", r"heat|boiler|hvac|chauffage|heizung|climat|air con"),
    ("fencing", "Fencing", "Fencing", r"fenc|zaun|clôture|clotur|vallad"),
    ("roofing", "Roofing", "Roofing", r"roof|dachdeck|toitur|couvreur|tejad"),
    (
        "garden",
        "Gardens",
        "Gardening",
        r"garden|landscap|lawn|tree|jardin|garten|tuin|florist|flower|fleur|blumen|floris",
    ),
    ("cleaning", "Cleaning", "Cleaning", r"clean|nettoy|reinig|limpie|pulizi|hygien"),
    ("pest", "Pest control", "Pest control", r"\bpest|vermin|termite|rodent"),
    ("building", "Interiors", "Kitchens & bathrooms", r"kitchen fit|bathroom"),
    (
        "food",
        "Kitchen",
        "Restaurant",
        r"restaurant|cafe|café|bistro|pizz|bakery|boulang|bar\b|kitchen|catering|food",
    ),
    ("dental", "Dental", "Dental care", r"dental|dentist|zahn|denti"),
    ("beauty", "Studio", "Beauty", r"salon|beauty|hair|barber|coiff|spa\b|nail|friseur"),
    ("auto", "Motors", "Car services", r"\bauto|garage|\bcar\b|motor|tyre|vehicle|mechanic"),
    ("painting", "Decorating", "Painting & decorating", r"paint|decor|peint|maler|pittur"),
    ("security", "Security", "Security", r"secur|lock|alarm|guard"),
    ("moving", "Logistics", "Removals", r"moving|removal|transport|logistic|courier|umzug"),
    ("health", "Health", "Health", r"health|clinic|pharm|veterin|physio|medical|therap"),
    ("education", "Academy", "Education", r"school|academy|tutor|training|college|institut"),
    (
        "building",
        "Building",
        "Building",
        r"build|construct|carpent|joiner|window|door|floor|tiling|tiler|plaster|scaffold|"
        r"paving|handyman|renovat|contractor|property|maçon|bauunter",
    ),
)
_COMPILED = tuple((key, label, noun, re.compile(rx)) for key, label, noun, rx in TRADE_WORDS)

# Categories too broad to name a trade: the symbol fits all of them, the words would not.
BROAD: dict[str, Trade] = {"home_services": Trade("building", "", "Home services")}


def _match(text: str) -> Trade | None:
    lowered = text.casefold()
    for key, label, noun, rx in _COMPILED:
        if rx.search(lowered):
            return Trade(key, label, noun)
    return None


def trade_of(name: str, industry: str, words: Iterable[str] = ()) -> Trade:
    """The business's own name first, then its own words (services, headline), then the
    industry only when that is specific."""
    for text in (name, *words):
        found = _match(text or "")
        if found:
            return found
    # The branding agent passes "home_services <brand name>", so look at each word.
    broad = next((BROAD[w] for w in (industry or "").split() if w in BROAD), None)
    if broad:
        return broad
    found = _match(industry or "")
    if found:
        return Trade(found.key, found.label, industry.replace("_", " ").capitalize())
    return Trade("generic", "", industry.replace("_", " ").capitalize())
