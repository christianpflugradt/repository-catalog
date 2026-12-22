"""Require the one root .shellcheckrc and run ShellCheck on every tracked shell script."""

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


CONFIG = Path(".shellcheckrc")
SHELLCHECK_FINDINGS = 1
INVALID_CONFIG = "SC1134"
SHELLCHECK = ["shellcheck", f"--rcfile={CONFIG}", "--"]


def config_violations(text: str) -> list[str]:
    lines = [line.strip() for line in text.splitlines()]
    settings = {line for line in lines if not line.startswith("#")}
    failures = [f".shellcheckrc: set {required}" for required in ("shell=sh", "enable=all") if required not in settings]
    for number, line in enumerate(lines, start=1):
        previous = lines[number - 2] if number > 1 else ""
        beside = line.partition("#")[2].strip()
        if line.startswith("disable=") and not (beside or (previous.startswith("#") and previous.strip("# "))):
            failures.append(f".shellcheckrc:{number}: each disable needs a reason in a comment beside or above it")
    return failures


def main() -> int:
    tracked = subprocess.run(["git", "ls-files", "-z"], check=True, capture_output=True).stdout.split(b"\0")
    others = [os.fsdecode(path) for path in tracked if path and Path(os.fsdecode(path)).name in {".shellcheckrc", "shellcheckrc"}]
    failures = config_violations(CONFIG.read_text(encoding="utf-8")) if CONFIG.is_file() else ["missing .shellcheckrc"]
    failures.extend(f"{path}: use only the root .shellcheckrc for ShellCheck" for path in others if path != str(CONFIG))
    scripts = analysed_scripts()
    if not scripts:
        failures.append("no tracked shell scripts")
    for failure in failures:
        print(f"FAIL: {failure}")
    if failures:
        return 1
    environment = {key: value for key, value in os.environ.items() if key != "SHELLCHECK_OPTS"}
    result = subprocess.run([*SHELLCHECK, *scripts], env=environment, capture_output=True, text=True, check=False)
    if result.returncode not in {0, SHELLCHECK_FINDINGS}:
        raise RuntimeError(f"ShellCheck exited {result.returncode}: {result.stderr.strip()}")
    if INVALID_CONFIG in result.stdout:
        raise RuntimeError("ShellCheck could not process .shellcheckrc")
    print(result.stdout, end="")
    return result.returncode


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: could not lint shell scripts ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
