"""The shared contract of the dependency audit actions: record one scan as a report file, judge all recorded reports.

Every audit action records one report file per scan in one directory; `report` reads that directory, renders the
GitHub step summary and fails when a scan did not complete or a finding reaches the threshold. This module knows no
ecosystem. Findings of unknown severity always reach the threshold, unless a repository suppressed them for a limited
time in its suppression file.
"""

import argparse
import json
import logging
import os
import re
import subprocess
import sys
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal, NotRequired, TypedDict, TypeGuard, cast

# Imported action resources must remain immutable.
sys.dont_write_bytecode = True

SCHEMA = 1
SEVERITIES = ("low", "medium", "high", "critical")
FINDING_KEYS = ("id", "aliases", "severity", "description", "url", "packages")
STATUSES = ("complete", "error")
FINDINGS_EXIT = 1
ERROR_EXIT = 2
DESCRIPTION_LIMIT = 200
DEFAULT_SUPPRESSIONS = Path(".github/dependency-audit-suppressions.toml")
SUPPRESSION_KEYS = ("id", "reason", "until", "packages")
MAX_SUPPRESSION_DAYS = 183


class Finding(TypedDict):
    id: str
    aliases: list[str]
    severity: str
    description: str | None
    url: str | None
    packages: list[str]


class Report(TypedDict):
    schema: int
    name: str
    status: str
    findings: list[Finding]
    error: NotRequired[str]


class Arguments(argparse.Namespace):
    command: str = ""
    fail_on: str = ""
    directory: str | None = None
    suppressions: str | None = None


def parse_json(text: str | bytes) -> object:
    return cast("object", json.loads(text))


def is_object(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict)


def is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def as_object(value: object) -> dict[str, object]:
    if not is_object(value):
        raise TypeError(f"expected a JSON object, got {type(value).__name__}")
    return value


def as_list(value: object) -> list[object]:
    if not is_list(value):
        raise TypeError(f"expected a JSON array, got {type(value).__name__}")
    return value


def as_strings(value: object) -> list[str]:
    return [str(item) for item in as_list(value or [])]


def first_line(value: object) -> str | None:
    return str(value or "").split("\n")[0][:DESCRIPTION_LIMIT] or None


def report_directory() -> Path:
    return Path(os.environ["RUNNER_TEMP"]) / "dependency-audit"


def label(tool: str, directory: str) -> str:
    return tool if directory == "." else f"{tool} {directory}"


def run_tool(command: list[str], directory: str, accepted: tuple[int, ...] = (0, 1)) -> bytes:
    """Run an audit tool and return its output; audit tools exit 1 when they found something, any other status is an error."""
    result = subprocess.run(command, cwd=directory, capture_output=True, check=False)
    if result.returncode not in accepted:
        raise RuntimeError(f"{command[0]} exited with {result.returncode}")
    if not result.stdout.strip():
        reason = result.stderr.decode(errors="replace").strip().splitlines()[:1]
        raise RuntimeError(f"{command[0]} produced no output (exit {result.returncode}){': ' + reason[0] if reason else ''}")
    return result.stdout


def document(name: str, status: str, findings: list[Finding], error: str | None = None) -> Report:
    result = Report(schema=SCHEMA, name=name, status=status, findings=findings)
    if error:
        result["error"] = error
    return result


def write(path: Path, content: Report, mode: Literal["w", "x"]) -> None:
    with path.open(mode, encoding="utf-8") as handle:
        json.dump(content, handle, indent=2)


