"""Forbid mise tasks as the basis of local Rules and a test task in the root mise.toml."""

import json
import re
import sys
import tomllib
from pathlib import Path
from typing import cast

# Imported rule resources must remain immutable.
sys.dont_write_bytecode = True

POINTS = ("pre-commit", "check")
EXPECTED_ARGUMENTS = 2
MISE_TASK = re.compile(r"(?<![\w.-])mise(?:\s+-\S+)*\s+(?:run|r|tasks\s+run|tasks\s+r)(?![\w-])")
LEGACY_RULES = (".please/checks/*/rule.toml", ".please/reviews/*/rule.toml")
CURRENT_RULES = (".please/rules/checks/*/rule.toml", ".please/rules/reviews/*/rule.toml")


def mapping(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


def execution_point(context_file: str) -> str:
    with Path(context_file).open(encoding="utf-8") as handle:
        document = cast("object", json.load(handle))
    point = mapping(document).get("execution_point")
    if point not in POINTS:
        raise ValueError(f"unsupported execution point: {point}")
    return cast("str", point)


def read_toml(path: Path) -> dict[str, object]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"{path} is not valid UTF-8 TOML: {exc}") from None


def runs_task(text: str) -> bool:
    return MISE_TASK.search(text) is not None


def rule_violations(rule_file: Path) -> list[str]:
    command = mapping(read_toml(rule_file).get("check")).get("command")
    if not isinstance(command, str):
        return []
    texts = {rule_file.as_posix(): command}
    for script in sorted(rule_file.parent.iterdir()):
        if script.is_file() and script.name != "rule.toml" and script.name in command:
            texts[script.as_posix()] = script.read_text(encoding="utf-8")
    return [f"{source} runs a mise task" for source, text in texts.items() if runs_task(text)]


def violations(root: Path) -> list[str]:
    found: list[str] = []
    legacy = sorted(path.relative_to(root) for pattern in LEGACY_RULES for path in root.glob(pattern) if path.is_file())
    current = sorted(path.relative_to(root) for pattern in CURRENT_RULES for path in root.glob(pattern) if path.is_file())
    if legacy and current:
        found.append(f"mixed local layouts: {legacy[0]} and {current[0]}")
    for rule_file in (*legacy, *current):
        found.extend(rule_violations(rule_file))
    mise = root / "mise.toml"
    if mise.is_file() and "test" in mapping(read_toml(mise).get("tasks")):
        found.append("mise.toml defines a test task")
    return found


def main() -> int:
    if len(sys.argv) != EXPECTED_ARGUMENTS:
        raise ValueError("expected argument: context file")
    point = execution_point(sys.argv[1])
    found = violations(Path.cwd())
    for message in found:
        print(f"FAIL: {message}")
    if not found:
        print(f"PASS: no local Rule runs a mise task and mise.toml defines no test task ({point})")
    return 1 if found else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(2)
    except Exception as exc:
        print(f"ERROR: unexpected {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(2) from exc
