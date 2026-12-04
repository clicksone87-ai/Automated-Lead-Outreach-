"""Real photos for the AI website: suitable colour photos are found, saved inside the preview
and credited when their licence asks for it. No live calls."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from PIL import Image

from app.services import cache, stock_photos


def _jpeg(colour: str, size: tuple[int, int] = (1600, 1000)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, colour).save(buf, "JPEG")
    return buf.getvalue()


def _scene(size: tuple[int, int] = (1600, 1000)) -> bytes:
    """A colourful 'photo': bands of different colours (a real scene has colour spread)."""
    from PIL import ImageDraw  # noqa: PLC0415

    im = Image.new("RGB", size, "#c2410c")
    draw = ImageDraw.Draw(im)
    for i, colour in enumerate(("#1d4ed8", "#16a34a", "#facc15", "#7c3aed")):
        draw.rectangle(
            (i * size[0] // 4, size[1] // 2, (i + 1) * size[0] // 4, size[1]), fill=colour
        )
    buf = io.BytesIO()
    im.save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture
def offline(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    store: dict[str, Any] = {}

    async def get(session: Any, key: str) -> Any:
        return store.get(key)

    async def put(session: Any, key: str, provider: str, value: Any, **k: Any) -> None:
        store[key] = value

    async def allowed(url: str) -> bool:
        return True

    monkeypatch.setattr(cache, "get", get)
    monkeypatch.setattr(cache, "put", put)
    monkeypatch.setattr(stock_photos, "_allowed", allowed)
    return store


def _openverse(request: httpx.Request) -> httpx.Response:
    if request.url.host == "api.openverse.org":
        q = request.url.params["q"]
        return httpx.Response(200, json={"results": [
            {"url": f"https://img.example/{q}/grey.jpg", "title": "Old photo", "license": "cc0"},
            {"url": f"https://img.example/{q}/colour.jpg", "title": f"{q} photo",
             "creator": "Ann", "license": "by", "license_version": "2.0"},
        ]})  # fmt: skip
    if request.url.path.endswith("grey.jpg"):
        return httpx.Response(200, content=_jpeg("#808080"))
    return httpx.Response(200, content=_scene())


async def test_colour_photos_are_saved_in_the_preview_with_credits(
    tmp_path: Path, offline: dict[str, Any]
) -> None:
    client = httpx.AsyncClient(transport=httpx.MockTransport(_openverse))
    photos = await stock_photos.photos_for(None, tmp_path, trade_key="heating", seed="lead-1",  # type: ignore[arg-type]
                                           client=client)  # fmt: skip
    assert [p.slot for p in photos] == ["hero", "work", "detail", "space"]
    for p in photos:
        with Image.open(tmp_path / p.file) as im:
            assert im.width <= stock_photos.WIDTH[p.slot]
            assert im.getpixel((5, 5))[0] > 150  # the colour photo, never the grey one
        assert p.license == "by" and "by Ann (BY 2.0)" in p.credit
    assert len({p.alt for p in photos}) == 4  # a different photo in each place
    searches = [json.loads(json.dumps(v)) for v in offline.values()]
    assert searches and all("items" in s for s in searches)  # results are cached


async def test_the_judge_picks_the_photo_that_fits_or_none(
    tmp_path: Path, offline: dict[str, Any]
) -> None:
    seen: dict[str, int] = {}

    async def judge(sheet: bytes, counts: dict[str, int]) -> dict[str, int]:
        seen.update(counts)
        with Image.open(io.BytesIO(sheet)) as im:  # one contact sheet for all the places
            assert im.width > 600
        return {"hero": 2, "work": 0, "detail": 1, "space": 1}

    client = httpx.AsyncClient(transport=httpx.MockTransport(_openverse))
    photos = await stock_photos.photos_for(None, tmp_path, trade_key="heating", seed="lead-1",  # type: ignore[arg-type]
                                           client=client, judge=judge)  # fmt: skip
    # both colour results per place, except "space": its second search word ("cozy home") is
    # the hero's, and a photo is never offered for two places
    assert seen == {"hero": 2, "work": 2, "detail": 2, "space": 1}
    assert [p.slot for p in photos] == ["hero", "detail", "space"]  # no photo fits "work"
    assert "cozy home" in photos[0].alt  # the second hero candidate (second search word)


async def test_without_a_verdict_the_first_candidates_are_used(
    tmp_path: Path, offline: dict[str, Any]
) -> None:
    async def broken(sheet: bytes, counts: dict[str, int]) -> dict[str, int]:
        raise RuntimeError("vision model unavailable")

    client = httpx.AsyncClient(transport=httpx.MockTransport(_openverse))
    photos = await stock_photos.photos_for(None, tmp_path, trade_key="heating", seed="s",  # type: ignore[arg-type]
                                           client=client, judge=broken)  # fmt: skip
    assert [p.slot for p in photos] == ["hero", "work", "detail", "space"]


async def test_pixabay_comes_first_when_its_key_is_set(tmp_path: Path, offline: Any) -> None:
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.host)
        if request.url.host == "pixabay.com":
            assert request.url.params["key"] == "k" and request.url.params["image_type"] == "photo"
            q = request.url.params["q"]
            return httpx.Response(200, json={"hits": [
                {"largeImageURL": f"https://cdn.example/{q}.jpg", "tags": f"{q}, home"}]})  # fmt: skip
        return httpx.Response(200, content=_scene())

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    photos = await stock_photos.photos_for(None, tmp_path, trade_key="heating", seed="s",  # type: ignore[arg-type]
                                           pixabay_key="k", client=client)  # fmt: skip
    assert len(photos) == 4 and all(p.license == "pixabay" and not p.credit for p in photos)
    assert "api.openverse.org" not in asked  # the keyed library answered


async def test_a_generated_scene_fills_a_place_no_stock_photo_fits(
    tmp_path: Path, offline: Any
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.openverse.org":
            return httpx.Response(200, json={"results": []})  # nothing in the library
        assert request.url.host == "image.pollinations.ai"
        assert "no text" in request.url.path and request.url.params["nologo"] == "true"
        return httpx.Response(200, content=_scene())

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    photos = await stock_photos.photos_for(None, tmp_path, trade_key="heating", seed="s",  # type: ignore[arg-type]
                                           client=client)  # fmt: skip
    assert [p.slot for p in photos] == ["hero", "work", "detail", "space"]
    assert all(p.license == "generated" for p in photos)


def test_clip_art_and_cut_outs_are_not_used_as_photos() -> None:
    from PIL import ImageDraw  # noqa: PLC0415

    im = Image.new("RGB", (1600, 1000), "white")
    ImageDraw.Draw(im).rectangle((600, 300, 1000, 700), fill="#c2410c")  # an object on white
    buf = io.BytesIO()
    im.save(buf, "JPEG")
    assert stock_photos._usable(buf.getvalue(), wide=True) is None
    assert stock_photos._usable(_scene(), wide=True) is not None
    assert stock_photos._usable(_scene((800, 1200)), wide=True) is None  # not wide
    sepia = Image.new("RGB", (1600, 1000), "#a0825a")  # an old toned print: colour, no spread
    buf = io.BytesIO()
    sepia.save(buf, "JPEG")
    assert stock_photos._usable(buf.getvalue(), wide=True) is None


async def test_no_photos_when_the_library_has_nothing(tmp_path: Path, offline: Any) -> None:
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    photos = await stock_photos.photos_for(None, tmp_path, trade_key="unknown-trade", seed="x",  # type: ignore[arg-type]
                                           client=client)  # fmt: skip
    assert photos == []
