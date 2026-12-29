#!/usr/bin/env python3
"""Export slide specs as an editable claude.ai Slides deck.

Takes the same input as ``build_html_deck.py`` (spec JSON files, or a
``--manifest``) and writes the three kinds of files a claude.ai Slides
artifact is made of::

    out/project/deck.json          slide order, title, fonts
    out/project/deck.css           shared look
    out/project/slides/<id>.html   one <section> per slide

Every word becomes a text box, list item, or table cell that a person can
retype in the browser. Nothing is flattened into an SVG or a picture, so a
pattern this file cannot express as editable parts is refused by name
instead of being exported as an image.

Usage:
    python3 scripts/export_claude_slides.py --manifest my-deck/deck.json -o my-deck/claude
    python3 scripts/export_claude_slides.py a.json b.json --title "Q3 review" -o out

Other tools can import this module, add their own patterns with
``register()``, and call ``export()``.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from deck_core import load_manifest, normalize_manifest  # noqa: E402

SCALE = 1.5          # 1280x720 spec canvas -> 1920x1080 slide canvas
MIN_FONT = 24        # smallest text the Slides format accepts, in slide px
ASCENT = 0.436       # baseline offset below a line's centre, in em (Noto faces)
SLIDE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
LABELS = {
    "en": {"takeaways": "KEY TAKEAWAYS", "next_steps": "NEXT STEPS"},
    "ja": {"takeaways": "要点", "next_steps": "実行事項"},
}


def load_renderer():
    """Load render_slide_spec.py, the source of the sizes, colours and checks."""
    spec = importlib.util.spec_from_file_location("render_slide_spec", HERE / "render_slide_spec.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


R = load_renderer()


def break_lines(text: str, units: int) -> list[str]:
    """Where to force line breaks. By default the browser wraps the text.

    ``units`` is the line width in the half-width character units that
    ``render_slide_spec.wrap`` uses. Replace this function to control breaks.
    """
    return [str(text)]


# ---------------------------------------------------------------- building blocks
def px(value: float) -> str:
    """A length on the spec canvas, as slide pixels."""
    return f"{round(value * SCALE)}px"


def words(text: object, units: int = 0) -> str:
    """Escaped text, with <br> where break_lines asks for a new line."""
    if not units:
        return html.escape(str(text), quote=False)
    return "<br>".join(html.escape(line, quote=False) for line in break_lines(str(text), units))


def units(width: float, size: float) -> int:
    return max(4, int(width / (size * 0.62)))


def font(size: float) -> str:
    """Class for a spec-canvas font size; deck_css() writes the rule."""
    return f"f{round(size)}"


def top_for(baseline: float, size: float, line_height: float) -> float:
    """Top edge of a line box whose first baseline sits at `baseline`."""
    return baseline - line_height / 2 - ASCENT * size


def el(tag: str, content: str, cls: str = "", style: str = "") -> str:
    attrs = (f' class="{cls}"' if cls else "") + (f' style="{style}"' if style else "")
    return f"<{tag}{attrs}>{content}</{tag}>"


def pin(x: float, y: float, w: float, h: float | None = None, extra: str = "") -> str:
    """Inline style that pins a box at spec-canvas coordinates."""
    out = f"position:absolute; left:{px(x)}; top:{px(y)}; width:{px(w)}"
    if h is not None:
        out += f"; height:{px(h)}"
    return out + (f"; {extra}" if extra else "")


def text(x, baseline, w, content, size, cls="", tag="p", ratio=1.35, extra="") -> str:
    """One pinned text box, placed by its first baseline."""
    style = pin(x, top_for(baseline, size, size * ratio), w, extra=extra)
    return el(tag, content, f"{font(size)} {cls}".strip(), style)


def connector(x1, y1, x2, y2, head="end", route="straight", cls="wire", turn="") -> str:
    turn = f' turn="{turn}"' if turn else ""
    return (f'<x-connector class="{cls}" x1="{round(x1 * SCALE)}" y1="{round(y1 * SCALE)}" x2="{round(x2 * SCALE)}" '
            f'y2="{round(y2 * SCALE)}" head="{head}" route="{route}"{turn}></x-connector>')


# ---------------------------------------------------------------- page furniture
def header(spec: dict) -> list[str]:
    parts = []
    if spec.get("classification"):
        parts.append(text(R.W - R.MR - 760, 40, 760, words(str(spec["classification"]).upper()), 16, "chrome right strong"))
    _, size, line_h, _ = R._standard_header_layout(spec)
    unit = 48 if size == R.T_HEADLINE else 60
    inner = el("h2", words(spec.get("headline", ""), unit), f"headline {font(size)}", f"line-height:{px(line_h)}")
    if spec.get("subline"):
        inner += el("p", words(spec["subline"]), f"{font(R.T_SUBLINE)} muted", "margin-top:8px")
    width = R.W - R.ML - R.MR
    parts.append(el("div", inner, "", pin(R.ML, top_for(96, size, line_h), width)))
    return parts


def footer(spec: dict, position: int) -> list[str]:
    parts = []
    width = R.W - R.ML - R.MR
    if spec.get("annotation"):
        parts.append(text(R.ML, 630, width, words(spec["annotation"], 74), R.T_ANNOTATION, "primary strong", ratio=1.25))
    notes = [f"{'¹²'[i]} {note}" for i, note in enumerate(spec.get("footnotes", [])[:2])]
    notes += [spec["source"]] if spec.get("source") else []
    if notes:
        inner = "".join(el("p", words(note), "f16 chrome") for note in notes)
        parts.append(el("div", inner, "", f"position:absolute; left:{px(R.ML)}; bottom:{px(24)}; width:{px(width - 90)}"))
    page = spec.get("page_number", "")
    if page != "":
        style = f"position:absolute; left:{px(R.W - R.MR - 80)}; bottom:{px(24)}; width:{px(80)}"
        # A counter keeps the numbers right when slides are added or removed.
        parts.append(el("div", "", "f16 chrome right pageno", style) if page == position
                     else el("p", words(page), "f16 chrome right", style))
    return parts


def notes_aside(spec: dict) -> str:
    notes = spec.get("notes") or []
    paragraphs = [notes] if isinstance(notes, str) else [str(note) for note in notes]
    body = "\n\n".join(p.strip() for p in paragraphs if p.strip())
    return f"\n  <aside>{html.escape(body, quote=False)}</aside>" if body else ""


# ---------------------------------------------------------------- patterns
def _cover_title(spec: dict, title: str, size: float, baseline: float, line_h: float, unit: int, sub_unit: int, gap: float, cls: str = "covertitle") -> str:
    inner = el("h1", words(title, unit), f"{cls} {font(size)}", f"line-height:{px(line_h)}")
    if spec.get("subtitle"):
        inner += el("p", words(spec["subtitle"], sub_unit), f"{font(R.T_SUBLINE)} pale", f"margin-top:{px(gap)}")
    return el("div", inner, "", pin(R.ML, top_for(baseline, size, line_h), R.W - R.ML - R.MR))


def _cover_meta(spec: dict) -> list[str]:
    parts = []
    meta = " · ".join(str(spec[k]) for k in ("presenter", "date") if spec.get(k))
    if meta:
        parts.append(text(R.ML, 640, 680, words(meta), R.T_LABEL, "pale"))
    if spec.get("classification"):
        parts.append(text(R.W - R.MR - 420, 640, 420, words(str(spec["classification"]).upper()), 16, "pale right"))
    return parts


def x_cover(spec: dict) -> list[str]:
    return [_cover_title(spec, spec["title"], R.T_COVER_TITLE, 264, 66, 38, 70, 38)] + _cover_meta(spec)


def x_end_cover(spec: dict) -> list[str]:
    parts = [_cover_title(spec, spec.get("title") or "Thank you", R.T_COVER_TITLE, 264, 66, 38, 70, 38)]
    contact = [str(line) for line in (spec.get("contact") or [])[:4]]
    if contact:
        parts.append(text(R.ML, 560 - 29 * max(len(contact) - 3, 0), 860, "<br>".join(words(line) for line in contact), R.T_LABEL, "pale", ratio=29 / 22))
    return parts + _cover_meta(spec)


def x_section_divider(spec: dict) -> list[str]:
    parts = [text(R.ML, 220, 600, f"SECTION {spec['section_number']:02d}", R.T_KICKER_LABEL, "pale strong")]
    parts.append(_cover_title(spec, spec["title"], R.T_DIVIDER_TITLE, 284, 60, 33, 63, 32, "dividertitle"))
    if spec.get("classification"):
        parts.append(text(R.W - R.MR - 600, 40, 600, words(str(spec["classification"]).upper()), 16, "pale right strong"))
    sections = spec.get("sections") or []
    if sections:
        items = "".join(el("p", words(f"{i:02d} {name}"), f"{font(R.T_LABEL)} " + ("railnow strong" if i == spec["section_number"] else "railoff"))
                        for i, name in enumerate(sections, 1))
        parts.append(el("div", items, "rail", pin(R.ML, top_for(604, R.T_LABEL, 30), R.W - R.ML - R.MR)))
    return parts


def x_bullet_list(spec: dict) -> list[str]:
    bullets, columns = spec["bullets"], spec.get("columns", 1)
    half = -(-len(bullets) // columns)
    groups = [g for g in (bullets[:half], bullets[half:]) if g]
    gap, full = 60, R.W - R.ML - R.MR
    width = (full - gap) / 2 if columns == 2 else full
    text_w, sub_w = units(width - 22, R.T_BODY), units(width - 46, R.T_LABEL)
    top = top_for(R.CHART_TOP + 20, R.T_BODY, R.LINE_H_BODY)

    def item(bullet: dict) -> tuple[str, float]:
        body = words(bullet["text"], text_w)
        if bullet.get("emphasis"):
            body = f'<b><span class="primary">{body}</span></b>'
        height = len(R.wrap(bullet["text"], text_w)) * R.LINE_H_BODY
        subs = [str(sub) for sub in (bullet.get("sub") or [])[:3]]
        if subs:
            body += el("ul", "".join(el("li", words(sub, sub_w)) for sub in subs), f"sub {font(R.T_LABEL)}")
            height += 6 + sum(len(R.wrap(sub, sub_w)) for sub in subs) * R.LINE_H_LABEL
        return body, height

    parts = []
    for c, group in enumerate(groups):
        items = [item(bullet) for bullet in group]
        room = R.CHART_BOTTOM + 20 - top - sum(h for _, h in items)
        space = max(12.0, min(46.0, room / max(len(items) - 1, 1)))
        inner = "".join(el("li", body, "", f"margin-bottom:{px(space)}") for body, _ in items)
        parts.append(el("ul", inner, f"dots {font(R.T_BODY)}", pin(R.ML + c * (width + gap), top, width)))
    return parts


def x_closing(spec: dict) -> list[str]:
    labels = LABELS["ja" if spec.get("lang") == "ja" else "en"]
    takeaways, steps = (spec.get("takeaways") or [])[:4], spec["next_steps"][:5]
    full, top, bottom = R.W - R.ML - R.MR, R.CHART_TOP, R.CHART_BOTTOM
    metas = [" · ".join(str(s[k]) for k in ("owner", "timing") if s.get(k)) for s in steps]
    if not takeaways:
        rows = "".join(
            f'<tr>{el("td", words(s["action"]), "strong", "width:62%" if i == 0 else "")}{el("td", words(m), "muted right")}</tr>'
            for i, (s, m) in enumerate(zip(steps, metas)))
        return [el("table", rows, font(R.T_BODY), pin(R.ML, top, full))]
    left_w = full * 0.45
    right_x, right_w = R.ML + left_w + 40, full - left_w - 40
    first = top + 34
    label = top_for(top - 4, R.T_KICKER_LABEL, 22)
    parts = [el("p", labels["takeaways"], f"{font(R.T_KICKER_LABEL)} muted strong", pin(R.ML, label, left_w)),
             el("p", labels["next_steps"], f"{font(R.T_KICKER_LABEL)} muted strong", pin(right_x, label, right_w))]

    def spacing(heights: list[float]) -> float:
        room = bottom + 20 - first - sum(heights)
        return max(10.0, min(64.0, room / max(len(heights) - 1, 1)))

    unit = units(left_w - 42, R.T_BODY)
    space = spacing([len(R.wrap(str(t), unit)) * R.LINE_H_BODY for t in takeaways])
    items = "".join(el("li", words(t, unit), "", f"margin-bottom:{px(space)}") for t in takeaways)
    body_top = top_for(first, R.T_BODY, R.LINE_H_BODY)
    parts.append(el("ol", items, f"numbers {font(R.T_BODY)}", pin(R.ML, body_top, left_w)))
    unit = units(right_w, R.T_BODY)
    space = spacing([len(R.wrap(s["action"], unit)) * R.LINE_H_BODY + (R.LINE_H_LABEL + 4 if m else 0) for s, m in zip(steps, metas)])
    inner = ""
    for i, (step, meta) in enumerate(zip(steps, metas)):
        inner += el("p", words(step["action"], unit), f"{font(R.T_BODY)} strong", f"margin-top:{px(space)}" if i else "")
        inner += el("p", words(meta), f"{font(R.T_LABEL)} muted", "margin-top:6px") if meta else ""
    parts.append(el("div", inner, "", pin(right_x, body_top, right_w)))
    return parts


def x_process_flow(spec: dict) -> list[str]:
    steps, hot, full = spec["steps"], spec.get("highlight"), R.W - R.ML - R.MR
    executive = spec.get("theme") == "executive"
    gap = 24 if executive else 26
    width = (full - gap * (len(steps) - 1)) / len(steps)
    top, height = (R.CHART_TOP + 16, 320) if executive else ((R.CHART_TOP + R.CHART_BOTTOM) / 2 - 116, 232)
    inset, inner_w = 18 if executive else 14, width - (36 if executive else 28)
    rows = {"num": 34, "label": 84, "detail": 168, "meta": 270} if executive else {"num": 30, "label": 66, "detail": 142}
    parts, wires = [], []
    for i, step in enumerate(steps):
        on = i == hot
        x = R.ML + i * (width + gap)
        tone = ("card on" if on else "card") if executive else ("node blue" if on else "node grey")
        quiet = "" if executive or not on else " pale"
        meta = " · ".join(str(step[k]) for k in ("owner", "duration") if step.get(k))
        cells = [("num", f"{i + 1:02d}", R.T_NUM_AGENDA, "" if executive else "strong"), ("label", step["label"], R.T_BODY, "strong"),
                 ("detail", step.get("detail", ""), R.T_LABEL, "soft" + quiet), ("meta", meta, R.T_LABEL, "soft" + quiet)]
        inner = ""
        for name, value, size, cls in cells:
            if not value:
                continue
            if name not in rows:  # the classic layout has no owner row
                raise R.RenderSpecError("process_flow owner/duration needs the executive theme")
            body = words(value) if name == "num" else words(value, max(6, units(inner_w, size)))
            inner += text(inset, rows[name], width - inset - 4, body, size, cls.strip())
        parts.append(el("div", inner, tone, pin(x, top, width, height)))
        if i < len(steps) - 1:
            wires.append(connector(x + width + 3, top + height / 2, x + width + gap - 3, top + height / 2))
    return parts + wires


EXPORTERS: dict[str, Callable[[dict], list[str]]] = {
    "cover": x_cover,
    "section_divider": x_section_divider,
    "end_cover": x_end_cover,
    "bullet_list": x_bullet_list,
    "closing": x_closing,
    "process_flow": x_process_flow,
}


def register(pattern: str, exporter: Callable[[dict], list[str]]) -> None:
    """Add a pattern. The exporter returns the HTML parts between header and footer."""
    EXPORTERS[pattern] = exporter


# ---------------------------------------------------------------- deck
def check_supported(spec: dict) -> None:
    pattern = spec.get("pattern", "")
    if pattern not in EXPORTERS:
        raise R.RenderSpecError(f"pattern {pattern!r} has no editable claude.ai export yet. Supported: {', '.join(sorted(EXPORTERS))}")
    if spec.get("presentation"):
        raise R.RenderSpecError(f"pattern {pattern!r} with presentation {spec['presentation']!r} has no editable claude.ai export yet")
    if spec.get("layout", "standard") != "standard":
        raise R.RenderSpecError(f"pattern {pattern!r} with layout {spec['layout']!r} has no editable claude.ai export yet")
    if pattern == "bullet_list" and R._ranked_bullets(spec):
        raise R.RenderSpecError("ranked bullet_list has no editable claude.ai export yet")


def slide_html(spec: dict, slide_id: str, position: int = 0) -> str:
    """One <section>. `position` is the slide's 1-based place in the deck."""
    if not SLIDE_ID.fullmatch(slide_id):
        raise R.RenderSpecError(f"slide id {slide_id!r} must be 1-64 letters, digits, '_' or '-'")
    check_supported(spec)
    R.validate_spec(spec)
    pattern = spec["pattern"]
    if pattern == "closing" and spec.get("call_to_action"):
        spec = {"annotation": spec["call_to_action"], **spec}
    if pattern in R.CHROMELESS:
        parts = EXPORTERS[pattern](spec)
    else:
        parts = header(spec) + EXPORTERS[pattern](spec) + footer(spec, position)
    classes = [spec.get("theme", "classic")] + (["navy"] if pattern in R.CHROMELESS else [])
    lang = "ja" if spec.get("lang") == "ja" else "en"
    body = "\n  ".join(parts)
    return f'<section id="{slide_id}" lang="{lang}" class="{" ".join(classes)}">\n  {body}{notes_aside(spec)}\n</section>\n'


