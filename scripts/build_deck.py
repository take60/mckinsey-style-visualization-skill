#!/usr/bin/env python3
"""Build a deck in the format the user chose: PDF, claude.ai Slides, or both.

Both formats come from the same spec JSON files. ``--to`` is required, so a
deck is never built in a format nobody asked for::

    --to pdf       out/deck.html and out/deck.pdf
    --to claude    out/claude/project/  (editable; publish it to claude.ai afterwards)
    --to both      all of the above

Every slide is checked before anything is written. If a slide cannot be made
in the chosen format, the command names all such slides and writes nothing.

Usage:
    python3 scripts/build_deck.py --manifest my-deck/deck.json --to pdf -o my-deck/out
    python3 scripts/build_deck.py a.json b.json --title "Q3 review" --to both -o out
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import build_html_deck  # noqa: E402
import export_claude_slides as claude  # noqa: E402
import export_pdf  # noqa: E402
from deck_core import load_manifest, normalize_manifest  # noqa: E402


def check_for_claude(specs: list[dict], ids: list[str]) -> None:
    """Fail with every slide that has no editable export, not only the first."""
    blocked = [f"  slide {i} ({slide_id}): {reason}"
               for i, (spec, slide_id) in enumerate(zip(specs, ids), 1) if (reason := claude.unsupported(spec))]
    if blocked:
        raise ValueError("these slides cannot become editable claude.ai slides:\n" + "\n".join(blocked)
                         + f"\n  Supported patterns: {', '.join(sorted(claude.EXPORTERS))}"
                         + "\n  Rework those slides with a supported pattern, or build with --to pdf.")
    for i, (spec, slide_id) in enumerate(zip(specs, ids), 1):
        try:
            claude.slide_html(spec, slide_id, i)
        except (ValueError, KeyError) as error:
            raise ValueError(f"slide {i} ({slide_id}): {error}") from error


def build(paths: list[Path], ids: list[str], title: str, target: str, out: Path, browser: str | None = None) -> list[Path]:
    """Build the chosen format under `out` and return what to hand over."""
    specs = [json.loads(Path(path).read_text(encoding="utf-8")) for path in paths]
    if not specs:
        raise ValueError("no slides to build")
    title = title or str(specs[0].get("title") or specs[0].get("headline") or "Deck")
    pdf, editable = target in ("pdf", "both"), target in ("claude", "both")
    if editable:
        check_for_claude(specs, ids)
    if pdf:
        page = build_html_deck.build_deck([Path(path) for path in paths], title)
        browser = export_pdf.find_browser(browser)
    out.mkdir(parents=True, exist_ok=True)
    made = []
    if editable:
        claude.export(specs, ids, title, out / "claude")
        made.append(out / "claude" / "project")
    if pdf:
        (out / "deck.html").write_text(page, encoding="utf-8")
        made += [out / "deck.html", export_pdf.export_pdf(out / "deck.html", out / "deck.pdf", browser)]
    return made


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("specs", nargs="*", type=Path, help="slide spec JSON files, in order")
    parser.add_argument("--manifest", type=Path, help="deck.json with title and slides")
    parser.add_argument("--to", required=True, choices=("pdf", "claude", "both"), help="what to build; ask the user if they did not say")
    parser.add_argument("--title", default="", help="deck title (default: the manifest's title, or the first slide's)")
    parser.add_argument("-o", "--output", type=Path, required=True, help="output folder")
    parser.add_argument("--browser", help="Chrome or Chromium executable for the PDF")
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
        made = build(paths, ids, title, args.to, args.output, args.browser)
    except (OSError, ValueError) as error:  # spec, manifest, JSON and PDF errors are ValueErrors
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
    print(f"OK: built {len(ids)} slides")
    for path in made:
        print(f"  {path}")
    if args.to != "pdf":
        print("  Not on claude.ai yet: publish claude/project/ as described in SKILL.md.")


if __name__ == "__main__":
    main()
