"""The brand board: each logo concept presented the way our designers present identities.

One 1600x1200 image per concept: the logo large on a dark panel and on a light one, the square
mark as app icons, the colour palette with hex codes, the typography, and mockups (business
cards and a phone). Built as trusted HTML from the sanitised logo files and rendered in the
network-blocked browser, so it needs no model and costs nothing.
"""

from __future__ import annotations

import base64
from html import escape

from app.agents.branding import typefaces
from app.agents.branding.logo_sets import luminance

W, H = 1600, 1200


def _hex(c: str) -> str:
    return c if len(c) == 7 and c.startswith("#") else "#1d4ed8"


def _mix(colour: str, factor: float) -> str:
    """Darken (factor < 1) a colour."""
    r, g, b = (int(colour[i : i + 2], 16) for i in (1, 3, 5))
    return f"#{int(r * factor):02x}{int(g * factor):02x}{int(b * factor):02x}"


def _dark_base(palette: list[str]) -> str:
    """The deep background of the hero panel: the darkest brand colour, deepened."""
    darkest = min(palette, key=luminance)
    return darkest if luminance(darkest) < 0.03 else _mix(darkest, 0.28)


def _img(svg: str) -> str:
    data = base64.b64encode(svg.encode("utf-8")).decode()
    return f'<img alt="" src="data:image/svg+xml;base64,{data}">'


def _face(family: str, fallback: str) -> typefaces.Face:
    return typefaces.by_family(family) or typefaces.FACES[fallback]


def board_html(
    *, name: str, tagline: str, logo_svg: str, logo_reversed: str, mark_svg: str,
    mark_reversed: str, palette: list[str], font_family: str, agency: str,
) -> str:  # fmt: skip
    colours = [_hex(c) for c in palette if c][:4] or ["#1d4ed8", "#f59e0b", "#14213d"]
    primary = colours[0]
    accent = colours[1] if len(colours) > 1 else primary
    dark = _dark_base(colours)
    heading = _face(font_family, "poppins")
    body = typefaces.FACES["inter"]
    faces = typefaces.css_font_faces([heading.key, "inter", "inter-semibold"])
    roles = ("Primary", "Accent", "Support", "Detail")
    entries = [*zip(colours, roles, strict=False), ("#f5f5f4", "Paper")]
    if dark.lower() not in {c.lower() for c, _ in entries}:
        entries.append((dark, "Night"))
    entries = entries[:6]
    swatches = "".join(
        f'<div class="sw"><div class="chip" style="background:{c}"></div>'
        f"<b>{role}</b><span>{c.upper()}</span></div>"
        for c, role in entries
    )
    # Each drawing is its own image, so gradient ids repeated across copies never clash.
    logo_svg, logo_reversed = _img(logo_svg), _img(logo_reversed)
    mark = _img(mark_svg) if mark_svg else logo_svg
    mark_rev = _img(mark_reversed) if mark_reversed else logo_reversed
    who = escape(name)
    tag = escape(tagline)
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>{faces}
*{{box-sizing:border-box;margin:0;padding:0}}
body{{width:{W}px;height:{H}px;background:#e7e5e4;font-family:{body.stack};color:#1c1917;
  display:grid;grid-template-columns:1000px 600px;grid-template-rows:600px 300px 300px;gap:0}}
