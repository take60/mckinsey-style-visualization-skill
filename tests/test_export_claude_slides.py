from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "export_claude_slides.py"
SPECS = ROOT / "examples" / "render-specs"
SUPPORTED = ["board-deck-cover", "phase-divider", "deck-end-cover", "rollout-constraints", "board-closing", "onboarding-flow"]


def load_module():
    spec = importlib.util.spec_from_file_location("export_claude_slides", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


exporter = load_module()


def read_spec(name: str) -> dict:
    return json.loads((SPECS / f"{name}.json").read_text(encoding="utf-8"))


def run_cli(*args: object) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True)


class Balance(HTMLParser):
    """Collects text and fails on markup that does not nest."""

    def __init__(self):
        super().__init__()
        self.stack, self.words, self.tags = [], [], []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        if tag != "br":
            self.stack.append(tag)

    def handle_endtag(self, tag):
        assert self.stack and self.stack.pop() == tag, f"unbalanced </{tag}>"

    def handle_data(self, data):
        self.words.append(data)


def parse(page: str) -> Balance:
    parser = Balance()
    parser.feed(page)
    parser.close()
    assert not parser.stack, f"unclosed {parser.stack}"
    return parser


class ExportClaudeSlidesTests(unittest.TestCase):
    def test_every_supported_pattern_exports_as_editable_markup(self):
        for name in SUPPORTED:
            with self.subTest(name=name):
                spec = read_spec(name)
                page = parse(exporter.slide_html(spec, "slide-001"))
                self.assertEqual(page.tags.count("section"), 1)
                self.assertFalse({"svg", "img", "text"} & set(page.tags))
                self.assertIn(spec.get("headline") or spec["title"], "".join(page.words))

    def test_all_words_of_a_process_flow_survive(self):
        spec = read_spec("onboarding-flow")
        words = "".join(parse(exporter.slide_html(spec, "flow")).words)
        for step in spec["steps"]:
            for value in step.values():
                self.assertIn(value, words)
        page = exporter.slide_html(spec, "flow")
        self.assertEqual(page.count("<x-connector "), len(spec["steps"]) - 1)

    def test_cli_writes_a_deck_from_a_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            slides = [{"id": f"s{i}", "spec": str(SPECS / f"{name}.json")} for i, name in enumerate(SUPPORTED)]
            (root / "deck.json").write_text(json.dumps({"title": "Test deck", "slides": slides}), encoding="utf-8")
            result = run_cli("--manifest", root / "deck.json", "-o", root / "out")
            self.assertEqual(result.returncode, 0, result.stderr)
            project = root / "out" / "project"
            index = json.loads((project / "deck.json").read_text(encoding="utf-8"))
            self.assertEqual(index["order"], [s["id"] for s in slides])
            self.assertEqual(index["title"], "Test deck")
            self.assertEqual({p.stem for p in (project / "slides").glob("*.html")}, set(index["order"]))
            css = (project / "deck.css").read_text(encoding="utf-8")
            sizes = [int(n) for n in re.findall(r"^\.f\d+ \{ font-size: (\d+)px", css, re.M)]
            self.assertTrue(sizes and min(sizes) >= 24)

    def test_unsupported_input_is_refused_by_name(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "out"
            result = run_cli(SPECS / "board-deck-cover.json", SPECS / "arr-waterfall.json", "-o", out)
            self.assertEqual(result.returncode, 1)
            self.assertIn("slide 2", result.stderr)
            self.assertIn("'waterfall'", result.stderr)
            self.assertFalse(out.exists())
        editorial = {**read_spec("board-deck-cover"), "presentation": "editorial"}
        with self.assertRaisesRegex(ValueError, "editorial"):
            exporter.slide_html(editorial, "slide-001")

    def test_text_is_escaped_and_notes_become_speaker_notes(self):
        spec = {"pattern": "bullet_list", "headline": "A <b> & B", "bullets": [{"text": "x < y"}], "notes": ["One.", "Two & three."]}
        page = exporter.slide_html(spec, "s1")
        self.assertIn("A &lt;b&gt; &amp; B", page)
        self.assertIn("x &lt; y", page)
        self.assertIn("<aside>One.\n\nTwo &amp; three.</aside>\n</section>", page)

    def test_page_number_follows_the_deck_only_when_it_matches(self):
        spec = {"pattern": "bullet_list", "headline": "H", "bullets": [{"text": "x"}], "page_number": 3}
        self.assertIn("pageno", exporter.slide_html(spec, "s", 3))
        self.assertNotIn("pageno", exporter.slide_html(spec, "s", 4))

    def test_registered_pattern_is_used(self):
        exporter.register("quote", lambda spec: ["<p>custom</p>"])
        try:
            spec = {"pattern": "quote", "headline": "H", "text": "Q", "attribution": "A"}
            self.assertIn("<p>custom</p>", exporter.slide_html(spec, "s"))
        finally:
            del exporter.EXPORTERS["quote"]


if __name__ == "__main__":
    unittest.main()
