"""Real photographs for the AI-designed website, from free stock libraries.

Pexels (free licence, no credit required) when PEXELS_API_KEY is set; otherwise Openverse,
which needs no account and is searched for commercially usable photos (CC0 and public domain
first, CC BY with a credit line in the footer). Each photo is checked (a real colour photo, big
enough, wide enough for the hero), resized and saved inside the preview, so the page never
loads anything from outside. Search results are cached, so leads of the same trade cost no
extra searches.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from PIL import Image, ImageChops, ImageStat
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.fetcher import FetchError, SafeFetcher
from app.policy.network import is_blocked_ip

logger = logging.getLogger(__name__)
Image.MAX_IMAGE_PIXELS = 80_000_000

OPENVERSE = "https://api.openverse.org/v1/images/"
OPENVERSE_SOURCES = "rawpixel,stocksnap"
PIXABAY = "https://pixabay.com/api/"
POLLINATIONS = "https://image.pollinations.ai/prompt/"
PEXELS = "https://api.pexels.com/v1/search"
UA = "ClicksoneLeads/1.0 (website previews)"
NO_CREDIT = {"cc0", "pdm", "pexels", "pixabay", "generated"}
CACHE_TTL = timedelta(days=30)
MAX_BYTES = 12_000_000
SLOTS = ("hero", "work", "detail", "space")
WIDTH = {"hero": 1800, "work": 1200, "detail": 1000, "space": 1400}

# What to look for per trade, per place on the page (the first query that finds a good photo
# wins; the choice among results differs per lead).
QUERIES: dict[str, dict[str, tuple[str, ...]]] = {
    "plumbing": {"hero": ("bathroom", "modern bathroom"), "work": ("plumber", "worker tools"),
                 "detail": ("faucet", "pipes"), "space": ("kitchen", "bathroom sink")},
    "heating": {"hero": ("cozy living room", "cozy home"), "work": ("worker tools", "handyman"),
                "detail": ("thermostat", "radiator"), "space": ("living room", "cozy home")},
    "electrical": {"hero": ("living room lamp", "modern living room"), "work": ("electrician", "worker tools"),
                   "detail": ("light bulb", "electrical"), "space": ("living room", "kitchen")},
    "roofing": {"hero": ("house roof", "house exterior"), "work": ("construction worker", "worker tools"),
                "detail": ("roof tiles", "roof"), "space": ("house exterior", "house")},
    "building": {"hero": ("house exterior", "modern house"), "work": ("construction worker", "builder"),
                 "detail": ("construction tools", "worker tools"), "space": ("modern interior", "kitchen")},
    "fencing": {"hero": ("garden fence", "backyard"), "work": ("carpenter", "woodworking"),
                "detail": ("wooden fence", "wood"), "space": ("backyard", "garden")},
    "garden": {"hero": ("garden", "backyard"), "work": ("gardener", "gardening"),
               "detail": ("flowers", "plants"), "space": ("lawn", "garden path")},
    "cleaning": {"hero": ("clean living room", "bright interior"), "work": ("cleaning", "housekeeping"),
                 "detail": ("cleaning supplies", "spray bottle"), "space": ("kitchen", "bedroom")},
    "pest": {"hero": ("house exterior", "clean home"), "work": ("worker tools", "technician"),
             "detail": ("garden", "house"), "space": ("kitchen", "living room")},
    "food": {"hero": ("restaurant", "food"), "work": ("chef", "cooking"),
             "detail": ("coffee", "fresh food"), "space": ("cafe", "restaurant table")},
    "dental": {"hero": ("dentist", "smile"), "work": ("dental", "doctor"),
               "detail": ("toothbrush", "dental"), "space": ("clinic", "waiting room")},
    "beauty": {"hero": ("beauty salon", "hair salon"), "work": ("hairdresser", "beauty"),
               "detail": ("cosmetics", "makeup"), "space": ("salon", "spa")},
    "auto": {"hero": ("car", "garage"), "work": ("mechanic", "car repair"),
             "detail": ("car engine", "tire"), "space": ("car", "garage")},
    "painting": {"hero": ("living room", "interior design"), "work": ("painter", "painting wall"),
                 "detail": ("paint brush", "paint roller"), "space": ("bedroom", "living room")},
    "security": {"hero": ("front door", "house exterior"), "work": ("security camera", "locksmith"),
                 "detail": ("door lock", "keys"), "space": ("front door", "house")},
    "moving": {"hero": ("moving boxes", "delivery"), "work": ("movers", "boxes"),
               "detail": ("cardboard boxes", "packing"), "space": ("empty room", "new home")},
    "health": {"hero": ("clinic", "health care"), "work": ("doctor", "nurse"),
               "detail": ("stethoscope", "medicine"), "space": ("clinic", "waiting room")},
    "education": {"hero": ("classroom", "students"), "work": ("teacher", "studying"),
                  "detail": ("books", "notebook"), "space": ("library", "classroom")},
    "generic": {"hero": ("modern office", "office"), "work": ("team meeting", "business"),
                "detail": ("workspace", "desk"), "space": ("office interior", "shop")},
}  # fmt: skip


@dataclass(frozen=True, slots=True)
class Photo:
    slot: str
    file: str  # path inside the preview, e.g. images/hero.jpg
    alt: str
    width: int
    height: int
    license: str
    credit: str  # "" when the licence needs none


async def _allowed(url: str) -> bool:
    """Only public hosts (the same address rules as every other fetch)."""
    try:
        SafeFetcher.validate_url(url)
        host = urlsplit(url).hostname or ""
        infos = await asyncio.get_running_loop().getaddrinfo(host, 443)
    except (FetchError, OSError):
        return False
    return bool(infos) and not any(is_blocked_ip(str(i[4][0])) for i in infos)


async def _search(
    client: httpx.AsyncClient, session: AsyncSession, query: str, *, wide: bool, provider: str,
    api_key: str = "",
) -> list[dict[str, Any]]:  # fmt: skip
    """Candidates for one query from one library (cached), each {url, alt, license, credit}."""
    from app.services import cache  # noqa: PLC0415

    key = cache.make_key("stock", {"p": provider, "q": query, "wide": wide, "v": 2})
    hit = await cache.get(session, key)
    if hit is not None:
        return list(hit.get("items", []))
    items: list[dict[str, Any]] = []
    try:
        if provider == "pexels":
            r = await client.get(PEXELS, headers={"Authorization": api_key}, params={
                "query": query, "per_page": 15, "orientation": "landscape" if wide else "",
            })  # fmt: skip
            r.raise_for_status()
            items = [{"url": p["src"]["large2x"], "alt": p.get("alt") or query,
                      "license": "pexels", "credit": ""} for p in r.json().get("photos", [])]  # fmt: skip
        elif provider == "pixabay":
            # Pixabay asks for its results to be cached (they are) and its images downloaded
            # to our own server rather than linked (they are saved inside the preview).
            r = await client.get(PIXABAY, params={
                "key": api_key, "q": query, "image_type": "photo", "safesearch": "true",
                "per_page": 20, "min_width": 1200, "order": "popular",
                **({"orientation": "horizontal"} if wide else {}),
            })  # fmt: skip
            r.raise_for_status()
            items = [{"url": p["largeImageURL"], "alt": p.get("tags") or query,
                      "license": "pixabay", "credit": ""} for p in r.json().get("hits", [])]  # fmt: skip
        else:
            # Only the curated stock collections: open searches across every source returned
            # loosely matched pictures (a jet for "technician", a basket for "radiator").
            r = await client.get(OPENVERSE, params={
                "q": query, "license_type": "commercial", "category": "photograph",
                "source": OPENVERSE_SOURCES, "size": "large", "mature": "false", "page_size": 20,
                **({"aspect_ratio": "wide"} if wide else {}),
            })  # fmt: skip
            r.raise_for_status()
            for p in r.json().get("results", []):
                lic = str(p.get("license", "")).lower()
                credit = "" if lic in NO_CREDIT else (
                    f'"{p.get("title") or "Photo"}" by {p.get("creator") or "unknown"} '
                    f"({p.get('license', '').upper()} {p.get('license_version') or ''})".strip()
                )  # fmt: skip
                items.append({"url": p["url"], "alt": p.get("title") or query, "license": lic,
                              "credit": credit})  # fmt: skip
            items.sort(key=lambda i: i["license"] not in NO_CREDIT)  # no credit needed first
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        logger.info("stock photo search %r failed: %s", query, exc)
        return []
    await cache.put(session, key, "stock", {"items": items}, ttl=CACHE_TTL)
    return items


def _usable(data: bytes, *, wide: bool) -> Image.Image | None:
    """A real, colourful photo of a scene, big enough (and landscape for the hero)."""
    try:
        with Image.open(io.BytesIO(data)) as src:
            im = src.convert("RGB")
    except (OSError, ValueError):
        return None
    if im.width < 900 or (wide and im.width < im.height * 1.3):
        return None
    small = im.resize((48, 48))
    if ImageStat.Stat(small.convert("HSV")).mean[1] < 28:  # black and white or washed out
        return None
    # Colourfulness (spread of the red-green and yellow-blue opponents): sepia and faded old
    # prints have colour but almost no spread.
    r, g, b = small.split()
    rg = ImageStat.Stat(ImageChops.subtract(r, g, 1, 128)).stddev[0]
    yb = ImageStat.Stat(ImageChops.subtract(ImageChops.add(r, g, 2), b, 1, 128)).stddev[0]
    if (rg * rg + yb * yb) ** 0.5 < 12:
        return None
    # Share of near-white pixels (every channel above 235).
    darkest = ImageChops.darker(ImageChops.darker(r, g), b)
    if sum(darkest.histogram()[236:]) / (48 * 48) > 0.5:  # a cut-out or clip art on white
        return None
    return im


def _save(im: Image.Image, path: Path, width: int) -> tuple[int, int]:
    if im.width > width:
        im = im.resize((width, int(im.height * width / im.width)), Image.Resampling.LANCZOS)
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, "JPEG", quality=82, optimize=True, progressive=True)
    return im.width, im.height


@dataclass(slots=True)
class _Candidate:
    image: Image.Image
    url: str
    item: dict[str, Any]


# A judge looks at one contact sheet of the candidates (numbered per place on the page) and
# returns, per slot, the number of the photo that fits the business best (0 = none fits).
Judge = Callable[[bytes, dict[str, int]], Awaitable[dict[str, int]]]
PER_SLOT = 4  # candidates the judge compares for each place on the page


def contact_sheet(candidates: dict[str, list[_Candidate]]) -> bytes:
    """One image: a row per slot, the candidates numbered 1..n, labelled "hero 1" etc."""
    from PIL import ImageDraw  # noqa: PLC0415

    tw, th, pad = 320, 200, 26
    rows = [s for s in SLOTS if candidates.get(s)]
    sheet = Image.new("RGB", (PER_SLOT * (tw + 8) + 8, len(rows) * (th + pad + 8) + 8), "white")
    draw = ImageDraw.Draw(sheet)
    for y, slot in enumerate(rows):
        for x, cand in enumerate(candidates[slot]):
            thumb = cand.image.copy()
            thumb.thumbnail((tw, th))
            left, top = 8 + x * (tw + 8), 8 + y * (th + pad + 8)
            draw.text((left, top), f"{slot} {x + 1}", fill="black")
            sheet.paste(thumb, (left, top + pad - 8))
    buf = io.BytesIO()
    sheet.save(buf, "JPEG", quality=80)
    return buf.getvalue()


async def photos_for(
    session: AsyncSession, site: Path, *, trade_key: str, seed: str, pexels_key: str = "",
    pixabay_key: str = "", client: httpx.AsyncClient | None = None, judge: Judge | None = None,
) -> list[Photo]:  # fmt: skip
    """Up to four photos (hero, work, detail, space) saved in `site`/images; fewer (or none)
    when the libraries have nothing suitable. With a judge, a vision model picks the photo
    that really fits each place among a few candidates. Never raises: a page without photos
    still works."""
    queries = QUERIES.get(trade_key, QUERIES["generic"])
    own = client is None
    http = client or httpx.AsyncClient(
        timeout=httpx.Timeout(30, connect=10), headers={"User-Agent": UA}, follow_redirects=True
    )
    libraries = [(p, k) for p, k in (("pexels", pexels_key), ("pixabay", pixabay_key)) if k]
    libraries.append(("openverse", ""))
    candidates: dict[str, list[_Candidate]] = {}
    used: set[str] = set()
    try:
        for slot in SLOTS:
            wide = slot == "hero"
            want = PER_SLOT if judge else 1
            found: list[_Candidate] = []
            for query in queries.get(slot, ()):
                items: list[dict[str, Any]] = []
                for provider, api_key in libraries:  # the first library with results
                    items = await _search(http, session, query, wide=wide, provider=provider,
                                          api_key=api_key)  # fmt: skip
                    if items:
                        break
                items = [i for i in items if i["url"] not in used]
                # a stable choice per lead among the results, so leads differ
                items.sort(key=lambda i: hashlib.sha1(f"{seed}:{i['url']}".encode(),
                                                      usedforsecurity=False).hexdigest())  # fmt: skip
                items.sort(key=lambda i: i["license"] not in NO_CREDIT)
                found += await _good(http, items[:8], wide=wide, limit=want - len(found))
                if len(found) >= want:
                    break
            if not found:  # no stock photo fits: a generated scene of the trade instead
                found = await _generated(http, trade_key, slot, seed)
            if found:
                candidates[slot] = found
                used.update(c.url for c in found)  # never the same photo in two places
    finally:
        if own:
            await http.aclose()
    picks = dict.fromkeys(candidates, 1)
    if judge and candidates:
        try:
            chosen = await judge(
                contact_sheet(candidates), {s: len(c) for s, c in candidates.items()}
            )
            picks = {
                s: n for s, n in chosen.items() if s in candidates and 0 <= n <= len(candidates[s])
            }
        except Exception as exc:
            logger.info("photo judge unavailable, using the first candidates: %s", exc)
    out: list[Photo] = []
    for slot, number in picks.items():
        if number == 0:
            continue  # nothing suitable for this place
        cand = candidates[slot][number - 1]
        rel = f"images/{slot}.jpg"
        w, h = await asyncio.to_thread(_save, cand.image, site / rel, WIDTH[slot])
        item = cand.item
        out.append(Photo(slot, rel, str(item.get("alt") or slot)[:120], w, h,
                         str(item["license"]), str(item.get("credit", ""))))  # fmt: skip
    return sorted(out, key=lambda p: SLOTS.index(p.slot))


async def _good(
    http: httpx.AsyncClient, items: list[dict[str, Any]], *, wide: bool, limit: int
) -> list[_Candidate]:
    """Up to `limit` downloaded photos that pass the checks."""
    out: list[_Candidate] = []
    for item in items:
        if len(out) >= limit:
            break
        url = str(item["url"])
        if not await _allowed(url):
            continue
        try:
            r = await http.get(url)
        except httpx.HTTPError:
            continue
        if r.status_code != 200 or len(r.content) > MAX_BYTES:
            continue
        im = await asyncio.to_thread(_usable, r.content, wide=wide)
        if im is not None:
            out.append(_Candidate(im, url, item))
    return out


SCENE = {
    "hero": "an inviting, finished result of their work in a bright modern home",
    "work": "close view of hands and professional tools doing the work, faces not shown",
    "detail": "a detailed close-up of the equipment or material of the trade",
    "space": "a calm, finished modern room or building showing the result",
}


async def _generated(
    http: httpx.AsyncClient, trade_key: str, slot: str, seed: str
) -> list[_Candidate]:
    """One generated scene photo (Pollinations, free, no key) for a place no stock photo fits;
    no text or recognisable faces, so it never pretends to show the business's own staff."""
    trade = trade_key.replace("_", " ") if trade_key != "generic" else "local service"
    prompt = (
        f"Professional editorial photograph for a {trade} business website, {SCENE[slot]}, "
        "natural light, realistic, high detail, no text, no logos, no watermark"
    )
    width, height = (1600, 900) if slot == "hero" else (1200, 900)
    number = int(hashlib.sha1(f"{seed}:{slot}".encode(), usedforsecurity=False).hexdigest()[:6], 16)
    url = (
        f"{POLLINATIONS}{quote(prompt)}?width={width}&height={height}&nologo=true"
        f"&seed={number}&model=flux"
    )
    item = {"url": url, "alt": f"{trade} {slot}", "license": "generated", "credit": ""}
    try:
        r = await http.get(url, timeout=httpx.Timeout(90, connect=10))
    except httpx.HTTPError as exc:
        logger.info("generated photo for %s unavailable: %s", slot, exc)
        return []
    im = (
        await asyncio.to_thread(_usable, r.content, wide=slot == "hero")
        if r.status_code == 200
        else None
    )
    return [_Candidate(im, url, item)] if im is not None else []
