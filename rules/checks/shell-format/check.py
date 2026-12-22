"""Verify shfmt formatting of tracked shell scripts as POSIX sh without changing files."""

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


EDITORCONFIG = Path(".editorconfig")
REQUIRED = {"shell_variant": "posix", "simplify": "true"}
SHFMT_DIFFERENCES = 1


def editorconfig_violations(text: str) -> list[str]:
    """shfmt reads dialect and simplification from the [*] section, so they also apply to scripts without extension."""
    section = ""
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
        elif section == "*" and "=" in line and not line.startswith(("#", ";")):
            key, _, value = line.partition("=")
            values[key.strip().lower()] = value.strip().lower()
    return [f".editorconfig: set {key} = {value} in the [*] section" for key, value in REQUIRED.items() if values.get(key) != value]


def main() -> int:
    failures = editorconfig_violations(EDITORCONFIG.read_text(encoding="utf-8")) if EDITORCONFIG.is_file() else ["missing .editorconfig"]
    scripts = analysed_scripts()
    if not scripts:
        failures.append("no tracked shell scripts")
    for failure in failures:
        print(f"FAIL: {failure}")
    if failures:
        return 1
    found = subprocess.run(["shfmt", "-f", "--", *scripts], capture_output=True, text=True, check=False)
    if found.returncode or sorted(found.stdout.splitlines()) != scripts:
        raise RuntimeError("shfmt did not recognise every discovered script")
    result = subprocess.run(["shfmt", "-d", "--", *scripts], capture_output=True, text=True, check=False)
    if result.returncode == 0:
        return 0
    # shfmt also exits 1 for syntax errors, but only differences appear on standard output.
    if result.returncode == SHFMT_DIFFERENCES and result.stdout:
        print(result.stdout, end="")
        print("FAIL: shfmt would reformat these scripts; run mise run format")
        return 1
    raise RuntimeError(f"shfmt exited {result.returncode}: {result.stderr.strip()}")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: could not verify shell formatting ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
