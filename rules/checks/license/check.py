"""Require the license file to match one of the approved reference licenses in the rule's licenses directory."""

import json
import stat
import subprocess
import sys
from pathlib import Path
from typing import cast

# Imported rule resources must remain immutable.
sys.dont_write_bytecode = True

SNAPSHOTS = {"pre-commit": "worktree", "check": "worktree", "pre-push": "head"}
REGULAR_MODES = (b"100644", b"100755")
EXPECTED_ARGUMENTS = 4


class MissingLicenseError(Exception):
    """The license is absent or not a regular file; a verdict, not a technical failure."""


def execution_point(context_file: str) -> str:
    with Path(context_file).open(encoding="utf-8") as handle:
        document = cast("object", json.load(handle))
    point = cast("dict[str, object]", document).get("execution_point") if isinstance(document, dict) else None
    if not isinstance(point, str) or not point:
        raise ValueError("run context has no execution point")
    return point


def select_snapshot(point: str) -> str:
    if point not in SNAPSHOTS:
        raise ValueError(f"unsupported execution point: {point}")
    return SNAPSHOTS[point]


def error(message: str) -> int:
    print(f"ERROR: {message}", file=sys.stderr)
    return 2


def read_head(root: Path, relative: Path, target: str) -> bytes:
    result = subprocess.run(
        ["git", "ls-tree", "-z", "HEAD", "--", f":(literal){relative.as_posix()}"], cwd=root, capture_output=True, check=False
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode(errors="replace").strip())
    if not result.stdout or result.stdout.split(b" ", 1)[0] not in REGULAR_MODES:
        raise MissingLicenseError(f"{target} is missing from HEAD or not a regular file")
    result = subprocess.run(["git", "show", f"HEAD:{relative.as_posix()}"], cwd=root, capture_output=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode(errors="replace").strip())
    return result.stdout


def read_worktree(root: Path, relative: Path, target: str) -> bytes:
    path = root / relative
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        raise MissingLicenseError(f"{target} is missing") from None
    if not stat.S_ISREG(mode) or not path.resolve().is_relative_to(root):
        raise MissingLicenseError(f"{target} is missing or not a regular repository file")
    return path.read_bytes()


def reference_licenses(licenses: str) -> list[Path]:
    refs = Path(licenses).resolve()
    if not refs.is_dir():
        raise RuntimeError("rule-local licenses directory is missing")
    candidates = sorted(p for p in refs.iterdir() if not p.name.startswith(".") and stat.S_ISREG(p.lstat().st_mode))
    if not candidates:
        raise RuntimeError("no reference licenses found")
    return candidates


def verdict(context_file: str, target: str, licenses: str, relative: Path) -> int:
    selected = select_snapshot(execution_point(context_file))
    root = Path.cwd().resolve()
    candidates = reference_licenses(licenses)
    try:
        content = read_head(root, relative, target) if selected == "head" else read_worktree(root, relative, target)
    except MissingLicenseError as exc:
        print(f"FAIL: {exc}")
        return 1
    for reference in candidates:
        if content == reference.read_bytes():
            print(f"PASS: {target} matches {reference.name}")
            return 0
    print(f"FAIL: {target} does not exactly match any of {len(candidates)} allowed licenses")
    return 1


def main() -> int:
    if len(sys.argv) != EXPECTED_ARGUMENTS:
        return error("expected arguments: context file, target and licenses directory")
    context_file, target, licenses = sys.argv[1:]
    relative = Path(target)
    if relative.is_absolute() or not relative.parts or ".." in relative.parts:
        return error("target must be a repository-relative path without traversal")
    try:
        return verdict(context_file, target, licenses, relative)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        return error(str(exc))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"ERROR: unexpected {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(2) from exc
