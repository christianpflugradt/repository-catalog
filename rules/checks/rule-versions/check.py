"""Require a new version when a Rule, Rule Set or policy changes."""

import json
import os
import re
import subprocess
import sys
import tomllib
from datetime import date
from pathlib import Path
from typing import cast

# Imported rule resources must remain immutable.
sys.dont_write_bytecode = True

RULE_ROOTS = (".please/checks", ".please/reviews", ".please/rules/checks", ".please/rules/reviews", "rules/checks", "rules/reviews")
SET_ROOTS = ("rulesets", ".please/rulesets")
SET_FILES = ("ruleset.toml", "ruleset.yaml")
LEGACY_LOCAL = re.compile(r"\.please/(?:(?:checks|reviews)/[^/]+/rule\.toml|rule-sets/[^/]+\.toml)")
CURRENT_LOCAL = re.compile(r"\.please/(?:rules/(?:checks|reviews)/[^/]+/rule\.toml|rulesets/[^/]+/ruleset\.toml)")
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:\.(0|[1-9][0-9]*))?")
FALLBACK_BASE = "origin/main"
MAIN_REF = "refs/heads/main"
MISSING_BASE_REMEDY = f"fetch {FALLBACK_BASE}, or in a new repository push the initial commit to main first"
ARGUMENT_COUNT = 2
HEAD_SOURCE = {"pre-commit": "index", "pre-push": "HEAD", "check": "worktree"}
DECISION = "https://github.com/please-behave/why/blob/main/why/decisions/DEC-0039.yaml"
RULE_GUIDANCE = (
    "- Rule: PATCH when no change in results is intended (tests, documentation, refactoring, wording), "
    "MINOR for a change in behavior (stricter or looser checks, a new parameter), "
    "MAJOR for a replaced engine or a fundamentally different result."
)
SET_GUIDANCE = (
    "- Rule Set: PATCH for description, knowledge or a member's patch, "
    "MINOR for an added or removed member or a member's change in behavior, "
    "MAJOR for a substantial exchange of members or a member's major change."
)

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


def read_context(context_file: str) -> Document:
    context = cast("object", json.loads(Path(context_file).read_text(encoding="utf-8")))
    return cast("Document", context) if isinstance(context, dict) else {}


def execution_point(context: Document) -> str:
    point = context.get("execution_point")
    if point not in HEAD_SOURCE:
        raise ValueError(f"unsupported execution point: {point}")
    return cast("str", point)


def creates_remote_main(context: Document) -> bool:
    """Git reports a create only when the remote itself has no main, so local tracking refs cannot fake it."""
    push = context.get("push")
    updates = cast("Document", push).get("updates") if isinstance(push, dict) else None
    if not isinstance(updates, list):
        return False
    for item in cast("list[object]", updates):
        update = cast("Document", item) if isinstance(item, dict) else {}
        if update.get("is_head") is True and update.get("kind") == "create" and update.get("remote_ref") == MAIN_REF:
            return True
    return False


def pre_commit_base() -> str | None:
    """Compare with the last pushed state, which an amend of an unpushed commit keeps as the base."""
    if not git("rev-parse", "--verify", "--quiet", "HEAD^{commit}"):
        return None
    pushed = git("merge-base", "HEAD", "@{upstream}")
    return pushed.strip() if pushed else "HEAD"


def base_revision(point: str, context: Document) -> str | None:
    if point == "pre-commit":
        return pre_commit_base()
    candidates = ["@{upstream}", FALLBACK_BASE] if point == "pre-push" else [FALLBACK_BASE]
    for candidate in candidates:
        if git("rev-parse", "--verify", "--quiet", f"{candidate}^{{commit}}"):
            return candidate
    if point == "pre-push" and creates_remote_main(context):
        return required_git("hash-object", "-t", "tree", os.devnull).strip()
    raise RuntimeError(f"cannot compare: {' and '.join(candidates)} not found; {MISSING_BASE_REMEDY}")


def changed_files(point: str, base: str) -> list[str]:
    if point == "pre-commit":
        return names(required_git("diff", "--cached", "--name-only", "--no-renames", "-z", base))
    if point == "pre-push":
        return names(required_git("diff", "--name-only", "--no-renames", "-z", base, "HEAD"))
    tracked = required_git("diff", "--name-only", "--no-renames", "-z", base)
    return names(tracked + required_git("ls-files", "--others", "--exclude-standard", "-z"))


