"""Verify the Cargo stack of a Rust repository."""

import os
import re
import subprocess
import sys
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import cast

TOOLCHAIN_FILES = {"rust-toolchain", "rust-toolchain.toml"}
FLAG_KEYS = ("RUSTFLAGS", "RUSTDOCFLAGS")
WEAKENING = re.compile(r"(?:^|\s)(?:-[AW]|--allow|--warn|--cap-lints)")
EDITION = "2024"


def is_flag_config(path: Path) -> bool:
    return (path.parent.name == ".cargo" and path.name in {"config", "config.toml"}) or (
        path.parent == Path() and path.name in {"mise.toml", ".mise.toml"}
    )


def load(path: Path) -> dict[str, object]:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def member_of(directory: Path, root: Path, workspace: dict[str, object]) -> bool:
    relative = directory.relative_to(root)
    members = cast("list[str]", workspace.get("members", []))
    excluded = cast("list[str]", workspace.get("exclude", []))
    return any(relative.full_match(pattern) for pattern in members) and not any(relative.full_match(pattern) for pattern in excluded)


def crate_roots(manifests: dict[Path, dict[str, object]]) -> list[Path]:
    workspaces = {
        path.parent: cast("dict[str, object]", manifest["workspace"]) for path, manifest in manifests.items() if "workspace" in manifest
    }
    return [
        path
        for path in manifests
        if not any(
            root != path.parent and path.parent.is_relative_to(root) and member_of(path.parent, root, workspace)
            for root, workspace in workspaces.items()
        )
    ]


def edition(path: Path, manifests: dict[Path, dict[str, object]]) -> object:
    value = cast("dict[str, object]", manifests[path]["package"]).get("edition")
    if not isinstance(value, dict):
        return value
    for directory in (path.parent, *path.parent.parents):
        workspace = manifests.get(directory / "Cargo.toml", {}).get("workspace")
        if isinstance(workspace, dict):
            return cast("dict[str, dict[str, object]]", workspace).get("package", {}).get("edition")
    return None


def flag_values(node: object, *, flagged: bool = False) -> Iterator[str]:
    if isinstance(node, dict):
        for key, value in cast("dict[str, object]", node).items():
            yield from flag_values(value, flagged=flagged or key.upper().endswith(FLAG_KEYS))
    elif isinstance(node, list):
        for item in cast("list[object]", node):
            yield from flag_values(item, flagged=flagged)
    elif flagged and isinstance(node, str):
        yield node


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z"], check=True, capture_output=True)
    tracked = sorted({Path(os.fsdecode(path)) for path in result.stdout.split(b"\0") if path})
    manifests = {path: load(path) for path in tracked if path.name == "Cargo.toml"}
    sources = [path for path in tracked if path.suffix == ".rs"]
    failures = [] if sources else ["No tracked Rust sources"]
    roots = crate_roots(manifests)
    failures.extend(f"{path}: track a Cargo.lock alongside this manifest" for path in roots if path.with_name("Cargo.lock") not in tracked)
    failures.extend(
        f"{path}: use edition {EDITION}" for path in manifests if "package" in manifests[path] and edition(path, manifests) != EDITION
    )
    failures.extend(
        f"{source}: belongs to no tracked Cargo manifest"
        for source in sources
        if not any(source.is_relative_to(root.parent) for root in roots)
    )
    for path in tracked:
        if path.name in TOOLCHAIN_FILES:
            failures.append(f"{path}: declare the toolchain only in mise.toml")
        if is_flag_config(path):
            failures.extend(f"{path}: lint-weakening flag in {flags!r}" for flags in flag_values(load(path)) if WEAKENING.search(flags))
    for failure in failures:
        print(f"FAIL: {failure}")
    return int(bool(failures))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: could not verify the Rust stack ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