def record(directory: Path, name: str, produce: Callable[[], list[Finding]]) -> int:
    """Record one scan. A placeholder that says the scan did not complete is written first, so that a scan which dies
    is never missing and never clean; the real result replaces it. A scan that fails technically is recorded and
    judged by `report`, so the step itself stays green and later audit steps still run."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-") + ".json")
    try:
        write(path, document(name, "error", [], "the scan did not complete"), "x")
    except FileExistsError:
        raise ValueError(f"the scan {name} is already recorded; call each audit action once per target") from None
    try:
        result = document(name, "complete", produce())
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as error:
        message = f"{type(error).__name__}: {error}"
        result = document(name, "error", [], message)
        print(f"::error title=Dependency audit::{name} could not be scanned: {message}")
    write(path, result, "w")
    print(f"{name}: {result['status']}, {len(result['findings'])} findings recorded.")
    return 0


def validate(content: object, path: Path) -> Report:
    """A report of another schema or shape is a technical error, never a clean result."""
    if not is_object(content) or content.get("schema") != SCHEMA:
        raise ValueError(f"{path} is not a dependency audit report of schema {SCHEMA}")
    if not isinstance(content.get("name"), str) or content.get("status") not in STATUSES:
        raise ValueError(f"{path} has no name or a status other than complete or error")
    findings = content.get("findings")
    if not is_list(findings):
        raise ValueError(f"{path} has no list of findings")
    for finding in findings:
        if not is_object(finding) or any(key not in finding for key in FINDING_KEYS):
            raise ValueError(f"{path} has a finding without all of: {', '.join(FINDING_KEYS)}")
        if finding["severity"] not in (*SEVERITIES, "unknown"):
            raise ValueError(f"{path} has a finding with the unsupported severity {finding['severity']!r}")
    return cast("Report", cast("object", content))


def load(directory: Path) -> list[Report]:
    paths = sorted(directory.glob("*.json"))
    if not paths:
        raise ValueError("no audit report was recorded; call at least one audit action before report")
    reports: list[Report] = []
    for path in paths:
        with path.open(encoding="utf-8") as handle:
            content = parse_json(handle.read())
        reports.append(validate(content, path))
    return reports


@dataclass(frozen=True)
class Suppression:
    id: str
    reason: str
    until: date
    packages: tuple[str, ...]

    def covers(self, item: Finding) -> bool:
        wanted = self.id.upper()
        if wanted not in (name.upper() for name in (item["id"], *item["aliases"])):
            return False
        return not self.packages or all(self.names(package) for package in item["packages"])

    def names(self, package: str) -> bool:
        return package in self.packages or package.split(" ", maxsplit=1)[0] in self.packages


def today() -> date:
    return datetime.now(UTC).date()


def parse_suppression(position: int, entry: object, latest: date) -> Suppression:
    where = f"suppression #{position}"
    if not is_object(entry):
        raise ValueError(f"{where} is not a table")
    if unknown := sorted(set(entry) - set(SUPPRESSION_KEYS)):
        raise ValueError(f"{where} has unknown keys: {', '.join(unknown)}")
    identifier, reason, until = entry.get("id"), entry.get("reason"), entry.get("until")
    if not isinstance(identifier, str) or not identifier.strip():
        raise ValueError(f"{where} needs a non-empty id")
    where = f"suppression {identifier}"
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError(f"{where} needs a non-empty reason")
    if type(until) is not date:
        raise ValueError(f"{where} needs until as a date such as 2027-03-31, without quotes")
    if until > latest:
        raise ValueError(f"{where} expires on {until}, later than the {MAX_SUPPRESSION_DAYS} days allowed (until {latest} at most)")
    packages = entry.get("packages", [])
    if not is_list(packages) or not all(isinstance(name, str) and name.strip() for name in packages):
        raise ValueError(f"{where} needs packages as a list of non-empty strings")
    return Suppression(identifier.strip(), reason.strip(), until, tuple(str(name) for name in packages))


def load_suppressions(path: Path | None, now: date) -> list[Suppression]:
    """Read the suppression file. Without a path the default file is optional; a named file must exist. Any defect is
    an error for the whole file, so a file is never applied partially or ignored."""
    required = path is not None
    path = path or DEFAULT_SUPPRESSIONS
    if not path.is_file():
        if required:
            raise ValueError(f"the suppression file {path} does not exist")
        return []
    try:
        with path.open("rb") as handle:
            content = tomllib.load(handle)
    except tomllib.TOMLDecodeError as error:
        raise ValueError(f"the suppression file {path} is not valid TOML: {error}") from error
    if unknown := sorted(set(content) - {"suppression"}):
        raise ValueError(f"{path} has unknown top-level keys: {', '.join(unknown)}; entries are [[suppression]] tables")
    entries = as_list(cast("object", content.get("suppression", [])))
    latest = now + timedelta(days=MAX_SUPPRESSION_DAYS)
    try:
        return [parse_suppression(position, entry, latest) for position, entry in enumerate(entries, 1)]
    except ValueError as error:
        raise ValueError(f"{path}: {error}") from error


def reaches(severity: str, threshold: str) -> bool:
    return severity == "unknown" or SEVERITIES.index(severity) >= SEVERITIES.index(threshold)


def ordering(finding: Finding) -> tuple[bool, int, str]:
    severity = finding["severity"]
    return (severity != "unknown", -SEVERITIES.index(severity) if severity in SEVERITIES else 0, finding["id"])


def render_finding(finding: Finding) -> str:
    advisory = f"[{finding['id']}]({finding['url']})" if finding.get("url") else finding["id"]
    return "| {} | {} | {} | {} | {} |".format(
        finding["severity"],
        advisory,
        ", ".join(finding["aliases"]) or "-",
        "; ".join(finding["packages"]) or "-",
        (finding.get("description") or "-").replace("|", "\\|"),
    )


@dataclass
class Judgement:
    blocking: list[Finding]
    suppressed: list[tuple[Finding, Suppression]]
    expired: list[Suppression]
    unused: list[Suppression]


def judge(reports: list[Report], suppressions: list[Suppression], now: date, threshold: str) -> Judgement:
    """Split the findings into those that count and those a live suppression covers. Entries that match no finding are
    unused, which only means something when every scan completed."""
    judgement = Judgement([], [], [], [])
    used: set[Suppression] = set()
    for item in reports:
        for found in item["findings"]:
            covering = next((entry for entry in suppressions if entry.covers(found)), None)
            if covering:
                used.add(covering)
            if covering and covering.until >= now:
                judgement.suppressed.append((found, covering))
            elif reaches(found["severity"], threshold):
                judgement.blocking.append(found)
    judgement.expired = [entry for entry in suppressions if entry in used and entry.until < now]
    if all(item["status"] == "complete" for item in reports):
        judgement.unused = [entry for entry in suppressions if entry not in used]
    return judgement


def render_suppressions(judgement: Judgement, now: date) -> list[str]:
    lines: list[str] = []
    if judgement.suppressed:
        lines += ["## Suppressed findings\n", "| Advisory | Packages | Reason | Until |", "| --- | --- | --- | --- |"]
        lines += [
            "| {} | {} | {} | {} |".format(found["id"], "; ".join(found["packages"]) or "-", entry.reason.replace("|", "\\|"), entry.until)
            for found, entry in judgement.suppressed
        ]
        lines.append("")
    for entry in judgement.expired:
        lines.append(f"- Suppression of {entry.id} expired on {entry.until}; its findings count again ({entry.reason})")
    for entry in judgement.unused:
        state = f"expired on {entry.until} and " if entry.until < now else ""
        lines.append(f"- Warning: the suppression of {entry.id} {state}matches no finding in any scan; the entry can be removed")
    return [*lines, ""] if judgement.expired or judgement.unused else lines


def render(reports: list[Report], threshold: str, judgement: Judgement | None = None, now: date | None = None) -> str:
    lines = ["# Dependency audit", "", f"Fails from severity `{threshold}`; findings of unknown severity always fail.", ""]
    for item in reports:
        if item["status"] != "complete":
            lines.append(f"## {item['name']}: scan failed\n\n{item.get('error', 'unknown error')}\n")
            continue
        findings = sorted(item["findings"], key=ordering)
        lines.append(f"## {item['name']}: {len(findings)} findings\n")
        if findings:
            lines += ["| Severity | Advisory | Aliases | Packages | Description |", "| --- | --- | --- | --- | --- |"]
        lines.extend(render_finding(finding) for finding in findings)
        lines.append("")
    if judgement:
        lines += render_suppressions(judgement, now or today())
    return "\n".join(lines)


def publish(text: str) -> None:
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with Path(summary).open("a", encoding="utf-8") as handle:
            _ = handle.write(text + "\n")
    else:
        print(text)


def report(directory: Path, threshold: str, suppressions: Path | None = None, now: date | None = None) -> int:
    reports = load(directory)
    now = now or today()
    try:
        entries = load_suppressions(suppressions, now)
    except ValueError as error:
        publish(f"# Dependency audit\n\nThe suppression file is invalid and nothing was judged: {error}\n")
        print(f"::error title=Dependency audit::invalid suppression file: {error}")
        return ERROR_EXIT
    judgement = judge(reports, entries, now, threshold)
    publish(render(reports, threshold, judgement, now))
    for entry in judgement.unused:
        print(f"::warning title=Dependency audit::the suppression of {entry.id} matches no finding; the entry can be removed")
    for entry in judgement.expired:
        print(f"::warning title=Dependency audit::the suppression of {entry.id} expired on {entry.until}")
    if any(item["status"] != "complete" for item in reports):
        return ERROR_EXIT
    blocking = [f["id"] for f in judgement.blocking]
    if blocking:
        print(f"FAIL: {len(blocking)} findings at or above {threshold}: {', '.join(sorted(set(blocking)))}")
        return FINDINGS_EXIT
    print(f"PASS: no findings at or above {threshold}")
    return 0


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    evaluate = commands.add_parser("report")
    _ = evaluate.add_argument("--fail-on", required=True, choices=SEVERITIES)
    _ = evaluate.add_argument("--directory", default=None, help="directory of the recorded reports; defaults to the runner's")
    _ = evaluate.add_argument("--suppressions", default=None, help=f"suppression file; defaults to {DEFAULT_SUPPRESSIONS} if it exists")
    args = parser.parse_args(argv, namespace=Arguments())
    directory = Path(args.directory) if args.directory else report_directory()
    return report(directory, args.fail_on, Path(args.suppressions) if args.suppressions else None)


def guarded(entry: Callable[[Sequence[str]], int], argv: Sequence[str]) -> int:
    """Run an entry point; a crash is a technical failure, never a verdict about findings."""
    try:
        return entry(argv)
    except SystemExit:
        raise
    except Exception as error:
        logging.getLogger(__name__).exception("ERROR: %s", type(error).__name__)
        return ERROR_EXIT


if __name__ == "__main__":
    sys.exit(guarded(main, sys.argv[1:]))