def local_layout_failure(point: str) -> str | None:
    if point == "pre-push":
        paths = names(required_git("ls-tree", "-r", "--name-only", "-z", "HEAD", "--", ".please"))
    elif point == "pre-commit":
        paths = names(required_git("ls-files", "--cached", "-z", "--", ".please"))
    else:
        paths = names(required_git("ls-files", "--cached", "--others", "--exclude-standard", "-z", "--", ".please"))
        paths = [path for path in paths if Path(path).is_file()]
    legacy = next((path for path in paths if LEGACY_LOCAL.fullmatch(path)), None)
    current = next((path for path in paths if CURRENT_LOCAL.fullmatch(path)), None)
    if legacy and current:
        return f"mixed local layouts: {legacy} and {current}"
    return None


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


def parse_version(version: object) -> tuple[int, int, int] | None:
    """Read A.B or A.B.C; A.B equals A.B.0."""
    match = VERSION.fullmatch(version) if isinstance(version, str) else None
    return None if match is None else (int(match[1]), int(match[2]), int(match[3] or 0))


def definition_content(document: Document) -> Document:
    return {key: value for key, value in document.items() if key not in {"kind", "format"}}


def unchanged(pair: tuple[object, object]) -> bool:
    return (parsed := parse_version(pair[0])) is not None and parsed == parse_version(pair[1])


def invalid_version(name: str, pair: tuple[object, object]) -> str | None:
    if parse_version(pair[1]) is not None:
        return None
    return f"{name} declares the invalid version {pair[1]!r}; use A.B or A.B.C"


def is_definition(name: str) -> bool:
    directory, _, file = name.rpartition("/")
    if file == "rule.toml":
        return rule_directory(name) == directory
    if file == "ruleset.toml":
        return directory.rpartition("/")[0] in SET_ROOTS
    return file == "policy.toml"


def new_definition_failures(point: str, base: str, changed: list[str]) -> list[str]:
    failures: list[str] = []
    for name in changed:
        if not is_definition(name) or read_base(base, name) is not None:
            continue
        after = read_head(point, name)
        if after is not None and (message := invalid_version(name, (None, after.get("version")))):
            failures.append(message)
    return failures


def shared_paths(point: str, base: str, directory: str) -> list[str]:
    definition = read_head(point, f"{directory}/rule.toml") or read_base(base, f"{directory}/rule.toml") or {}
    return [path.rstrip("/") for path in cast("list[str]", definition.get("shared_paths", []))]


def members(definition: Document) -> list[str]:
    entries = cast("list[str | dict[str, str]]", definition.get("rules", []))
    return [entry if isinstance(entry, str) else entry["id"] for entry in entries]


def affected_rules(point: str, base: str, changed: list[str]) -> dict[str, list[str]]:
    """Map each Rule directory to the changed files that require a new version."""
    affected: dict[str, set[str]] = {}
    for name in changed:
        if directory := rule_directory(name):
            affected.setdefault(directory, set()).add(name.removeprefix(f"{directory}/"))
    for name in names(required_git("ls-tree", "-r", "--name-only", "-z", base, "--", *RULE_ROOTS)):
        directory = rule_directory(name)
        if directory is None or name != f"{directory}/rule.toml":
            continue
        for path in shared_paths(point, base, directory):
            hits = {f"shared {file}" for file in changed if file == path or file.startswith(f"{path}/")}
            if hits:
                affected.setdefault(directory, set()).update(hits)
    return {directory: sorted(files) for directory, files in sorted(affected.items())}


def rule_failures(point: str, base: str, changed: list[str]) -> tuple[list[str], set[str], bool]:
    failures: list[str] = []
    raised: set[str] = set()
    stale = False
    for directory, files in affected_rules(point, base, changed).items():
        name = f"{directory}/rule.toml"
        before, after = read_base(base, name), read_head(point, name)
        if before is None or after is None:
            continue
        if "rule.toml" in files and definition_content(before) == definition_content(after):
            files.remove("rule.toml")
        if not files:
            continue
        pair = before.get("version"), after.get("version")
        if message := invalid_version(name, pair):
            failures.append(message)
        elif unchanged(pair):
            failures.append(f"{directory} changed ({', '.join(files)}) but its version is still {pair[0]}")
            stale = True
        else:
            raised.add(directory)
    return failures, raised, stale


