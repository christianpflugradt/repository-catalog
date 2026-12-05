"""Fail on TODO and FIXME markers in tracked text files that link no issue and are not listed in the exceptions file."""

import os
import re
import subprocess
import sys
from pathlib import Path

# Imported rule resources must remain immutable.
sys.dont_write_bytecode = True

RULE = "todo-tracking"
EXCEPTIONS = Path(".please/exceptions") / f"{RULE}.txt"
MARKER = re.compile(r"\b(?:TODO|FIXME)\b")
ISSUE = re.compile(r"#\d+\b|/issues/\d+\b")


def tracked_files() -> list[str]:
    result = subprocess.run(["git", "ls-files", "-z", "--cached"], check=True, capture_output=True)
    paths = {os.fsdecode(path) for path in result.stdout.split(b"\0") if path}
    return sorted(path for path in paths if Path(path).is_file())


def scanned(files: list[str]) -> list[str]:
    return [path for path in files if path != EXCEPTIONS.as_posix()]


def read_text(path: str) -> str | None:
    data = Path(path).read_bytes()
    if b"\0" in data:
        return None
    return data.decode("utf-8", errors="replace")


def untracked_markers(text: str) -> list[int]:
    return [number for number, line in enumerate(text.splitlines(), 1) if MARKER.search(line) and not ISSUE.search(line)]


def exceptions(files: list[str], failures: list[str]) -> set[str]:
    entries: set[str] = set()
    if not EXCEPTIONS.is_file():
        return entries
    for number, line in enumerate(EXCEPTIONS.read_text(encoding="utf-8").splitlines(), 1):
        entry, _, reason = line.partition("#")
        path = entry.strip()
        if not path:
            continue
        if "*" in path or path not in files or not reason.strip():
            failures.append(f"{EXCEPTIONS}:{number}: expected 'path  # reason' for a tracked file")
        entries.add(path)
    return entries


def main() -> int:
    files = tracked_files()
    failures: list[str] = []
    allowed = exceptions(files, failures)
    found: set[str] = set()
    for path in scanned(files):
        text = read_text(path)
        if text is None:
            continue
        for number in untracked_markers(text):
            found.add(path)
            if path not in allowed:
                failures.append(f"{path}:{number}: TODO or FIXME without an issue link")
    failures.extend(f"{EXCEPTIONS}: {path} no longer matches" for path in sorted(allowed - found))
    for failure in failures:
        print(f"FAIL: {failure}")
    if not failures:
        print("PASS: every TODO and FIXME links an issue")
    return int(bool(failures))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: {RULE} could not scan ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
