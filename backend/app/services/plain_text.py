"""Plain, human punctuation for everything we send.

Long dashes ("—", " – ", " -- ") between clauses are the most recognisable sign of machine-written
text, so they are rewritten as commas no matter what the model returns. The model is also told
to avoid stock phrases; `stock_phrases` finds the English ones so a draft using them is redone.
"""

from __future__ import annotations

import re

_RANGE = re.compile(r"(?<=\d)\s*[–—]\s*(?=\d)")  # 2–3 days → 2-3 days
_LEAD = re.compile(r"(?m)^[ \t]*(?:[–—―]|--)[ \t]*")  # a line starting with a dash
_TRAIL = re.compile(r"[ \t]*(?:[–—―]|--)[ \t]*$", re.M)
_CLAUSE = re.compile(r"[ \t]*[—―][ \t]*|[ \t]+[–][ \t]+|[ \t]+--[ \t]+|(?<=\w)--(?=\w)")
_DOUBLE = re.compile(r",\s*([,.;:!?])")

# Phrases that make an email read as written by a machine or a mass-mailer (English only; the
# prompt asks for the same in every language).
STOCK_PHRASES = (
    "i hope this email finds you well", "i hope this message finds you well",
    "i hope you're doing well", "i hope you are doing well", "i came across", "delve",
    "elevate", "seamless", "game-changer", "game changer", "unlock", "unleash",
    "in today's digital", "digital landscape", "digital age", "next level", "look no further",
    "rest assured", "cutting-edge", "cutting edge", "leverage", "synergy", "empower",
    "tailored solution", "stand out from the crowd", "online presence", "robust",
    "transformative", "harness", "testament to", "navigate the", "embark", "journey",
    "don't hesitate", "do not hesitate", "feel free to", "i wanted to reach out",
    "reaching out", "just wanted to", "touch base", "circle back", "win-win",
)  # fmt: skip


def plain(text: str | None) -> str:
    """`text` without long dashes: clause dashes become commas, range dashes a hyphen."""
    if not text:
        return text or ""
    out = _RANGE.sub("-", text)
    out = _LEAD.sub("", out)
    out = _TRAIL.sub("", out)
    out = _CLAUSE.sub(", ", out)
    out = _DOUBLE.sub(r"\1", out)
    return re.sub(r"[ \t]{2,}", " ", out).strip()


def stock_phrases(*texts: str | None) -> list[str]:
    """The stock phrases found in `texts` (case-insensitive)."""
    joined = " ".join(t or "" for t in texts).casefold().replace("’", "'")
    return [p for p in STOCK_PHRASES if p in joined]