def set_failures(point: str, base: str, changed: list[str], raised: set[str]) -> tuple[list[str], bool]:
    failures: list[str] = []
    stale = False
    edited_files = {
        name for name in changed if name.startswith(tuple(f"{root}/" for root in SET_ROOTS)) and name.rpartition("/")[2] in SET_FILES
    }
    if not edited_files and not raised:
        return failures, stale
    for name in names(required_git("ls-tree", "-r", "--name-only", "-z", base, "--", *SET_ROOTS)):
        directory, _, file = name.rpartition("/")
        if file != "ruleset.toml" or directory.rpartition("/")[0] not in SET_ROOTS:
            continue
        before, after = read_base(base, name), read_head(point, name)
        if before is None or after is None:
            continue
        edited = [f"{directory}/{file}" for file in SET_FILES if f"{directory}/{file}" in edited_files]
        if name in edited and definition_content(before) == definition_content(after):
            edited.remove(name)
        raised_members = [member for member in members(after) if member in raised]
        if not (edited or raised_members):
            continue
        pair = before.get("version"), after.get("version")
        if message := invalid_version(name, pair):
            failures.append(message)
        elif unchanged(pair):
            reason = ", ".join([*edited, *(f"{member} version" for member in raised_members)])
            failures.append(f"{directory} changed ({reason}) but its version is still {pair[0]}")
            stale = True
    return failures, stale


def version_guidance(*, stale_rules: bool, stale_sets: bool) -> str | None:
    if not (stale_rules or stale_sets):
        return None
    blocks = [RULE_GUIDANCE] if stale_rules else []
    blocks += [SET_GUIDANCE] if stale_sets else []
    return "\n".join(
        ["Raise the version part that fits the change:", *blocks, "With a two-part version, MINOR also covers PATCH.", f"See {DECISION}"]
    )


def normalize_policy_value(value: object) -> object:
    if isinstance(value, str):
        return value.replace("\r\n", "\n").replace("\r", "\n")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, list):
        return [normalize_policy_value(item) for item in cast("list[object]", value)]
    if isinstance(value, dict):
        return {key: normalize_policy_value(item) for key, item in cast("Document", value).items()}
    return value


def assignment_order(assignment: Document) -> tuple[str, str, str, list[str], list[tuple[str, str]]]:
    rule_set = cast("dict[str, str]", assignment["rule_set"])
    stages = cast("list[dict[str, str]]", assignment["stages"])
    return (
        rule_set["source"],
        rule_set["path"],
        rule_set["id"],
        cast("list[str]", assignment["classes"]),
        [(stage["date"], stage["minimum_version"]) for stage in stages],
    )


def policy_content(document: Document) -> Document:
    content = cast("Document", normalize_policy_value(definition_content(document)))
    _ = content.pop("version", None)
    classes = cast("dict[str, Document]", content.get("classes", {}))
    for selector in classes.values():
        for field in ("repositories", "values"):
            if field in selector:
                cast("list[str]", selector[field]).sort()
    assignments = cast("list[Document]", content.get("assignments", []))
    for assignment in assignments:
        cast("list[str]", assignment["classes"]).sort()
        cast("list[dict[str, str]]", assignment["stages"]).sort(key=lambda stage: stage["date"])
    assignments.sort(key=assignment_order)
    return content


def policy_failures(point: str, base: str, changed: list[str]) -> list[str]:
    failures: list[str] = []
    for name in changed:
        if name.rpartition("/")[2] != "policy.toml":
            continue
        before, after = read_base(base, name), read_head(point, name)
        if before is None or after is None or policy_content(before) == policy_content(after):
            continue
        pair = before.get("version"), after.get("version")
        if message := invalid_version(name, pair):
            failures.append(message)
        elif unchanged(pair):
            failures.append(f"{name} changed but its version is still {pair[0]}")
    return failures


def main() -> int:
    if len(sys.argv) != ARGUMENT_COUNT:
        raise ValueError("expected 1 argument: context file")
    context = read_context(sys.argv[1])
    point = execution_point(context)
    if message := local_layout_failure(point):
        print(f"FAIL rule-versions: {message}")
        return 1
    base = base_revision(point, context)
    if base is None:
        print("PASS rule-versions: no previous commit to compare with")
        return 0
    changed = changed_files(point, base)
    failures = new_definition_failures(point, base, changed)
    rule_messages, raised, stale_rules = rule_failures(point, base, changed)
    failures.extend(rule_messages)
    set_messages, stale_sets = set_failures(point, base, changed, raised)
    failures.extend(set_messages)
    failures.extend(policy_failures(point, base, changed))
    for failure in failures:
        print(f"FAIL rule-versions: {failure}")
    if guidance := version_guidance(stale_rules=stale_rules, stale_sets=stale_sets):
        print(guidance)
    if not failures:
        print(f"PASS rule-versions: changed Rules, Rule Sets and policies declare a new version ({point})")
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
