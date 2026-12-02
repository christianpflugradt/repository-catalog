"""Offline tests for the normalizers of the ecosystem audit actions and their recording."""

from __future__ import annotations

import contextlib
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
    from collections.abc import Generator

    from . import audit_report, cargo_audit, npm_audit, owasp_audit, python_audit
else:
    audit_report = import_module("audit_report")
    cargo_audit = import_module("cargo_audit")
    npm_audit = import_module("npm_audit")
    owasp_audit = import_module("owasp_audit")
    python_audit = import_module("python_audit")

TOOL_FAILURE = 3
NPM_FINDINGS = 2
OWASP_FINDINGS = 3

CARGO: dict[str, object] = {
    "vulnerabilities": {
        "list": [
            {
                "advisory": {
                    "id": "RUSTSEC-2099-0001",
                    "title": "Example flaw",
                    "aliases": ["CVE-2099-1", "GHSA-aaaa-bbbb-cccc"],
                    "cvss": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H",
                    "url": "https://rustsec.org/advisories/RUSTSEC-2099-0001",
                },
                "package": {"name": "left", "version": "1.0.0"},
            },
            {
                "advisory": {"id": "RUSTSEC-2099-0001", "title": "Example flaw", "aliases": [], "cvss": None},
                "package": {"name": "left", "version": "1.1.0"},
            },
            {"advisory": {"id": "RUSTSEC-2099-0002", "title": "Unrated", "cvss": None}, "package": {"name": "x", "version": "2"}},
        ]
    }
}
PIP: dict[str, object] = {
    "dependencies": [
        {
            "name": "pyyaml",
            "version": "5.3",
            "vulns": [{"id": "PYSEC-2099-1", "aliases": ["CVE-2099-9", "GHSA-xxxx"], "description": "Flaw\nmore"}],
        },
        {"name": "pyyaml-old", "version": "1", "vulns": [{"id": "PYSEC-2099-1", "aliases": []}]},
        {"name": "clean", "version": "2", "vulns": []},
        {"name": "skipped", "skip_reason": "not on PyPI"},
    ]
}
NPM: dict[str, object] = {
    "vulnerabilities": {
        "picomatch": {
            "via": [
                {
                    "source": 1,
                    "name": "picomatch",
                    "title": "Flaw",
                    "url": "https://github.com/advisories/GHSA-aaaa-bbbb-cccc",
                    "severity": "high",
                    "range": "<=4.0.7",
                }
            ]
        },
        "micromatch": {"via": ["picomatch"]},
        "old": {"via": [{"source": 7, "name": "old", "title": "Legacy", "severity": "moderate"}]},
    }
}
OWASP: dict[str, object] = {
    "dependencies": [
        {
            "fileName": "left-1.0.jar",
            "packages": [{"id": "pkg:maven/org.example/left@1.0"}],
            "vulnerabilities": [
                {"name": "CVE-2099-1", "severity": "HIGH", "description": "First line\nSecond line"},
                {"name": "CVE-2099-2", "cvssv3": {"baseSeverity": "MEDIUM"}},
                {"name": "sonatype-2099-3", "description": "Unrated"},
            ],
        },
        {"fileName": "right-2.0.jar", "vulnerabilities": [{"name": "CVE-2099-1", "severity": "HIGH"}]},
        {"fileName": "clean.jar"},
    ]
}


class NormalizationTests(unittest.TestCase):
    def test_cargo_findings_keep_aliases_severity_and_merge_packages(self) -> None:
        found = {f["id"]: f for f in cargo_audit.cargo_findings(json.dumps(CARGO))}
        self.assertEqual(found["RUSTSEC-2099-0001"]["severity"], "critical")
        self.assertEqual(found["RUSTSEC-2099-0001"]["aliases"], ["CVE-2099-1", "GHSA-aaaa-bbbb-cccc"])
        self.assertEqual(found["RUSTSEC-2099-0001"]["packages"], ["left 1.0.0", "left 1.1.0"])
        self.assertEqual(found["RUSTSEC-2099-0002"]["severity"], "unknown")

    def test_npm_findings_use_ghsa_ids_skip_propagated_entries_and_map_severity(self) -> None:
        found = {f["id"]: f for f in npm_audit.npm_findings(json.dumps(NPM))}
        self.assertEqual(set(found), {"GHSA-aaaa-bbbb-cccc", "npm:7"})
        self.assertEqual(found["GHSA-aaaa-bbbb-cccc"]["severity"], "high")
        self.assertEqual(found["npm:7"]["severity"], "medium")

    def test_pip_findings_are_unknown_severity_and_merge_packages(self) -> None:
        found = python_audit.pip_findings(json.dumps(PIP))
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["severity"], "unknown")
        self.assertEqual(found[0]["aliases"], ["CVE-2099-9", "GHSA-xxxx"])
        self.assertEqual(found[0]["packages"], ["pyyaml 5.3", "pyyaml-old 1"])
        self.assertEqual(found[0]["description"], "Flaw")

    def test_owasp_findings_keep_severity_fall_back_and_merge_packages(self) -> None:
        found = {f["id"]: f for f in owasp_audit.owasp_findings(json.dumps(OWASP))}
        self.assertEqual(set(found), {"CVE-2099-1", "CVE-2099-2", "sonatype-2099-3"})
        self.assertEqual(found["CVE-2099-1"]["severity"], "high")
        self.assertEqual(found["CVE-2099-1"]["packages"], ["pkg:maven/org.example/left@1.0", "right-2.0.jar"])
        self.assertEqual(found["CVE-2099-2"]["severity"], "medium")
        self.assertEqual(found["sonatype-2099-3"]["severity"], "unknown")

    def test_owasp_report_without_dependencies_is_not_an_empty_result(self) -> None:
        with self.assertRaises(KeyError):
            _ = owasp_audit.owasp_findings(json.dumps({}))

    def test_npm_error_document_is_not_an_empty_result(self) -> None:
        with self.assertRaises(ValueError):
            _ = npm_audit.npm_findings(json.dumps({"error": {"code": "ENOTFOUND"}}))

    def test_cvss_severity_bands(self) -> None:
        low = "CVSS:3.1/AV:L/AC:H/PR:H/UI:R/S:U/C:L/I:N/A:N"
        medium = "CVSS:3.1/AV:N/AC:L/PR:L/UI:N/S:U/C:L/I:L/A:N"
        self.assertEqual(cargo_audit.cvss3_severity(low), "low")
        self.assertEqual(cargo_audit.cvss3_severity(medium), "medium")
        self.assertEqual(cargo_audit.cvss3_severity("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H"), "critical")
        self.assertIsNone(cargo_audit.cvss3_severity("CVSS:4.0/AV:N"))
        self.assertIsNone(cargo_audit.cvss3_severity(None))


