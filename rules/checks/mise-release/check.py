"""Require the release task in the root mise.toml, defined locally or included from the shared task group."""

import json
import re
import stat
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import cast

# Imported rule resources must remain immutable.
sys.dont_write_bytecode = True

SNAPSHOTS = {"pre-commit": "worktree", "check": "worktree", "pre-push": "head"}
REGULAR_MODES = (b"100644", b"100755")
EXPECTED_ARGUMENTS = 2


def mapping(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


def execution_point(context_file: str) -> str:
    with Path(context_file).open(encoding="utf-8") as handle:
        document = cast("object", json.load(handle))
    point = mapping(document).get("execution_point")
    if not isinstance(point, str) or not point:
        raise ValueError("run context has no execution point")
    return point


def select_snapshot(point: str) -> str:
    if point not in SNAPSHOTS:
        raise ValueError(f"unsupported execution point: {point}")
    return SNAPSHOTS[point]


def read_head(name: str) -> bytes | None:
    listed = subprocess.run(["git", "ls-tree", "-z", "HEAD", "--", f":(literal){name}"], capture_output=True, check=False)
    if listed.returncode != 0:
        raise RuntimeError(listed.stderr.decode(errors="replace").strip())
    if not listed.stdout:
        return None
    if listed.stdout.split(b" ", 1)[0] not in REGULAR_MODES:
        raise RuntimeError(f"{name} is not a regular file in HEAD")
    shown = subprocess.run(["git", "show", f"HEAD:{name}"], capture_output=True, check=False)
    if shown.returncode != 0:
        raise RuntimeError(shown.stderr.decode(errors="replace").strip())
    return shown.stdout


def read_worktree(name: str) -> bytes | None:
    path = Path.cwd().resolve() / name
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode):
        raise RuntimeError(f"{name} is not a regular file")
    return path.read_bytes()


def read_file(selected: str, name: str) -> bytes | None:
    """Return the bytes of a root file in the selected snapshot, or None when it is absent."""
    return read_head(name) if selected == "head" else read_worktree(name)


TARGET = "mise.toml"
TOOLS: tuple[str, ...] = ()
TASKS: tuple[str, ...] = ("release",)
# The shared release task group, pinned to a full commit SHA, defines the release task.
SHARED = {
    "release": re.compile(r"git::https://github\.com/christianpflugradt/repository-catalog\.git//mise-tasks/release\?ref=[0-9a-f]{40}"),
}


def filled(value: object) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    return isinstance(value, list) and bool(cast("list[object]", value))


def runnable(task: object) -> bool:
    """A task counts when it states a command or dependencies; an echo placeholder qualifies."""
    if isinstance(task, str):
        return bool(task.strip())
    return any(filled(mapping(task).get(key)) for key in ("run", "depends"))


def included(document: dict[str, object], name: str) -> bool:
    config = mapping(document.get("task_config"))
    entries = config.get("includes")
    entries = cast("list[object]", entries) if isinstance(entries, list) else []
    return any(isinstance(entry, str) and SHARED[name].fullmatch(entry) for entry in entries)


def violations(document: dict[str, object], tools: Sequence[str] = TOOLS, tasks: Sequence[str] = TASKS) -> list[str]:
    found: list[str] = []
    declared = mapping(document.get("tools"))
    found.extend(f"[tools] does not pin {name}" for name in tools if name not in declared)
    defined = mapping(document.get("tasks"))
    found.extend(
        f"task {name} is missing or has neither run nor depends"
        for name in tasks
        if not runnable(defined.get(name)) and not (name in SHARED and included(document, name))
    )
    return found


def main() -> int:
    if len(sys.argv) != EXPECTED_ARGUMENTS:
        raise ValueError("expected argument: context file")
    point = execution_point(sys.argv[1])
    content = read_file(select_snapshot(point), TARGET)
    if content is None:
        print(f"FAIL: {TARGET} is missing")
        return 1
    try:
        document: dict[str, object] = tomllib.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"{TARGET} is not valid UTF-8 TOML: {exc}") from None
    found = violations(document)
    for message in found:
        print(f"FAIL: {TARGET} {message}")
    if not found:
        print(f"PASS: {TARGET} defines the required tools and tasks ({point})")
    return 1 if found else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(2)
    except Exception as exc:
        print(f"ERROR: unexpected {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(2) from exc
