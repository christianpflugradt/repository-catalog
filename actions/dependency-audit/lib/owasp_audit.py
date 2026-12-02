"""Read an OWASP Dependency-Check JSON report that an earlier step produced and record the result."""

from __future__ import annotations

import argparse
import sys
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING

# Imported action resources must remain immutable.
sys.dont_write_bytecode = True

if TYPE_CHECKING:
    from collections.abc import Sequence

    from . import audit_report
    from .audit_report import Finding
else:
    audit_report = import_module("audit_report")


class Arguments(argparse.Namespace):
    report: str = ""


def owasp_severity(vulnerability: dict[str, object]) -> str:
    cvss = audit_report.as_object(vulnerability.get("cvssv3") or {})
    severity = str(vulnerability.get("severity") or cvss.get("baseSeverity") or "").lower()
    return severity if severity in audit_report.SEVERITIES else "unknown"


def owasp_findings(text: str) -> list[Finding]:
    """Normalize a Dependency-Check JSON report; suppressed vulnerabilities are not part of `vulnerabilities`."""
    found: dict[str, Finding] = {}
    for raw in audit_report.as_list(audit_report.as_object(audit_report.parse_json(text))["dependencies"]):
        dependency = audit_report.as_object(raw)
        packages = audit_report.as_list(dependency.get("packages") or [])
        label = str(audit_report.as_object(packages[0])["id"]) if packages else str(dependency["fileName"])
        for item in audit_report.as_list(dependency.get("vulnerabilities") or []):
            vulnerability = audit_report.as_object(item)
            advisory_id = str(vulnerability["name"])
            entry = found.setdefault(
                advisory_id,
                {
                    "id": advisory_id,
                    "aliases": [],
                    "severity": owasp_severity(vulnerability),
                    "description": audit_report.first_line(vulnerability.get("description")),
                    "url": f"https://nvd.nist.gov/vuln/detail/{advisory_id}" if advisory_id.startswith("CVE-") else None,
                    "packages": [],
                },
            )
            if label not in entry["packages"]:
                entry["packages"].append(label)
    return list(found.values())


def read(path: str) -> list[Finding]:
    return owasp_findings(Path(path).read_text(encoding="utf-8"))


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("--report", required=True, help="OWASP Dependency-Check JSON report")
    args = parser.parse_args(argv, namespace=Arguments())
    return audit_report.record(audit_report.report_directory(), "owasp", lambda: read(args.report))


if __name__ == "__main__":
    sys.exit(audit_report.guarded(main, sys.argv[1:]))
