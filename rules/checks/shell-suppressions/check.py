"""Fail on inline ShellCheck directives in tracked shell scripts; deviations belong in .shellcheckrc."""

import os
import re
import subprocess
import sys
from pathlib import Path

EXCEPTIONS_FILE = Path(".please/shell-exceptions.txt")
GENERATED = {"gradlew"}
SHELL_SHEBANG = re.compile(rb"^#!\s*(?:/\S*/)?(?:env\s+(?:-\S+\s+)*)?(?:sh|bash|zsh|dash|ksh|mksh|ash|fish)(?:\s|$)")


def first_line(path: str) -> bytes:
    with Path(path).open("rb") as handle:
        return handle.readline(256)


def discover() -> list[str]:
    """Scripts are found by content: *.sh, *.zsh or a shell shebang, in any directory."""
    listed = subprocess.run(["git", "ls-files", "-z", "--stage"], check=True, capture_output=True).stdout
    entries = [entry.split(b"\t", 1) for entry in listed.split(b"\0") if entry]
    # Opening every tracked file is slow in large repositories, so only files that git grep reports are read.
    grep = subprocess.run(["git", "grep", "-z", "-l", "-e", "^#!"], check=False, capture_output=True)
    if grep.returncode not in {0, 1} or grep.stderr:
        raise RuntimeError("git grep could not search the tracked files")
    marked = set(grep.stdout.split(b"\0"))
    # git grep skips symlinks, so their targets are always read.
    candidates = {
        os.fsdecode(path) for mode, path in entries if path.endswith((b".sh", b".zsh")) or path in marked or mode.startswith(b"120000")
    }
    files = [path for path in sorted(candidates) if Path(path).is_file() and Path(path).name not in GENERATED]
    return [path for path in files if path.endswith((".sh", ".zsh")) or SHELL_SHEBANG.match(first_line(path))]


def read_exceptions() -> list[str]:
    if not EXCEPTIONS_FILE.is_file():
        return []
    lines = [line.strip() for line in EXCEPTIONS_FILE.read_text(encoding="utf-8").splitlines()]
    return [line for line in lines if line and not line.startswith("#")]


def analysed_scripts() -> list[str]:
    """Scripts listed in the exceptions file are not analysed."""
    exceptions = read_exceptions()
    return [path for path in discover() if path not in exceptions]


DIRECTIVE = re.compile(r"(?:^|\s)#\s*shellcheck\s+([\w-]+)\s*=\s*(\S*)", re.IGNORECASE)


def inline_directives(path: str) -> list[str]:
    """Line-based scan: directive-like text in a here-document or string also fails."""
    failures: list[str] = []
    for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        match = DIRECTIVE.search(line)
        if match and (match.group(1).lower() != "source" or match.group(2) == "/dev/null"):
            failures.append(f"{path}:{number}: inline ShellCheck directive {match.group(1).lower()}")
    return failures


def main() -> int:
    scripts = analysed_scripts()
    failures = [failure for path in scripts for failure in inline_directives(path)]
    if not scripts:
        failures.append("no tracked shell scripts")
    for failure in failures:
        print(f"FAIL: {failure}")
    return 1 if failures else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: could not scan shell suppressions ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
