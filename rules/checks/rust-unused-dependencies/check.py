"""Fail on dependencies that no Rust crate root uses, checked with cargo-machete."""

import os
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import cast


def load(path: Path) -> dict[str, object]:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def member_of(directory: Path, root: Path, workspace: dict[str, object]) -> bool:
    relative = directory.relative_to(root)
    members = cast("list[str]", workspace.get("members", []))
    excluded = cast("list[str]", workspace.get("exclude", []))
    return any(relative.full_match(pattern) for pattern in members) and not any(relative.full_match(pattern) for pattern in excluded)


def crate_roots(tracked: list[Path]) -> list[Path]:
    """Return the manifests that are not members of another tracked workspace."""
    manifests = {path: load(path) for path in tracked if path.name == "Cargo.toml"}
    workspaces = {
        path.parent: cast("dict[str, object]", manifest["workspace"]) for path, manifest in manifests.items() if "workspace" in manifest
    }
    roots = [
        path
        for path in manifests
        if not any(
            root != path.parent and path.parent.is_relative_to(root) and member_of(path.parent, root, workspace)
            for root, workspace in workspaces.items()
        )
    ]
    for source in (path for path in tracked if path.suffix == ".rs"):
        if not any(source.is_relative_to(root.parent) for root in roots):
            raise RuntimeError(f"{source} belongs to no tracked Cargo manifest")
    return roots


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z"], check=True, capture_output=True)
    tracked = sorted({Path(os.fsdecode(path)) for path in result.stdout.split(b"\0") if path})
    if not any(path.suffix == ".rs" for path in tracked):
        print("FAIL: No tracked Rust sources")
        return 1
    failed = False
    for root in crate_roots(tracked):
        result = subprocess.run(["cargo-machete", str(root.parent)], capture_output=True, text=True, check=False)
        if result.returncode not in {0, 1}:
            raise RuntimeError(f"cargo-machete exited {result.returncode} for {root}")
        if result.returncode:
            print(f"FAIL: {root}: unused dependencies\n{result.stdout}", end="")
            failed = True
    return int(failed)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(2) from error
    except Exception as error:
        print(f"ERROR: could not check Rust dependencies ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
