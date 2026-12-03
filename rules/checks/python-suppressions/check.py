"""Fail on inline tool suppressions in tracked Python sources."""

import os
import re
import subprocess
import sys
import tokenize
from pathlib import Path

SUPPRESSION = re.compile(
    r"""\#\s*(?:
        noqa\b
      | (?:ruff|pyright|basedpyright|pylint|flake8|isort)\s*:
      | type\s*:\s*ignore\b
      | (?:fmt|yapf)\s*:\s*(?:off|skip)\b
      | ast-grep-ignore\b
    )""",
    re.IGNORECASE | re.VERBOSE,
)


def inline_suppressions(path: Path) -> list[str]:
    with tokenize.open(path) as source:
        return [
            f"{path}:{token.start[0]}: inline suppression"
            for token in tokenize.generate_tokens(source.readline)
            if token.type == tokenize.COMMENT and SUPPRESSION.search(token.string)
        ]


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z", "--", "*.py"], check=True, capture_output=True)
    scripts = sorted({Path(os.fsdecode(path)) for path in result.stdout.split(b"\0") if path})
    failures = [failure for path in scripts for failure in inline_suppressions(path)]
    if not scripts:
        failures.append("No tracked Python sources")
    for failure in failures:
        print(f"FAIL: {failure}")
    return 1 if failures else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: could not scan Python suppressions ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