.cap{{position:absolute;left:28px;bottom:22px;font:600 13px/1 {body.stack};letter-spacing:.02em}}
.panel{{position:relative;display:flex;align-items:center;justify-content:center;overflow:hidden}}
.hero{{background:radial-gradient(120% 90% at 30% 20%,{_mix(primary, 0.55)} 0%,{dark} 55%,#050505 100%)}}
.hero .grain{{position:absolute;inset:0;opacity:.35;background-image:
  radial-gradient(rgba(255,255,255,.06) 1px,transparent 1px);background-size:6px 6px}}
.hero .logo{{width:700px;height:300px;position:relative;filter:drop-shadow(0 18px 30px rgba(0,0,0,.45))}}
.hero .cap{{color:rgba(255,255,255,.72)}} .hero .by{{position:absolute;right:28px;bottom:22px;
  color:rgba(255,255,255,.55);font:500 13px/1 {body.stack}}}
.hero h1{{position:absolute;left:28px;top:26px;color:#fff;font:600 15px/1 {body.stack};opacity:.85}}
.light{{background:#fafaf9}} .light .logo{{width:480px;height:220px}} .cap.d{{color:#57534e}}
.logo img,.mk img,.app img{{width:100%;height:100%;object-fit:contain;display:block}}
.tile{{display:flex;align-items:center;justify-content:center;position:relative}}
.row2{{grid-column:1/3;display:grid;grid-template-columns:300px 300px 1000px}}
.mk{{width:150px;height:150px;border-radius:34px;overflow:hidden;box-shadow:0 14px 30px rgba(0,0,0,.25)}}
.t1{{background:{dark}}} .t2{{background:#fff}}
.pal{{background:#fff;display:flex;align-items:center;gap:18px;padding:0 36px;position:relative}}
.sw{{display:flex;flex-direction:column;gap:6px;font-size:13px;color:#44403c;width:140px}}
.sw .chip{{height:150px;border-radius:18px;border:1px solid rgba(0,0,0,.08)}}
.sw b{{font-weight:600;color:#1c1917;font-size:14px}}
.row3{{grid-column:1/3;display:grid;grid-template-columns:520px 540px 540px}}
.row3>div{{overflow:hidden;height:300px}}
.type{{background:#f5f5f4;padding:28px 40px;position:relative}}
.type .aa{{font:{heading.weight} 92px/1 {heading.stack};color:{primary}}}
.type .fam{{font:600 19px/1.2 {body.stack};margin-top:12px}}
.type .abc{{font:{heading.weight} 17px/1.4 {heading.stack};color:#44403c;margin-top:8px;
  white-space:nowrap;overflow:hidden}}
.type .bd{{font:400 14px/1.5 {body.stack};color:#57534e;margin-top:6px}}
.cards{{background:linear-gradient(160deg,#d6d3d1,#a8a29e);position:relative}}
.card{{position:absolute;width:300px;height:172px;border-radius:12px;padding:22px;
  box-shadow:0 22px 40px rgba(0,0,0,.35)}}
.card.dk{{background:{dark};left:28px;top:26px;transform:rotate(-7deg);display:flex;
  align-items:center;justify-content:center}}
.card.lt{{background:#fff;left:214px;top:104px;transform:rotate(5deg)}}
.card.dk .logo{{width:230px;height:100px}} .card.lt .logo{{width:120px;height:52px}}
.card.lt p{{font:600 13px/1.5 {body.stack};margin-top:26px}} .card.lt small{{color:#78716c;
  font:400 11px/1.5 {body.stack};display:block}}
.card.lt i{{position:absolute;right:22px;bottom:22px;width:34px;height:4px;border-radius:2px;
  background:{accent}}}
.phone{{background:{_mix(primary, 0.35)};position:relative}}
.ph{{position:absolute;left:300px;top:34px;width:180px;height:370px;border-radius:34px;
  background:#0b0b0c;padding:9px;box-shadow:0 30px 50px rgba(0,0,0,.45)}}
.scr{{width:100%;height:100%;border-radius:27px;padding:56px 18px;
  background:linear-gradient(170deg,{primary},{_mix(primary, 0.45)} 70%);display:flex;
  flex-direction:column;align-items:center;gap:12px}}
.app{{width:70px;height:70px;border-radius:18px;overflow:hidden;box-shadow:0 8px 16px rgba(0,0,0,.35)}}
.pt{{position:absolute;left:36px;top:110px;width:220px;color:#fff;
  font:{heading.weight} 30px/1.15 {heading.stack}}}
.scr span{{color:#fff;font:600 12px/1.2 {body.stack};text-align:center}}
</style></head><body>
<div class="panel hero"><div class="grain"></div><h1>Brand concept for {who}</h1>
  <div class="logo">{logo_reversed}</div><div class="cap">Primary logo, reversed</div>
  <div class="by">Prepared by {escape(agency)}</div></div>
<div class="panel light"><div class="logo">{logo_svg}</div><div class="cap d">Primary logo</div></div>
<div class="row2">
  <div class="tile t1"><div class="mk">{mark_rev}</div><div class="cap" style="color:#fff">Brand mark</div></div>
  <div class="tile t2"><div class="mk">{mark}</div><div class="cap d">App icon</div></div>
  <div class="pal">{swatches}<div class="cap d">Colour palette</div></div>
</div>
<div class="row3">
  <div class="type"><div class="aa">Aa</div><div class="fam">{escape(heading.family)}</div>
    <div class="abc">ABCDEFGHIJKLM nopqrstuvwxyz 0123456789</div>
    <div class="bd">Headings in {escape(heading.family)}, body text in {escape(body.family)}</div></div>
  <div class="cards"><div class="card dk"><div class="logo">{logo_reversed}</div></div>
    <div class="card lt"><div class="logo">{logo_svg}</div><p>{who}<small>{tag}</small></p><i></i></div>
    <div class="cap d">Business cards</div></div>
  <div class="phone"><div class="ph"><div class="scr"><div class="app">{mark}</div>
    <span>{who}</span></div></div><div class="pt">{tag or who}</div>
    <div class="cap" style="color:#fff">Mobile</div></div>
</div></body></html>"""
