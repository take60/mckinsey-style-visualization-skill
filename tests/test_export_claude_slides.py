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
SUPPORTED = ["board-deck-cover", "phase-divider", "deck-end-cover", "rollout-constraints", "board-closing", "onboarding-flow",
             "strategy-agenda", "vendor-benchmark", "executive-summary", "hr-talent-scorecard", "customer-quote"]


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

    def test_samples_cover_every_exporter(self):
        self.assertEqual({read_spec(name)["pattern"] for name in SUPPORTED}, set(exporter.EXPORTERS))

    def test_no_word_is_dropped_or_cut(self):
        cases = {"strategy-agenda": lambda s: [v for item in s["items"] for v in item.values()],
                 "vendor-benchmark": lambda s: s["columns"] + [v for row in s["rows"] for v in [row["label"], *row["values"]]],
                 "executive-summary": lambda s: [v for block in s["blocks"] for v in block.values()],
                 "hr-talent-scorecard": lambda s: [m[k] for m in s["metrics"] for k in ("label", "value", "trend", "target") if k in m],
                 "customer-quote": lambda s: [s["text"], s["attribution"], s["context"]]}
        for name, expected in cases.items():
            for theme in ("classic", "executive"):
                with self.subTest(name=name, theme=theme):
                    spec = {**read_spec(name), "theme": theme}
                    if theme == "classic":
                        spec.pop("focus_block", None)
                    words = "".join(parse(exporter.slide_html(spec, "s")).words)
                    for value in expected(spec):
                        self.assertIn(str(value), words)
        long = "word " * 60 + "end"
        spec = {"pattern": "agenda", "headline": "H", "items": [{"title": "T", "detail": long}]}
        self.assertIn(long, "".join(parse(exporter.slide_html(spec, "s")).words))

    def test_agenda_splits_into_two_tables_past_six_items(self):
        for count, tables in ((6, 1), (7, 2), (8, 2)):
            items = [{"title": f"Topic {i}", "detail": "Why it matters"} for i in range(1, count + 1)]
            page = exporter.slide_html({"pattern": "agenda", "headline": "H", "items": items, "current": count}, "s")
            tags = parse(page).tags
            self.assertEqual((tags.count("table"), tags.count("tr")), (tables, count))
            self.assertEqual(page.count('<tr class="tint">'), 1)
            self.assertEqual(len(set(re.findall(r"padding:(\d+)px", page))), 1, "the two halves must line up")

    def test_benchmark_leaders_are_marked(self):
        for theme, look in (("classic", "center best strong"), ("executive", "center primary strong")):
            spec = {**read_spec("vendor-benchmark"), "theme": theme}
            page = exporter.slide_html(spec, "s")
            marked = re.findall(rf'<td class="{look}"[^>]*>([^<]+)</td>', page)
            self.assertEqual(sorted(marked), sorted(spec["rows"][i]["values"][j] for i, j in spec["leaders"]))
            self.assertEqual(parse(page).tags.count("th"), len(spec["columns"]) + 1)

    def test_summary_strip_marks_the_focus_and_refuses_a_long_metric(self):
        spec = {**read_spec("executive-summary"), "focus_block": 1}
        self.assertEqual(exporter.slide_html({**spec, "theme": "executive"}, "s").count('class="tile on"'), 1)
        self.assertEqual(exporter.slide_html({**spec, "theme": "classic"}, "s").count('class="tile blue"'), 1)
        blocks = [{**spec["blocks"][0], "metric": "far too long to be a metric"}, *spec["blocks"][1:]]
        with self.assertRaisesRegex(ValueError, "metric"):
            exporter.slide_html({**spec, "blocks": blocks}, "s")

    def test_kpi_status_and_target_language(self):
        metrics = [{"label": "A", "value": "1", "trend": "+1", "target": "2", "status": "risk"}, {"label": "B", "value": "3", "trend": "-1"}]
        spec = {"pattern": "kpi_scorecard", "headline": "H", "metrics": metrics}
        page = exporter.slide_html(spec, "s")
        self.assertRegex(page, r'class="f22 risk strong right"[^>]*>\+1<')
        self.assertRegex(page, r'class="f22 trend strong right"[^>]*>-1<')
        self.assertIn("Target: 2", page)
        self.assertIn("目標：2", exporter.slide_html({**spec, "lang": "ja"}, "s"))

    def test_score_breakdown_has_no_export(self):
        spec = {**read_spec("executive-summary"), "model_context": {"kind": "score_breakdown"}}
        self.assertIn("score breakdown", exporter.unsupported(spec))
        self.assertEqual(exporter.unsupported(read_spec("executive-summary")), "")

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
        spec = read_spec("arr-waterfall")
        with self.assertRaisesRegex(ValueError, "waterfall"):
            exporter.slide_html(spec, "s")
        exporter.register("waterfall", lambda spec: ["<p>custom</p>"])
        try:
            self.assertIn("<p>custom</p>", exporter.slide_html(spec, "s"))
        finally:
            del exporter.EXPORTERS["waterfall"]


if __name__ == "__main__":
    unittest.main()