@contextlib.contextmanager
def runner() -> Generator[Path]:
    with tempfile.TemporaryDirectory() as scratch, patch.dict(os.environ, {"RUNNER_TEMP": scratch}):
        yield Path(scratch)


def recorded(temp: Path, name: str) -> dict[str, object]:
    return audit_report.as_object(audit_report.parse_json((temp / "dependency-audit" / name).read_text()))


def tool(outputs: dict[str, bytes], code: int = 1) -> tuple[list[tuple[str, str]], contextlib.AbstractContextManager[object]]:
    calls: list[tuple[str, str]] = []

    def fake(command: list[str], cwd: str, **_: object) -> subprocess.CompletedProcess[bytes]:
        calls.append((command[0], cwd))
        return subprocess.CompletedProcess(command, code, stdout=outputs[command[0]], stderr=b"")

    return calls, patch("subprocess.run", side_effect=fake)


class ActionTests(unittest.TestCase):
    """Run each action's entry point against faked tools and read what it recorded."""

    def test_each_directory_is_one_scan_and_findings_do_not_fail_the_step(self) -> None:
        with runner() as temp:
            calls, fake = tool({"npm": json.dumps(NPM).encode(), "cargo": json.dumps(CARGO).encode()})
            with fake, contextlib.redirect_stdout(io.StringIO()):
                codes = [npm_audit.main([]), npm_audit.main(["--directory", "renderer"]), cargo_audit.main(["--directory", "backend"])]
            self.assertEqual(codes, [0, 0, 0])
            self.assertEqual(calls, [("npm", "."), ("npm", "renderer"), ("cargo", "backend")])
            self.assertEqual(len(audit_report.as_list(recorded(temp, "npm.json")["findings"])), NPM_FINDINGS)
            self.assertEqual(recorded(temp, "npm-renderer.json")["name"], "npm renderer")
            self.assertEqual(recorded(temp, "cargo-backend.json")["status"], "complete")

    def test_an_unparsable_or_unexpected_tool_result_is_recorded_as_error(self) -> None:
        with runner() as temp:
            _, fake = tool({"npm": b"not json"})
            with fake, contextlib.redirect_stdout(io.StringIO()):
                _ = npm_audit.main([])
            self.assertEqual(recorded(temp, "npm.json")["status"], "error")
            _, fake = tool({"cargo": json.dumps(CARGO).encode()}, code=TOOL_FAILURE)
            with fake, contextlib.redirect_stdout(io.StringIO()):
                _ = cargo_audit.main([])
            self.assertEqual(recorded(temp, "cargo.json")["status"], "error")

    def test_python_audits_the_exported_lock_without_resolving(self) -> None:
        with runner() as temp:
            calls, fake = tool({"uv": b"pyyaml==5.3\n", "pip-audit": json.dumps(PIP).encode()}, code=0)
            with fake, contextlib.redirect_stdout(io.StringIO()):
                _ = python_audit.main(["--directory", "tool"])
            self.assertEqual(calls, [("uv", "tool"), ("pip-audit", ".")])
            self.assertEqual(recorded(temp, "python-tool.json")["status"], "complete")

    def test_python_with_an_outdated_lock_is_an_error(self) -> None:
        with runner() as temp:
            _, fake = tool({"uv": b""}, code=1)
            with fake, contextlib.redirect_stdout(io.StringIO()):
                _ = python_audit.main([])
            self.assertEqual(recorded(temp, "python.json")["status"], "error")

    def test_an_owasp_report_is_read_and_a_missing_one_is_an_error(self) -> None:
        with runner() as temp:
            report = temp / "owasp.json"
            _ = report.write_text(json.dumps(OWASP))
            with contextlib.redirect_stdout(io.StringIO()):
                _ = owasp_audit.main(["--report", str(report)])
            result = recorded(temp, "owasp.json")
            self.assertEqual((result["status"], len(audit_report.as_list(result["findings"]))), ("complete", OWASP_FINDINGS))
            (temp / "dependency-audit" / "owasp.json").unlink()
            with contextlib.redirect_stdout(io.StringIO()):
                _ = owasp_audit.main(["--report", str(temp / "missing.json")])
            self.assertEqual(recorded(temp, "owasp.json")["status"], "error")


if __name__ == "__main__":
    _ = unittest.main()
