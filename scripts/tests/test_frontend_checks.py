"""Fixture tests for comparing the same pages under two revisions."""
from pathlib import Path
import tempfile
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from check_frontend import parse


class Comparison(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.file = self.root / "page with spaces.svelte"

    def result(self, number, message="Expected string"):
        return parse(f'10 ERROR "{self.file.name}" {number}:3 "{message}"\n'
                     '11 COMPLETED 1 FILES 1 ERRORS 0 WARNINGS 1 FILES_WITH_PROBLEMS', self.root)

    def test_movement_and_indentation_are_ignored(self):
        self.file.write_text("let x = 1")
        old = self.result(1)
        self.file.write_text("// moved\n   let x = 1")
        self.assertEqual(self.result(2), old)

    def test_same_total_can_still_fail(self):
        self.file.write_text("let x = 1\nlet y = 2")
        before = self.result(1)
        self.assertTrue(self.result(2) - before)
        self.assertTrue(self.result(1, "Expected number") - before)

    def test_truncated_or_unknown_output_fails(self):
        for log in ("", "12 COMPLETED 8 FILES 1 ERRORS 0 WARNINGS"):
            with self.assertRaises(ValueError):
                parse(log, self.root)
