"""Require every remote action and reusable workflow in the repository's workflows to be pinned to a full commit SHA."""

import json
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import cast

# Imported rule resources must remain immutable.
sys.dont_write_bytecode = True

SNAPSHOTS = {"pre-commit": "worktree", "check": "worktree", "pre-push": "head"}
WORKFLOWS = ".github/workflows/"
PINNED = re.compile(r"^[^@\s]+@[0-9a-f]{40}$")


ARGUMENT_COUNT = 2


def mapping(value: object) -> dict[str, object] | None:
    return cast("dict[str, object]", value) if isinstance(value, dict) else None


def sequence(value: object) -> list[object]:
    return cast("list[object]", value) if isinstance(value, list) else []


def execution_point(context_file: str) -> str:
    context = mapping(cast("object", json.loads(Path(context_file).read_text(encoding="utf-8"))))
    point = context.get("execution_point") if context else None
    if not isinstance(point, str) or not point:
        raise ValueError("run context has no execution point")
    return point


def select_snapshot(point: str) -> str:
    if point not in SNAPSHOTS:
        raise ValueError(f"unsupported execution point: {point}")
    return SNAPSHOTS[point]


def command(*args: str, data: bytes | None = None) -> bytes:
    result = subprocess.run(args, input=data, capture_output=True, check=False)
    if result.returncode:
        raise RuntimeError(f"{args[0]} failed (exit {result.returncode}): {result.stderr.decode(errors='replace').strip()}")
    return result.stdout


def workflow_paths(selected: str) -> list[str]:
    """Workflow files directly below .github/workflows in the selected snapshot, the only ones GitHub runs."""
    if selected == "worktree":
        raw = command("git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", WORKFLOWS)
    else:
        raw = command("git", "ls-tree", "-rz", "--name-only", "HEAD", "--", WORKFLOWS)
    paths = {os.fsdecode(path) for path in raw.split(b"\0") if path}
    if selected == "worktree":
        paths = {path for path in paths if Path(path).exists() or Path(path).is_symlink()}
    return sorted(p for p in paths if p.endswith((".yml", ".yaml")) and "/" not in p[len(WORKFLOWS) :])


def read(selected: str, path: str) -> bytes:
    if selected == "head":
        return command("git", "show", f"HEAD:{path}")
    file = Path(path)
    if file.is_symlink() or not file.is_file():
        raise RuntimeError(f"{path} is not a regular file")
    return file.read_bytes()


def parse(content: bytes) -> dict[str, object]:
    document = cast("object", json.loads(command("yq", "--output-format=json", ".", data=content) or b"null"))
    fields = mapping(document)
    if document is not None and fields is None:
        raise ValueError("a workflow must be a mapping")
    return fields or {}


def references(document: dict[str, object]) -> Iterator[tuple[str, str]]:
    """Yield (job id, reference) for every reusable workflow and every step action."""
    for job_id, job in (mapping(document.get("jobs")) or {}).items():
        job_fields = mapping(job)
        if job_fields is None:
            continue
        if "uses" in job_fields:
            yield job_id, str(job_fields["uses"])
        for step in sequence(job_fields.get("steps")):
            step_fields = mapping(step)
            if step_fields and "uses" in step_fields:
                yield job_id, str(step_fields["uses"])


def violations(path: str, document: dict[str, object]) -> list[str]:
    return [
        f"{path} job {job_id} uses {reference}, which is not pinned to a full commit SHA"
        for job_id, reference in references(document)
        if not reference.startswith("./") and not PINNED.match(reference)
    ]


def main() -> int:
    if len(sys.argv) != ARGUMENT_COUNT:
        raise ValueError("expected one argument: context file")
    point = execution_point(sys.argv[1])
    selected = select_snapshot(point)
    paths = workflow_paths(selected)
    found = [message for path in paths for message in violations(path, parse(read(selected, path)))]
    for message in found:
        print(f"FAIL: {message}")
    if not found:
        print(f"PASS: all remote actions are pinned to a full commit SHA in {len(paths)} workflows ({point})")
    return 1 if found else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(2)
    except Exception as exc:  # A crash is a technical failure, never a FAIL verdict.
        print(f"ERROR: unexpected {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(2) from exc
