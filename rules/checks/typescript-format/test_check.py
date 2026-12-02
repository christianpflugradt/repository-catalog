"""Offline tests for complete, read-only Biome formatting checks."""

import json
import subprocess
import unittest
from typing import TYPE_CHECKING, cast
from unittest.mock import patch

if TYPE_CHECKING:
    from . import check
else:
    import check


class FormatTests(unittest.TestCase):
    def test_uses_tracked_nested_and_hidden_files_without_writing(self) -> None:
        tracked = subprocess.CompletedProcess([], 0, b"biome.jsonc\0web/app.ts\0.github/script.mjs\0")
        report: dict[str, object] = {"summary": {"changed": 0, "skipped": 0, "unchanged": 2}, "diagnostics": []}
        with (
            patch("check.Path.is_file", return_value=True),
            patch("check.subprocess.run", side_effect=[tracked, subprocess.CompletedProcess([], 0, json.dumps(report))]) as run,
        ):
            self.assertEqual(check.main(), 0)
        arguments = cast("list[str]", run.call_args.args[0])
        self.assertIn("./web/app.ts", arguments)
        self.assertIn("./.github/script.mjs", arguments)
        self.assertNotIn("--write", arguments)

    def test_format_finding_fails(self) -> None:
        tracked = subprocess.CompletedProcess([], 0, b"biome.jsonc\0web/app.ts\0")
        report: dict[str, object] = {
            "summary": {"changed": 0, "skipped": 0, "unchanged": 1},
            "diagnostics": [
                {"category": "format", "location": {"path": "web/app.ts"}},
            ],
        }
        with (
            patch("check.Path.is_file", return_value=True),
            patch("check.subprocess.run", side_effect=[tracked, subprocess.CompletedProcess([], 1, json.dumps(report))]),
        ):
            self.assertEqual(check.main(), 1)

    def test_empty_or_invalid_report_is_an_error(self) -> None:
        tracked = subprocess.CompletedProcess([], 0, b"biome.jsonc\0web/app.ts\0")
        report: dict[str, object] = {"summary": {"changed": 0, "skipped": 0, "unchanged": 0}, "diagnostics": []}
        for stdout in ("", json.dumps(report)):
            with (
                self.subTest(stdout=stdout),
                patch("check.Path.is_file", return_value=True),
                patch("check.subprocess.run", side_effect=[tracked, subprocess.CompletedProcess([], 1, stdout)]),
                self.assertRaises(RuntimeError),
            ):
                _ = check.main()


if __name__ == "__main__":
    _ = unittest.main()
