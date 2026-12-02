"""Audit the lockfile of one npm directory and record the result."""

from __future__ import annotations

import argparse
import sys
from importlib import import_module
from typing import TYPE_CHECKING

# Imported action resources must remain immutable.
sys.dont_write_bytecode = True

if TYPE_CHECKING:
    from collections.abc import Sequence

    from . import audit_report
    from .audit_report import Finding
else:
    audit_report = import_module("audit_report")

NPM_SEVERITIES = {"info": "low", "low": "low", "moderate": "medium", "high": "high", "critical": "critical"}


class Arguments(argparse.Namespace):
    directory: str = "."


def npm_findings(output: str | bytes) -> list[Finding]:
    """Normalize `npm audit --json`; entries that only propagate through dependencies add no advisory."""
    report = audit_report.as_object(audit_report.parse_json(output))
    if "error" in report:
        raise ValueError("npm audit reported an error")
    found: dict[str, Finding] = {}
    for name, vulnerability in audit_report.as_object(report["vulnerabilities"]).items():
        for raw in audit_report.as_list(audit_report.as_object(vulnerability)["via"]):
            if not audit_report.is_object(raw):
                continue
            via = raw
            url = str(via.get("url") or "")
            advisory_id = url.rsplit("/", 1)[-1] if "/advisories/GHSA-" in url else f"npm:{via['source']}"
            entry = found.setdefault(
                advisory_id,
                {
                    "id": advisory_id,
                    "aliases": [],
                    "severity": NPM_SEVERITIES.get(str(via.get("severity")), "unknown"),
                    "description": str(via["title"]) if via.get("title") else None,
                    "url": url or None,
                    "packages": [],
                },
            )
            package = f"{via.get('name', name)} {via.get('range', '')}".strip()
            if package not in entry["packages"]:
                entry["packages"].append(package)
    return list(found.values())


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("--directory", default=".", help="directory with a package-lock.json")
    args = parser.parse_args(argv, namespace=Arguments())
    return audit_report.record(
        audit_report.report_directory(),
        audit_report.label("npm", args.directory),
        lambda: npm_findings(audit_report.run_tool(["npm", "audit", "--json"], args.directory)),
    )


if __name__ == "__main__":
    sys.exit(audit_report.guarded(main, sys.argv[1:]))
