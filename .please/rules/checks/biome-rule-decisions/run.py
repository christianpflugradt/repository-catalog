"""Compare the rules of the shared Biome definition with the stable rules of the pinned Biome."""

import re
import subprocess
import sys
import tempfile
from pathlib import Path

SHARED = Path("rules/checks/typescript-lint/biome.jsonc")
ALL_RULES = '{"linter": {"rules": {"preset": "all"}}}'
GROUP = re.compile(r'^      "(\w+)": \{$')
DECISION = re.compile(r'^        "(\w+)": ')
ENABLED = re.compile(r"^\s+(\w+/\w+)$", re.MULTILINE)


def decided() -> set[str]:
    rules: set[str] = set()
    group = ""
    for line in SHARED.read_text(encoding="utf-8").partition('\n  "overrides"')[0].splitlines():
        if match := GROUP.match(line):
            group = match[1]
        elif (match := DECISION.match(line)) and group != "nursery":
            rules.add(f"{group}/{match[1]}")
    return rules


def available() -> set[str]:
    with tempfile.TemporaryDirectory() as directory:
        _ = Path(directory, "biome.jsonc").write_text(ALL_RULES, encoding="utf-8")
        result = subprocess.run(["biome", "rage", "--linter"], cwd=directory, capture_output=True, text=True, check=False)
    rules = set(ENABLED.findall(result.stdout))
    if result.returncode or not rules:
        raise RuntimeError("Biome did not list its rules")
    return rules


def main() -> int:
    known, stable = decided(), available()
    if not known:
        raise RuntimeError(f"No rule decisions found in {SHARED}")
    failures = [f"{rule}: decide this rule in {SHARED}" for rule in sorted(stable - known)]
    failures.extend(f"{rule}: the pinned Biome has no such stable rule" for rule in sorted(known - stable))
    for failure in failures:
        print(f"FAIL: {failure}")
    return int(bool(failures))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(2) from error
    except Exception as error:
        print(f"ERROR: could not compare the Biome rules ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
