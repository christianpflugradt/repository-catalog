"""Offline tests for recording scans and judging the recorded reports."""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

if TYPE_CHECKING:
    from collections.abc import Sequence

    from . import audit_report as mod
    from .audit_report import Finding
else:
    mod = import_module("audit_report")

TOOL_FAILURE = 3


def finding(severity: str, identifier: str = "GHSA-x") -> Finding:
    return {"id": identifier, "aliases": [], "severity": severity, "description": "a|b", "url": None, "packages": ["p 1"]}


def completed(code: int) -> subprocess.CompletedProcess[bytes]:
    return subprocess.CompletedProcess([], code, stdout=b"out", stderr=b"")


class RecordTests(unittest.TestCase):
    def read(self, path: Path, name: str) -> dict[str, object]:
        return mod.as_object(mod.parse_json((path / name).read_text()))

    def test_a_scan_is_recorded_with_its_findings_and_a_safe_file_name(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(mod.record(path, "npm renderer/app", lambda: [finding("high")]), 0)
            content = self.read(path, "npm-renderer-app.json")
            self.assertEqual((content["schema"], content["name"], content["status"]), (1, "npm renderer/app", "complete"))
            self.assertEqual(len(mod.as_list(content["findings"])), 1)

    def test_a_failed_scan_is_recorded_as_error_and_the_step_stays_green(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch)

            def broken() -> list[Finding]:
                raise RuntimeError("npm exited with 3")

            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(mod.record(path, "npm", broken), 0)
            content = self.read(path, "npm.json")
            self.assertEqual((content["status"], content["findings"]), ("error", []))
            self.assertIn("npm exited with 3", str(content["error"]))
            self.assertIn("::error", out.getvalue())

    def test_a_scan_that_dies_leaves_the_placeholder_behind(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch)

            def dies() -> list[Finding]:
                raise KeyboardInterrupt

            with self.assertRaises(KeyboardInterrupt):
                _ = mod.record(path, "npm", dies)
            self.assertEqual(self.read(path, "npm.json")["status"], "error")

    def test_the_same_scan_cannot_be_recorded_twice(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch)
            with contextlib.redirect_stdout(io.StringIO()):
                _ = mod.record(path, "npm", list)
                with self.assertRaises(ValueError):
                    _ = mod.record(path, "npm", list)

    def test_run_tool_accepts_findings_status_and_rejects_others(self) -> None:
        with patch("subprocess.run", return_value=completed(1)):
            self.assertEqual(mod.run_tool(["tool"], "."), b"out")
        with patch("subprocess.run", return_value=completed(TOOL_FAILURE)), self.assertRaises(RuntimeError):
            _ = mod.run_tool(["tool"], ".")
        with patch("subprocess.run", return_value=completed(1)), self.assertRaises(RuntimeError):
            _ = mod.run_tool(["tool"], ".", accepted=(0,))

    def test_a_tool_without_output_is_an_error_that_names_its_complaint(self) -> None:
        silent = subprocess.CompletedProcess([], 1, stdout=b"", stderr=b"no version is set\nmore")
        with patch("subprocess.run", return_value=silent), self.assertRaisesRegex(RuntimeError, "no output.*no version is set"):
            _ = mod.run_tool(["tool"], ".")


class ReportTests(unittest.TestCase):
    def run_report(self, documents: Sequence[object], threshold: str, raw: Sequence[str] = ()) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as scratch:
            directory = Path(scratch)
            for index, content in enumerate(documents):
                _ = (directory / f"{index}.json").write_text(json.dumps(content))
            for index, text in enumerate(raw):
                _ = (directory / f"raw{index}.json").write_text(text)
            summary = directory / "summary.md"
            with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}):
                code = mod.report(directory, threshold)
            return code, summary.read_text()

    def test_threshold_and_unknown_severity(self) -> None:
        self.assertTrue(mod.reaches("medium", "medium"))
        self.assertFalse(mod.reaches("low", "medium"))
        self.assertTrue(mod.reaches("unknown", "critical"))

    def test_report_gates_on_threshold_and_renders_summary(self) -> None:
        documents = [mod.document("npm", "complete", [finding("medium")])]
        code, text = self.run_report(documents, "medium")
        self.assertEqual(code, 1)
        self.assertIn("## npm: 1 findings", text)
        self.assertIn("| medium | GHSA-x |", text)
        self.assertIn("a\\|b", text)
        self.assertEqual(self.run_report(documents, "high")[0], 0)

    def test_findings_of_unknown_severity_always_fail(self) -> None:
        self.assertEqual(self.run_report([mod.document("python", "complete", [finding("unknown")])], "critical")[0], 1)

    def test_all_reports_are_judged_together(self) -> None:
        documents = [mod.document("npm", "complete", []), mod.document("cargo", "complete", [finding("high")])]
        code, text = self.run_report(documents, "high")
        self.assertEqual(code, 1)
        self.assertIn("## npm: 0 findings", text)
        self.assertIn("## cargo: 1 findings", text)

    def test_a_scan_that_did_not_complete_is_a_technical_error_even_without_findings(self) -> None:
        code, text = self.run_report([mod.document("cargo", "error", [], "boom")], "low")
        self.assertEqual(code, 2)
        self.assertIn("scan failed", text)

    def test_no_report_at_all_is_an_error_and_never_a_pass(self) -> None:
        with tempfile.TemporaryDirectory() as directory, self.assertRaises(ValueError):
            _ = mod.report(Path(directory), "low")
        with self.assertRaises(ValueError):
            _ = mod.report(Path(tempfile.gettempdir()) / "absent-dependency-audit-reports", "low")

    def test_reports_of_another_schema_or_shape_are_errors(self) -> None:
        good = dict(mod.document("npm", "complete", []))
        bad_documents: list[object] = [
            {**good, "schema": 2},
            {**good, "status": "ok"},
            {**good, "findings": None},
            {**good, "findings": [{"id": "x"}]},
            {**good, "findings": [finding("severe")]},
            [],
        ]
        for bad in bad_documents:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                _ = self.run_report([bad], "low")
        with self.assertRaises(ValueError):
            _ = self.run_report([], "low", raw=["not json"])

    def test_the_command_line_requires_a_valid_threshold(self) -> None:
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            _ = mod.main(["report", "--fail-on", "severe"])

    def test_a_crash_is_a_technical_error(self) -> None:
        def crash(_: Sequence[str]) -> int:
            raise OSError("disk")

        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(mod.guarded(crash, []), 2)


