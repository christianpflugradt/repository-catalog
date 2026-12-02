"""Audit the lockfile of one Cargo directory and record the result."""

from __future__ import annotations

import argparse
import math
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

IMPACT_WEIGHTS = {"H": 0.56, "L": 0.22, "N": 0.0}


class Arguments(argparse.Namespace):
    directory: str = "."


def severity_of(score: float) -> str:
    for limit, name in ((9.0, "critical"), (7.0, "high"), (4.0, "medium")):
        if score >= limit:
            return name
    return "low"


def roundup(value: float) -> float:
    whole = round(value * 100000)
    return whole / 100000 if whole % 10000 == 0 else (math.floor(whole / 10000) + 1) / 10


def parse_vector(vector: str) -> dict[str, str]:
    parts: dict[str, str] = {}
    for item in vector.split("/")[1:]:
        key, value = item.split(":")
        parts[key] = value
    return parts


def impact_of(parts: dict[str, str], *, scope_changed: bool) -> float:
    base = 1 - (1 - IMPACT_WEIGHTS[parts["C"]]) * (1 - IMPACT_WEIGHTS[parts["I"]]) * (1 - IMPACT_WEIGHTS[parts["A"]])
    return 7.52 * (base - 0.029) - 3.25 * (base - 0.02) ** 15 if scope_changed else 6.42 * base


def exploitability_of(parts: dict[str, str], *, scope_changed: bool) -> float:
    privileges = {"N": 0.85, "L": 0.68 if scope_changed else 0.62, "H": 0.5 if scope_changed else 0.27}
    return (
        8.22
        * {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2}[parts["AV"]]
        * {"L": 0.77, "H": 0.44}[parts["AC"]]
        * privileges[parts["PR"]]
        * {"N": 0.85, "R": 0.62}[parts["UI"]]
    )


def cvss3_severity(vector: object) -> str | None:
    """Severity from a CVSS v3 base vector, or None when the vector is not a complete v3 vector."""
    text = str(vector)
    try:
        parts = parse_vector(text)
        if not text.startswith(("CVSS:3.0/", "CVSS:3.1/")):
            return None
        scope_changed = parts["S"] == "C"
        impact = impact_of(parts, scope_changed=scope_changed)
        exploit = exploitability_of(parts, scope_changed=scope_changed)
    except (KeyError, ValueError):
        return None
    if impact <= 0:
        return "low"
    return severity_of(roundup(min((impact + exploit) * (1.08 if scope_changed else 1), 10)))


def cargo_findings(output: str | bytes) -> list[Finding]:
    """Normalize `cargo audit --json`; warnings such as unmaintained crates are not vulnerabilities."""
    report = audit_report.as_object(audit_report.parse_json(output))
    found: dict[str, Finding] = {}
    for raw in audit_report.as_list(audit_report.as_object(report["vulnerabilities"])["list"]):
        item = audit_report.as_object(raw)
        advisory, package = audit_report.as_object(item["advisory"]), audit_report.as_object(item["package"])
        advisory_id = str(advisory["id"])
        entry = found.setdefault(
            advisory_id,
            {
                "id": advisory_id,
                "aliases": sorted(audit_report.as_strings(advisory.get("aliases"))),
                "severity": cvss3_severity(advisory.get("cvss")) or "unknown",
                "description": str(advisory["title"]) if advisory.get("title") else None,
                "url": str(advisory["url"]) if advisory.get("url") else None,
                "packages": [],
            },
        )
        entry["packages"].append(f"{package['name']} {package['version']}")
    return list(found.values())


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("--directory", default=".", help="directory with a Cargo.lock")
    args = parser.parse_args(argv, namespace=Arguments())
    return audit_report.record(
        audit_report.report_directory(),
        audit_report.label("cargo", args.directory),
        lambda: cargo_findings(audit_report.run_tool(["cargo", "audit", "--json"], args.directory)),
    )


if __name__ == "__main__":
    sys.exit(audit_report.guarded(main, sys.argv[1:]))
