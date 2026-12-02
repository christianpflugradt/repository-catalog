"""Require tracked shell scripts with an sh shebang; exceptions are listed in .please/shell-exceptions.txt."""

import os
import re
import subprocess
import sys
from pathlib import Path

EXCEPTIONS_FILE = Path(".please/shell-exceptions.txt")
GENERATED = {"gradlew"}
SHELL_SHEBANG = re.compile(rb"^#!\s*(?:/\S*/)?(?:env\s+(?:-\S+\s+)*)?(?:sh|bash|zsh|dash|ksh|mksh|ash|fish)(?:\s|$)")
SH_SHEBANG = re.compile(rb"^#!\s*(?:/bin/sh|/usr/bin/env\s+sh)(?:\s|$)")


def first_line(path: str) -> bytes:
    with Path(path).open("rb") as handle:
        return handle.readline(256)


def discover() -> list[str]:
    """Scripts are found by content: *.sh, *.zsh or a shell shebang, in any directory."""
    result = subprocess.run(["git", "ls-files", "-z"], check=True, capture_output=True)
    tracked = sorted(os.fsdecode(path) for path in result.stdout.split(b"\0") if path)
    files = [path for path in tracked if Path(path).is_file() and Path(path).name not in GENERATED]
    return [path for path in files if path.endswith((".sh", ".zsh")) or SHELL_SHEBANG.match(first_line(path))]


def read_exceptions() -> list[str]:
    if not EXCEPTIONS_FILE.is_file():
        return []
    lines = [line.strip() for line in EXCEPTIONS_FILE.read_text(encoding="utf-8").splitlines()]
    return [line for line in lines if line and not line.startswith("#")]


def main() -> int:
    scripts = discover()
    if not scripts:
        print("FAIL: no tracked shell scripts; import the shell ruleset only in repositories that have them")
        return 1
    unportable = [path for path in scripts if not SH_SHEBANG.match(first_line(path))]
    exceptions = read_exceptions()
    failures = [
        f"exception {entry!a} in {EXCEPTIONS_FILE}: "
        + ("wildcards are not allowed" if re.search(r"[*?\[]", entry) else "is not a tracked script without an sh shebang")
        + "; list full repository paths of existing scripts only"
        for entry in exceptions
        if entry not in unportable
    ]
    failures.extend(f"{path!a} needs the shebang #!/bin/sh or #!/usr/bin/env sh" for path in unportable if path not in exceptions)
    for failure in failures:
        print(f"FAIL: {failure}")
    return 1 if failures else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: could not verify shell scripts ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
