"""Require a new version in the same change whenever a Rule or Rule Set changes."""

import json
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import cast

# Imported rule resources must remain immutable.
sys.dont_write_bytecode = True

RULE_ROOTS = (".please/checks", ".please/reviews", "rules/checks", "rules/reviews")
SET_ROOT = "rulesets"
SET_FILES = ("ruleset.toml", "ruleset.yaml")
FALLBACK_BASE = "origin/main"
ARGUMENT_COUNT = 2
HEAD_SOURCE = {"pre-commit": "index", "pre-push": "HEAD", "check": "worktree"}

type Document = dict[str, object]


def git(*args: str) -> str | None:
    result = subprocess.run(["git", *args], capture_output=True, text=True, check=False)
    return result.stdout if result.returncode == 0 else None


def required_git(*args: str) -> str:
    output = git(*args)
    if output is None:
        raise RuntimeError(f"git {args[0]} failed")
    return output


def names(output: str) -> list[str]:
    return sorted(set(output.split("\0")) - {""})


def execution_point(context_file: str) -> str:
    context = cast("object", json.loads(Path(context_file).read_text(encoding="utf-8")))
    point = cast("dict[str, object]", context).get("execution_point") if isinstance(context, dict) else None
    if point not in HEAD_SOURCE:
        raise ValueError(f"unsupported execution point: {point}")
    return cast("str", point)


def base_revision(point: str) -> str | None:
    if point == "pre-commit":
        return "HEAD" if git("rev-parse", "--verify", "--quiet", "HEAD^{commit}") else None
    candidates = ["@{upstream}", FALLBACK_BASE] if point == "pre-push" else [FALLBACK_BASE]
    for candidate in candidates:
        if git("rev-parse", "--verify", "--quiet", f"{candidate}^{{commit}}"):
            return candidate
    raise RuntimeError(f"cannot compare: {' and '.join(candidates)} not found; fetch the base branch first")


def changed_files(point: str, base: str) -> list[str]:
    if point == "pre-commit":
        return names(required_git("diff", "--cached", "--name-only", "--no-renames", "-z"))
    if point == "pre-push":
        return names(required_git("diff", "--name-only", "--no-renames", "-z", base, "HEAD"))
    tracked = required_git("diff", "--name-only", "--no-renames", "-z", base)
    return names(tracked + required_git("ls-files", "--others", "--exclude-standard", "-z"))


def parse(text: str | None) -> Document | None:
    return None if text is None else tomllib.loads(text)


def read_base(base: str, name: str) -> Document | None:
    return parse(git("show", f"{base}:{name}"))


def read_head(point: str, name: str) -> Document | None:
    source = HEAD_SOURCE[point]
    if source == "worktree":
        path = Path(name)
        return parse(path.read_text(encoding="utf-8") if path.is_file() else None)
    return parse(git("show", f"HEAD:{name}" if source == "HEAD" else f":{name}"))


def rule_directory(name: str) -> str | None:
    for root in RULE_ROOTS:
        parts = name.removeprefix(f"{root}/").split("/") if name.startswith(f"{root}/") else []
        if len(parts) > 1:
            return f"{root}/{parts[0]}"
    return None


def versions(point: str, base: str, name: str) -> tuple[object, object] | None:
    """Return the version before and after, or None for a new or removed definition."""
    before, after = read_base(base, name), read_head(point, name)
    if before is None or after is None:
        return None
    return before.get("version"), after.get("version")


def members(definition: Document) -> list[str]:
    entries = cast("list[str | dict[str, str]]", definition.get("rules", []))
    return [entry if isinstance(entry, str) else entry["id"] for entry in entries]


def rule_failures(point: str, base: str, changed: list[str]) -> tuple[list[str], set[str]]:
    failures: list[str] = []
    raised: set[str] = set()
    for directory in sorted({found for name in changed if (found := rule_directory(name))}):
        pair = versions(point, base, f"{directory}/rule.toml")
        if pair is None:
            continue
        if pair[0] == pair[1]:
            files = ", ".join(sorted(name.removeprefix(f"{directory}/") for name in changed if name.startswith(f"{directory}/")))
            failures.append(f"{directory} changed ({files}) but its version is still {pair[0]}")
        else:
            raised.add(directory)
    return failures, raised


def set_failures(point: str, base: str, changed: list[str], raised: set[str]) -> list[str]:
    failures: list[str] = []
    edited_files = [name for name in changed if name.startswith(f"{SET_ROOT}/") and name.rpartition("/")[2] in SET_FILES]
    if not edited_files and not raised:
        return failures
    for name in names(required_git("ls-tree", "-r", "--name-only", "-z", base, "--", SET_ROOT)):
        directory, _, file = name.rpartition("/")
        if file != "ruleset.toml" or directory.count("/") != 1:
            continue
        edited = [f"{directory}/{file}" for file in SET_FILES if f"{directory}/{file}" in edited_files]
        pair = versions(point, base, name)
        if pair is None or pair[0] != pair[1]:
            continue
        raised_members = [member for member in members(read_head(point, name) or {}) if member in raised]
        if edited or raised_members:
            reason = ", ".join([*edited, *(f"{member} version" for member in raised_members)])
            failures.append(f"{directory} changed ({reason}) but its version is still {pair[0]}")
    return failures


def main() -> int:
    if len(sys.argv) != ARGUMENT_COUNT:
        raise ValueError("expected 1 argument: context file")
    point = execution_point(sys.argv[1])
    base = base_revision(point)
    if base is None:
        print("PASS rule-versions: no previous commit to compare with")
        return 0
    changed = changed_files(point, base)
    failures, raised = rule_failures(point, base, changed)
    failures.extend(set_failures(point, base, changed, raised))
    for failure in failures:
        print(f"FAIL rule-versions: {failure}")
    if not failures:
        print(f"PASS rule-versions: changed Rules and Rule Sets declare a new version ({point})")
    return int(bool(failures))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError, KeyError, tomllib.TOMLDecodeError) as exc:
        print(f"ERROR rule-versions: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(2)
    except Exception as exc:  # A crash is a technical failure, never a FAIL verdict.
        print(f"ERROR: unexpected {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(2) from exc