def _mix(color: str, over: str, alpha: float) -> str:
    pairs = [(int(color[i:i + 2], 16), int(over[i:i + 2], 16)) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(a * alpha + b * (1 - alpha)):02X}" for a, b in pairs)


def deck_faces(specs: list[dict]) -> tuple[dict, str, str]:
    suffix = " JP" if any(spec.get("lang") == "ja" for spec in specs) else ""
    sans, serif = f"Noto Sans{suffix}", f"Noto Serif{suffix}"
    weights = "400;700" if any(spec.get("theme") != "executive" for spec in specs) else "700"
    faces = {}
    for family, wght in ((sans, "400;600;700"), (serif, weights)):
        href = f"https://fonts.googleapis.com/css2?family={family.replace(' ', '+')}:wght@{wght}&display=swap"
        faces[family.lower().replace(" ", "-")] = {"family": family, "href": href}
    return faces, sans, serif


def deck_css(specs: list[dict], slides: list[str]) -> str:
    palettes = {spec.get("palette", "navy") for spec in specs}
    if len(palettes) > 1:
        raise R.RenderSpecError(f"a deck needs one palette; found {', '.join(sorted(palettes))}")
    primary = R.PALETTES[palettes.pop()][0]
    _, sans, serif = deck_faces(specs)
    sizes = sorted({int(n) for slide in slides for n in re.findall(r"\bf(\d+)\b(?=[^<>]*>)", slide)})
    scale = "\n".join(f".f{n} {{ font-size: {max(MIN_FONT, round(n * SCALE))}px; }}" for n in sizes)
    return f""":root {{
  --primary: {primary};
  --ink: {R.BLACK};
  --soft: {R.GREY_DARK};
  --muted: {R.GREY_MED};
  --line: {R.GREY_BORDER};
  --fill: {R.GREY_FILL};
  --tint: #F3F5FA;
  --pale: #E5E7EB;
}}
body {{ font-family: "{sans}", sans-serif; color: var(--ink); line-height: 1.35; }}
section {{ counter-increment: page; background: #FFFFFF; }}
section.navy {{ background: var(--primary); color: #FFFFFF; }}
div, p, ul, ol, pre {{ box-sizing: border-box; }}

/* type sizes: the number is the size on the 1280x720 spec canvas */
{scale}

/* roles */
.headline {{ font-weight: 700; }}
.covertitle {{ font-weight: 600; }}
.dividertitle {{ font-weight: 400; }}
.classic .headline {{ font-family: "{serif}", serif; }}
.classic .covertitle {{ font-family: "{serif}", serif; font-weight: 400; }}
.classic .dividertitle {{ font-family: "{serif}", serif; }}
.strong {{ font-weight: 600; }}
.primary {{ color: var(--primary); }}
.soft {{ color: var(--soft); }}
.muted {{ color: var(--muted); }}
.pale {{ color: var(--pale); }}
.right {{ text-align: right; }}
.chrome {{ color: var(--muted); }}
.pageno::after {{ content: counter(page); }}
.rail {{ display: flex; gap: 82px; }}
.railnow {{ color: #FFFFFF; }}
.railoff {{ color: {_mix("#E5E7EB", primary, 0.55)}; }}

/* lists */
ul, ol {{ margin: 0; }}
.dots {{ list-style-type: square; padding-left: 36px; }}
.dots > li::marker {{ color: var(--primary); font-size: 0.7em; }}
.sub {{ list-style-type: "– "; color: var(--soft); padding-left: 36px; margin-top: 9px; }}
.numbers {{ list-style-type: decimal; padding-left: 63px; }}
.numbers > li::marker {{ color: var(--primary); font-family: "{serif}", serif; }}

/* boxes and lines */
.card {{ border-top: 5px solid var(--line); }}
.card.on {{ border-top: 5px solid var(--primary); background: var(--tint); }}
.node {{ background: var(--fill); }}
.node.blue {{ background: var(--primary); color: #FFFFFF; }}
.wire {{ color: var(--muted); border-width: 3px; }}
"""


