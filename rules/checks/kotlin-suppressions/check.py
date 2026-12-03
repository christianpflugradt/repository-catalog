"""Fail on inline lint, compiler, formatting and ast-grep suppressions in tracked Kotlin sources."""

import os
import re
import subprocess
import sys
from pathlib import Path

TOKEN = re.compile(r'//[^\n]*|/\*.*?\*/|""".*?"""|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])+\'|[^/"\']+|.', re.DOTALL)
ANNOTATION = re.compile(r"@(?:\w+\s*:\s*)?(?:\w+\.)*Suppress(?:Warnings)?\b")
DIRECTIVE = re.compile(r"ktlint[-:]disable|\bast-grep-ignore\b")


def pattern_for(token: str) -> re.Pattern[str] | None:
    if token.startswith(("//", "/*")):
        return DIRECTIVE
    return None if token.startswith(('"', "'")) else ANNOTATION


def inline_suppressions(path: Path) -> list[str]:
    source = path.read_text(encoding="utf-8")
    failures: list[str] = []
    for token in TOKEN.finditer(source):
        pattern = pattern_for(token.group())
        hit = pattern.search(token.group()) if pattern else None
        if hit:
            failures.append(f"{path}:{source.count(chr(10), 0, token.start() + hit.start()) + 1}: inline suppression")
    return failures


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z", "--", "*.kt", "*.kts"], check=True, capture_output=True)
    sources = sorted({Path(os.fsdecode(path)) for path in result.stdout.split(b"\0") if path})
    failures = [failure for path in sources for failure in inline_suppressions(path)]
    if not any(path.suffix == ".kt" for path in sources):
        failures.append("No tracked Kotlin sources")
    for failure in failures:
        print(f"FAIL: {failure}")
    return 1 if failures else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: could not scan Kotlin suppressions ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