NOW = dt.date(2026, 12, 10)


class SuppressionTests(unittest.TestCase):
    """Requirements: the shared, time-limited suppression of dependency audit findings."""

    def run_report(self, findings: Sequence[Finding], toml: str | None, severity: str = "low", *, error: bool = False) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as scratch:
            directory = Path(scratch)
            status = "error" if error else "complete"
            _ = (directory / "npm.json").write_text(json.dumps(mod.document("npm", status, list(findings))))
            suppressions = directory / "suppressions.toml"
            if toml is not None:
                _ = suppressions.write_text(toml)
            summary = directory / "summary.md"
            with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}), contextlib.redirect_stdout(io.StringIO()):
                code = mod.report(directory, severity, suppressions if toml is not None else None, NOW)
            return code, summary.read_text()

    def entry(self, identifier: str = "GHSA-x", until: str = "2027-03-01", extra: str = "") -> str:
        return f'[[suppression]]\nid = "{identifier}"\nreason = "bundled in a tool"\nuntil = {until}\n{extra}'

    def test_a_live_suppression_keeps_the_finding_visible_and_out_of_the_verdict(self) -> None:
        code, text = self.run_report([finding("high")], self.entry())
        self.assertEqual(code, 0)
        self.assertIn("## Suppressed findings", text)
        self.assertIn("| GHSA-x | p 1 | bundled in a tool | 2027-03-01 |", text)

    def test_a_live_suppression_also_covers_unknown_severity(self) -> None:
        self.assertEqual(self.run_report([finding("unknown")], self.entry(), "critical")[0], 0)

    def test_an_alias_matches_without_regard_to_case(self) -> None:
        item = finding("high", "npm-1")
        item["aliases"] = ["GHSA-x"]
        self.assertEqual(self.run_report([item], self.entry("ghsa-X"))[0], 0)

    def test_an_expired_suppression_counts_again_and_says_so(self) -> None:
        code, text = self.run_report([finding("high")], self.entry(until="2026-12-09"))
        self.assertEqual(code, 1)
        self.assertIn("GHSA-x expired on 2026-12-09", text)
        self.assertEqual(self.run_report([finding("high")], self.entry(until="2026-12-10"))[0], 0)

    def test_an_entry_without_a_finding_is_a_warning_and_never_a_failure(self) -> None:
        code, text = self.run_report([finding("high", "GHSA-other")], self.entry(), "critical")
        self.assertEqual(code, 0)
        self.assertIn("matches no finding in any scan; the entry can be removed", text)
        self.assertIn("expired on 2026-12-01 and matches no finding", self.run_report([], self.entry(until="2026-12-01"))[1])

    def test_no_claim_of_an_unused_entry_when_a_scan_failed(self) -> None:
        code, text = self.run_report([], self.entry(), error=True)
        self.assertEqual(code, 2)
        self.assertNotIn("can be removed", text)

    def test_packages_restrict_an_entry_by_name_or_name_and_version(self) -> None:
        item = finding("high")
        item["packages"] = ["tar 6.0", "glob 7.0"]
        self.assertEqual(self.run_report([item], self.entry(extra='packages = ["tar"]'))[0], 1)
        self.assertEqual(self.run_report([item], self.entry(extra='packages = ["tar", "glob 7.0"]'))[0], 0)
        code, text = self.run_report([finding("high")], self.entry(extra='packages = ["other"]'))
        self.assertEqual(code, 1)
        self.assertIn("matches no finding", text)

    def test_a_defective_file_fails_the_report_and_is_never_applied_partially(self) -> None:
        good = self.entry()
        defects = {
            "no until": '[[suppression]]\nid = "A"\nreason = "r"\n',
            "quoted until": self.entry(until='"2027-03-01"'),
            "no reason": '[[suppression]]\nid = "A"\nuntil = 2027-03-01\n',
            "blank reason": self.entry().replace("bundled in a tool", "  "),
            "no id": '[[suppression]]\nreason = "r"\nuntil = 2027-03-01\n',
            "too far": self.entry(until="2027-06-12"),
            "unknown key": self.entry(extra='note = "x"\n'),
            "bad packages": self.entry(extra='packages = "tar"\n'),
            "not toml": "[[suppression",
            "wrong table": "[suppress]\nid = 1\n",
        }
        for name, defect in defects.items():
            with self.subTest(name):
                code, text = self.run_report([finding("high")], good + "\n" + defect)
                self.assertEqual(code, 2)
                self.assertIn("suppression file is invalid", text)
                self.assertNotIn("## Suppressed findings", text)

    def test_the_latest_allowed_date_is_accepted(self) -> None:
        latest = NOW + dt.timedelta(days=183)
        self.assertEqual(self.run_report([finding("high")], self.entry(until=latest.isoformat()))[0], 0)
        too_late = latest + dt.timedelta(days=1)
        self.assertEqual(self.run_report([finding("high")], self.entry(until=too_late.isoformat()))[0], 2)

    def test_a_missing_file_changes_nothing_but_a_named_missing_file_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as scratch, patch.object(mod, "DEFAULT_SUPPRESSIONS", Path(scratch) / "none.toml"):
            self.assertEqual(mod.load_suppressions(None, NOW), [])
            with self.assertRaises(ValueError):
                _ = mod.load_suppressions(Path(scratch) / "named.toml", NOW)
        self.assertEqual(self.run_report([finding("high")], None)[0], 1)


if __name__ == "__main__":
    _ = unittest.main()