def deck_index(title: str, specs: list[dict], ids: list[str]) -> dict:
    sections = {"s1": {"description": title, "start": ids[0]}}
    for spec, slide_id in zip(specs, ids):
        if spec["pattern"] == "section_divider":
            if slide_id == ids[0]:
                sections = {}
            sections[f"s{len(sections) + 1}"] = {"description": str(spec["title"]).replace("¦", ""), "start": slide_id}
    return {
        "v": 5,
        "createdOnFiles": {"v": 1, "at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")},
        "lists": "css",
        "format": {"v": 1, "shared": ["project/deck.css"]},
        "title": title,
        "cover": ids[0],
        "order": ids,
        "sections": sections,
        "faces": deck_faces(specs)[0],
        "designSystems": [],
    }


def export(specs: list[dict], ids: list[str], title: str, out_dir: Path, *, extra_css: str = "", extra_faces: dict | None = None) -> list[Path]:
    """Write the deck's files under out_dir/project and return their paths."""
    if not specs:
        raise R.RenderSpecError("no slides to export")
    if len(set(ids)) != len(ids):
        raise R.RenderSpecError("slide ids must be unique")
    slides = []
    for position, (spec, slide_id) in enumerate(zip(specs, ids, strict=True), 1):
        try:
            slides.append(slide_html(spec, slide_id, position))
        except (R.RenderSpecError, KeyError) as error:
            raise R.RenderSpecError(f"slide {position} ({slide_id}): {error}") from error
    index = deck_index(title, specs, ids)
    index["faces"].update(extra_faces or {})
    files = {"project/deck.json": json.dumps(index, ensure_ascii=False, indent=2) + "\n",
             "project/deck.css": deck_css(specs, slides) + extra_css}
    files.update({f"project/slides/{slide_id}.html": slide for slide_id, slide in zip(ids, slides)})
    stale = out_dir / "project" / "slides"
    for old in stale.glob("*.html") if stale.is_dir() else ():
        if old.stem not in ids:
            old.unlink()  # a file the index does not list would still show, last
    paths = []
    for name, content in files.items():
        path = out_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        paths.append(path)
    return paths


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("specs", nargs="*", type=Path, help="slide spec JSON files, in order")
    parser.add_argument("--manifest", type=Path, help="deck.json with title and slides")
    parser.add_argument("--title", default="", help="deck title (default: the manifest's title, or the first slide's)")
    parser.add_argument("-o", "--output", type=Path, required=True, help="folder that receives project/")
    args = parser.parse_args()
    if bool(args.specs) == bool(args.manifest):
        parser.error("give either spec files or --manifest")
    try:
        title = args.title
        if args.manifest:
            manifest = load_manifest(args.manifest)
            slides = normalize_manifest(manifest, args.manifest)
            title = title or str(manifest.get("title", ""))
            paths, ids = [s.spec_path for s in slides], [s.slide_id for s in slides]
        else:
            paths, ids = args.specs, [f"slide-{i:03d}" for i in range(1, len(args.specs) + 1)]
        specs = [json.loads(Path(path).read_text(encoding="utf-8")) for path in paths]
        title = title or str(specs[0].get("title") or specs[0].get("headline") or "Deck")
        written = export(specs, ids, title, args.output)
    except (OSError, ValueError) as error:  # RenderSpecError and JSON errors are ValueErrors
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
    print(f"OK: exported {len(ids)} slides ({len(written)} files) to {args.output / 'project'}")


if __name__ == "__main__":
    main()
