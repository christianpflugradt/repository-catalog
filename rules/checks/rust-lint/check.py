"""Enforce the Cargo lint baseline and run Clippy for every Rust crate root."""

import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import cast

STRICT = {"deny", "forbid"}
GROUPS = ("all", "pedantic")
SINGLE_LINTS = (
    "unwrap_used",
    "expect_used",
    "panic",
    "todo",
    "unimplemented",
    "dbg_macro",
    "allow_attributes",
    "undocumented_unsafe_blocks",
)
CLIPPY_CONFIGS = {"clippy.toml", ".clippy.toml"}
CLIPPY_TEST_ALLOWANCES = {"allow-unwrap-in-tests", "allow-expect-in-tests", "allow-panic-in-tests"}
CLIPPY_EXIT_WITH_FINDINGS = 101

type Table = dict[str, object]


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


def level(entry: object) -> object:
    return cast("Table", entry).get("level") if isinstance(entry, dict) else entry


def priority(entry: object) -> int:
    return cast("int", cast("Table", entry).get("priority", 0)) if isinstance(entry, dict) else 0


def declaring_manifest(path: Path, manifests: dict[Path, Table]) -> Path:
    """Return the manifest that holds the lint tables a package uses."""
    if cast("Table", manifests[path].get("lints", {})).get("workspace") is not True:
        return path
    for directory in (path.parent, *path.parent.parents):
        if "workspace" in manifests.get(directory / "Cargo.toml", {}):
            return directory / "Cargo.toml"
    raise RuntimeError(f"{path}: lints.workspace = true without a tracked workspace")


def lint_tables(manifest: Table, *, in_workspace: bool) -> dict[str, Table]:
    holder = cast("Table", manifest["workspace"]) if in_workspace else manifest
    return cast("dict[str, Table]", holder.get("lints", {}))


def baseline_violations(lints: dict[str, Table]) -> list[str]:
    clippy = lints.get("clippy", {})
    failures = [f"clippy::{name} must be deny or forbid" for name in SINGLE_LINTS if level(clippy.get(name)) not in STRICT]
    failures.extend(f"clippy::{name} must be deny or forbid" for name in GROUPS if level(clippy.get(name)) not in STRICT)
    singles = [priority(entry) for name, entry in clippy.items() if name not in GROUPS]
    failures.extend(
        f"clippy::{name} needs a lower priority than the single lints"
        for name in GROUPS
        if singles and priority(clippy.get(name)) >= min(singles)
    )
    if level(lints.get("rust", {}).get("unsafe_code")) != "forbid":
        failures.append("unsafe_code must be forbid")
    return failures


def undocumented_allows(source: str, lints: dict[str, Table]) -> list[str]:
    lines = source.splitlines()
    undocumented: list[str] = []
    for table in lints.values():
        for name in (name for name, entry in table.items() if level(entry) == "allow"):
            index = next(i for i, line in enumerate(lines) if re.match(rf'\s*"?{re.escape(name)}"?\s*=', line))
            if not re.search(r"=.*#\s*\S", lines[index]) and not (index and lines[index - 1].lstrip().startswith("#")):
                undocumented.append(f"{name} is allowed without a reason")
    return undocumented


def clippy_config_violations(path: Path) -> list[str]:
    return [
        f"{path}: {key} is not a threshold or test allowance"
        for key in load(path)
        if key not in CLIPPY_TEST_ALLOWANCES and not key.endswith("-threshold")
    ]


def configuration_failures(tracked: list[Path]) -> list[str]:
    manifests = {path: load(path) for path in tracked if path.name == "Cargo.toml"}
    failures: list[str] = []
    for path, manifest in manifests.items():
        if "package" not in manifest:
            continue
        holder = declaring_manifest(path, manifests)
        lints = lint_tables(manifests[holder], in_workspace=holder != path)
        failures.extend(f"{holder}: {failure}" for failure in baseline_violations(lints))
        failures.extend(f"{holder}: {failure}" for failure in undocumented_allows(holder.read_text(encoding="utf-8"), lints))
    for path in tracked:
        if path.name in CLIPPY_CONFIGS:
            failures.extend(clippy_config_violations(path))
    return sorted(set(failures))


def clippy_command(manifest: str) -> list[str]:
    return ["cargo", "clippy", "--manifest-path", manifest, "--workspace", "--all-targets", "--locked", "--", "-D", "warnings"]


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z"], check=True, capture_output=True)
    tracked = sorted({Path(os.fsdecode(path)) for path in result.stdout.split(b"\0") if path})
    failures = configuration_failures(tracked)
    if not any(path.suffix == ".rs" for path in tracked):
        failures.append("No tracked Rust sources")
    for failure in failures:
        print(f"FAIL: {failure}")
    if failures:
        return 1
    _ = subprocess.run(["cargo", "clippy", "--version"], check=True, capture_output=True)
    failed = False
    for root in crate_roots(tracked):
        result = subprocess.run(clippy_command(str(root)), capture_output=True, text=True, check=False)
        if result.returncode not in {0, CLIPPY_EXIT_WITH_FINDINGS}:
            raise RuntimeError(f"cargo clippy exited {result.returncode} for {root}")
        if result.returncode:
            print(f"FAIL: {root}: Clippy findings\n{result.stderr}", end="")
            failed = True
    return int(failed)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(2) from error
    except Exception as error:
        print(f"ERROR: could not lint Rust ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
