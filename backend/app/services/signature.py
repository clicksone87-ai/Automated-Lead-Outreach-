"""Sign-offs and signatures are written by code, never by the model.

The model sometimes signed as an invented person ("Alex", "Jan Novák") or left placeholders
("[Your Name]"). The closing phrase now comes from this list, the sender's real name and
business are added by the template (emails) or here (comments, DMs, contact forms), and any
placeholder or model-written signature is removed.
"""

from __future__ import annotations

import re

SIGNOFFS = {
    "en": "Kind regards,",
    "de": "Viele Grüße",
    "fr": "Cordialement,",
    "es": "Un saludo,",
    "it": "Cordiali saluti,",
    "nl": "Met vriendelijke groet,",
    "pt": "Com os melhores cumprimentos,",
    "pl": "Pozdrawiam,",
    "sv": "Vänliga hälsningar,",
    "da": "Venlig hilsen",
    "nb": "Vennlig hilsen",
    "fi": "Ystävällisin terveisin,",
    "cs": "S pozdravem,",
    "ro": "Cu stimă,",
    "el": "Με εκτίμηση,",
    "hu": "Üdvözlettel,",
}

_PLACEHOLDER = re.compile(
    r"[ \t]*\[[^\]\n]{2,40}\]|\bYour (?:Name|Company(?: Name)?|Business Name)\b", re.I
)
_CLOSERS = (
    r"best(?: regards| wishes)?|kind regards|warm(?:est)? regards|regards|cheers|thanks|"
    r"many thanks|thank you|sincerely|yours sincerely|mit freundlichen grüßen|viele grüße|"
    r"liebe grüße|cordialement|bien à vous|un saludo|saludos|atentamente|cordiali saluti|"
    r"met vriendelijke groet(?:en)?|com os melhores cumprimentos|cumprimentos|pozdrawiam|"
    r"vänliga hälsningar|venlig hilsen|vennlig hilsen|s pozdravem|cu stimă|üdvözlettel|"
    r"ystävällisin terveisin|με εκτίμηση"
)
# A closing at the end ("... Best regards, Alex"): a closer, then at most a short name line or
# two without a full stop ("Thank you for your time." is a sentence, not a signature).
_SIGN_BLOCK = re.compile(
    rf"(?:(?<=[.!?…])|\n)\s*[-—–]?\s*(?:{_CLOSERS})\b[ \t]*[,!]?(?:\s+[^.?!\n]{{0,60}}){{0,3}}\s*$",
    re.I,
)
# A bare dash signature: "— Alex" / "- The Design Team"
_DASH_SIGN = re.compile(r"(?:(?<=[.!?…])|\n)\s*[—–-]\s*[^.?!\n]{0,60}\s*$")


_CLOSING_ONLY = re.compile(rf"\s*(?:{_CLOSERS})\s*[,!.]?\s*", re.I)


def is_closing_only(text: str) -> bool:
    """A closing phrase with no name or placeholder after it."""
    return not text.strip() or _CLOSING_ONLY.fullmatch(text) is not None


# The tail an older version of `signed` added ("— Sender", optional website line).
_OLD_TAIL = re.compile(r"(?:\n[ \t]*)+— [^\n]{1,60}(?:\n[ \t]*https?://\S+)?\s*$")


def _own_tail(sender: str) -> re.Pattern[str]:
    """The tail `signed` adds (sender line, optional website line), so signing twice adds one."""
    return re.compile(rf"(?:\n[ \t]*)+{re.escape(sender)}(?:\n[ \t]*https?://\S+)?\s*$")


def signoff(language: str | None) -> str:
    return SIGNOFFS.get((language or "en").split("-")[0].lower(), SIGNOFFS["en"])


def clean(text: str | None) -> str:
    """Without placeholders and without a closing or signature the model added."""
    out = _PLACEHOLDER.sub("", text or "").strip()
    for _ in range(2):
        out = _SIGN_BLOCK.sub("", out).strip()
        out = _DASH_SIGN.sub("", out).strip()
    out = re.sub(r"[ \t]+([,.!?])", r"\1", out)
    return re.sub(r"[ \t]{2,}", " ", out)


def signed(
    text: str | None, *, sender: str, url: str = "", limit: int = 700, extra: str = ""
) -> str:
    """A hand-sent message ending with `extra` (the offer) and the real sender (and website),
    within `limit`; when it is too long the model's text is shortened, never `extra`."""
    tail = (f"\n\n{extra}" if extra else "") + "\n\n" + sender + (f"\n{url}" if url else "")
    body = _OLD_TAIL.sub("", text or "")
    if sender:
        body = _own_tail(sender).sub("", body)
    if extra:
        body = body.replace(extra, "")
    body = clean(body)
    room = limit - len(tail)
    if len(body) > room:
        cut = body[:room]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        body = cut[: end + 1] if end > room // 2 else cut.rsplit(" ", 1)[0] + "…"
    return body + tail
