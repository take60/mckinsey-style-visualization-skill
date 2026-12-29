from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "build_deck.py"
SPECS = ROOT / "examples" / "render-specs"
sys.path.insert(0, str(ROOT / "scripts"))

import build_deck  # noqa: E402

EDITABLE = ["board-deck-cover", "strategy-agenda", "customer-quote"]


def fake_pdf(source, target, browser=None):
    Path(target).write_bytes(b"%PDF-fake")
    return Path(target)


class BuildDeckTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name) / "out"

    def build(self, target, names=EDITABLE):
        paths = [SPECS / f"{name}.json" for name in names]
        ids = [f"s{i}" for i in range(1, len(paths) + 1)]
        with patch.object(build_deck.export_pdf, "export_pdf", side_effect=fake_pdf) as pdf, \
                patch.object(build_deck.export_pdf, "find_browser", return_value="/browser"):
            made = build_deck.build(paths, ids, "Test deck", target, self.out)
        self.assertEqual(pdf.called, target != "claude")
        return made

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *map(str, args), "-o", str(self.out)], capture_output=True, text=True)

    def test_each_choice_builds_only_what_was_asked_for(self):
        for target, expected in (("pdf", {"deck.html", "deck.pdf"}), ("claude", {"claude"}), ("both", {"deck.html", "deck.pdf", "claude"})):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as td:
                self.out = Path(td) / "out"
                made = self.build(target)
                self.assertEqual({path.name for path in self.out.iterdir()}, expected)
                self.assertTrue(all(path.exists() for path in made))

    def test_both_formats_hold_the_same_slides(self):
        self.build("both")
        order = json.loads((self.out / "claude/project/deck.json").read_text(encoding="utf-8"))["order"]
        self.assertEqual(order, ["s1", "s2", "s3"])
        self.assertEqual((self.out / "deck.html").read_text(encoding="utf-8").count('<section class="slide"'), 3)

    def test_the_format_must_be_chosen(self):
        result = self.run_cli(SPECS / "strategy-agenda.json")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--to", result.stderr)
        self.assertFalse(self.out.exists())

    def test_every_blocked_slide_is_named_and_nothing_is_written(self):
        names = ["board-deck-cover", "arr-waterfall", "strategy-agenda", "arr-waterfall"]
        for target in ("claude", "both"):
            with self.subTest(target=target):
                result = self.run_cli(*[SPECS / f"{name}.json" for name in names], "--to", target)
                self.assertEqual(result.returncode, 1)
                for blocked in ("slide 2 (slide-002): pattern 'waterfall'", "slide 4 (slide-004): pattern 'waterfall'", "Supported patterns: agenda"):
                    self.assertIn(blocked, result.stderr)
                self.assertNotIn("slide 3", result.stderr)
                self.assertFalse(self.out.exists())

    def test_charts_still_build_as_pdf(self):
        self.assertEqual([path.name for path in self.build("pdf", ["arr-waterfall"])], ["deck.html", "deck.pdf"])

    def test_missing_browser_stops_before_writing(self):
        with patch.object(build_deck.export_pdf, "find_browser", side_effect=build_deck.export_pdf.PDFExportError("no browser")):
            with self.assertRaises(ValueError):
                build_deck.build([SPECS / "strategy-agenda.json"], ["s1"], "", "both", self.out)
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
