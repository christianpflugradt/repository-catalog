"""Reject sensitive filenames without reading their contents."""

import json
import os
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import cast

# Imported rule resources must remain immutable.
sys.dont_write_bytecode = True

SNAPSHOTS = {"pre-commit": "worktree", "check": "worktree", "pre-push": "head"}
ARGUMENT_COUNT = 2


def load_json(data: str) -> object:
    return cast("object", json.loads(data))


def execution_point(context_file: str) -> str:
    context = load_json(Path(context_file).read_text(encoding="utf-8"))
    point = cast("dict[str, object]", context).get("execution_point") if isinstance(context, dict) else None
    if not isinstance(point, str) or not point:
        raise ValueError("run context has no execution point")
    return point


def select_snapshot(point: str) -> str:
    if point not in SNAPSHOTS:
        raise ValueError(f"unsupported execution point: {point}")
    return SNAPSHOTS[point]


def prohibited(path: str) -> bool:
    name = PurePosixPath(path).name
    environment = (name == ".env" or name.startswith(".env.")) and name not in (".env.example", ".env.sample", ".env.template")
    return environment or name.endswith(".tfstate") or ".tfstate." in name


def command(*args: str) -> bytes:
    result = subprocess.run(args, capture_output=True, check=False)
    if result.returncode:
        raise RuntimeError(f"{args[0]} failed (exit {result.returncode})")
    return result.stdout


def main() -> int:
    if len(sys.argv) != ARGUMENT_COUNT:
        raise ValueError("expected one argument: context file")
    point = execution_point(sys.argv[1])
    selected = select_snapshot(point)
    if selected == "worktree":
        raw = command("git", "ls-files", "-z", "--cached", "--others", "--exclude-standard")
        paths = {os.fsdecode(path) for path in raw.split(b"\0") if path and os.path.lexists(os.fsdecode(path))}
    else:
        raw = command("git", "ls-tree", "-rz", "--name-only", "HEAD")
        paths = {os.fsdecode(path) for path in raw.split(b"\0") if path}
    blocked = sorted(path for path in paths if prohibited(path))
    for path in blocked:
        print(f"FAIL: prohibited sensitive file {path!a}")
    if not blocked:
        print(f"PASS: no prohibited sensitive filenames ({point})")
    return 1 if blocked else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(2)
    except Exception as error:
        print(f"ERROR: unexpected {type(error).__name__}", file=sys.stderr)
        raise SystemExit(2) from error
