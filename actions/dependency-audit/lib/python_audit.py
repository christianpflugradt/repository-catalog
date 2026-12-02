"""Audit the uv lockfile of one Python project directory and record the result."""

from __future__ import annotations

import argparse
import sys
import tempfile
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
    directory: str = "."


def pip_findings(output: str | bytes) -> list[Finding]:
    """Normalize `pip-audit --format json`; pip-audit reports no severity, so every finding is unknown."""
    found: dict[str, Finding] = {}
    for raw in audit_report.as_list(audit_report.as_object(audit_report.parse_json(output))["dependencies"]):
        dependency = audit_report.as_object(raw)
        for item in audit_report.as_list(dependency.get("vulns") or []):
            vulnerability = audit_report.as_object(item)
            advisory_id = str(vulnerability["id"])
            entry = found.setdefault(
                advisory_id,
                {
                    "id": advisory_id,
                    "aliases": sorted(audit_report.as_strings(vulnerability.get("aliases"))),
                    "severity": "unknown",
                    "description": audit_report.first_line(vulnerability.get("description")),
                    "url": f"https://osv.dev/vulnerability/{advisory_id}",
                    "packages": [],
                },
            )
            entry["packages"].append(f"{dependency['name']} {dependency['version']}")
    return list(found.values())


def locked_findings(directory: str) -> list[Finding]:
    """Audit exactly the locked versions: export the lock as pinned requirements and audit them without resolving anything."""
    exported = audit_report.run_tool(
        ["uv", "export", "--locked", "--no-hashes", "--no-emit-project", "--format", "requirements-txt"], directory, accepted=(0,)
    )
    with tempfile.TemporaryDirectory() as scratch:
        requirements = Path(scratch) / "requirements.txt"
        _ = requirements.write_bytes(exported)
        command = [
            "pip-audit",
            "--requirement",
            str(requirements),
            "--no-deps",
            "--disable-pip",
            "--format",
            "json",
            "--progress-spinner",
            "off",
        ]
        return pip_findings(audit_report.run_tool(command, "."))


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("--directory", default=".", help="directory with a pyproject.toml and a uv.lock")
    args = parser.parse_args(argv, namespace=Arguments())
    return audit_report.record(
        audit_report.report_directory(), audit_report.label("python", args.directory), lambda: locked_findings(args.directory)
    )


if __name__ == "__main__":
    sys.exit(audit_report.guarded(main, sys.argv[1:]))
