"""Fail on tests without an assertion in tracked Rust sources that the exceptions file does not list."""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple, cast

RULE = "rust-tests-without-assertions"
EXCEPTIONS = Path(".please/exceptions") / f"{RULE}.txt"
PATTERNS = Path(__file__).with_name("ast-grep.yml").read_text(encoding="utf-8")
CHUNK = 200


class Match(NamedTuple):
    rule: str
    file: str
    line: int
    name: str


class ScanError(Exception):
    """The scan itself failed, which is never a verdict about the sources."""


def tracked_sources() -> list[str]:
    result = subprocess.run(["git", "ls-files", "-z", "--", "*.rs"], check=True, capture_output=True)
    sources = sorted({os.fsdecode(path) for path in result.stdout.split(b"\0") if path})
    missing = [path for path in sources if not Path(path).is_file()]
    if missing:
        raise ScanError(f"tracked file does not exist: {missing[0]}")
    return sources


def parse(line: str) -> Match:
    raw = cast("dict[str, object]", json.loads(line))
    rule = str(raw["ruleId"])
    position = cast("dict[str, dict[str, int]]", raw["range"])["start"]["line"] + 1
    name = ""
    if rule == RULE:
        variables = cast("dict[str, dict[str, dict[str, str]]]", raw["metaVariables"])
        name = variables["single"]["NAME"]["text"]
    return Match(rule, str(raw["file"]), position, name)


def scan(sources: list[str]) -> list[Match]:
    matches: list[Match] = []
    for start in range(0, len(sources), CHUNK):
        chunk = sources[start : start + CHUNK]
        result = subprocess.run(
            ["ast-grep", "scan", "--inline-rules", PATTERNS, "--json=stream", *chunk],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode or result.stderr.strip():
            raise ScanError(f"ast-grep exited with {result.returncode}")
        matches.extend(parse(line) for line in result.stdout.splitlines() if line)
    analysed = {match.file for match in matches if match.rule == "root"}
    if analysed != set(sources):
        raise ScanError(f"ast-grep analysed {len(analysed)} of {len(sources)} files")
    unparsable = sorted({match.file for match in matches if match.rule == "parse-error"})
    if unparsable:
        raise ScanError(f"cannot parse {unparsable[0]}")
    return [match for match in matches if match.rule == RULE]


def exceptions(sources: list[str], failures: list[str]) -> set[str]:
    entries: set[str] = set()
    if not EXCEPTIONS.is_file():
        return entries
    for number, line in enumerate(EXCEPTIONS.read_text(encoding="utf-8").splitlines(), 1):
        entry, _, reason = line.partition("#")
        entry = entry.strip()
        if not entry:
            continue
        path, separator, name = entry.partition("::")
        if not (separator and name and "*" not in entry and path in sources and reason.strip()):
            failures.append(f"{EXCEPTIONS}:{number}: expected 'path::name  # reason' for a tracked Rust file")
        entries.add(entry)
    return entries


def main() -> int:
    sources = tracked_sources()
    if not sources:
        print("FAIL: No tracked Rust sources")
        return 1
    failures: list[str] = []
    allowed = exceptions(sources, failures)
    found: set[str] = set()
    for match in scan(sources):
        key = f"{match.file}::{match.name}"
        found.add(key)
        if key not in allowed:
            failures.append(f"{match.file}:{match.line}: test without an assertion: {match.name}")
    failures.extend(f"{EXCEPTIONS}: {entry} no longer matches" for entry in sorted(allowed - found))
    for failure in failures:
        print(f"FAIL: {failure}")
    return int(bool(failures))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: {RULE} could not scan ({type(error).__name__}: {error})", file=sys.stderr)
        raise SystemExit(2) from error
