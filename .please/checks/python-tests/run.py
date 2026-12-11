"""Run Rule, adapter, workflow-tooling and action tests, each in its own interpreter."""

import json
import os
import subprocess
import sys
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from operator import itemgetter
from pathlib import Path
from time import perf_counter
from typing import TypedDict, cast

RUNNER = Path(".please/checks/python-tests")
WORKFLOW_SCRIPTS = Path(".github/scripts")
COMPONENTS = (Path("rules/checks"), Path("adapters"), Path("actions"))
ALL_SCOPES = (Path("rules"), *COMPONENTS[1:], WORKFLOW_SCRIPTS, RUNNER)
TEST_CONFIG = {Path(name) for name in (".please/config.toml", "mise.toml", ".ruff.toml", "pyrightconfig.json")}


class Change(TypedDict, total=False):
    path: str
    status: str
    old_path: str | None


class PushUpdate(TypedDict, total=False):
    range_available: bool
    files_truncated: bool
    omitted_files: int
    changed_files: list[Change]


class Push(TypedDict, total=False):
    updates: list[PushUpdate]


class RunContext(TypedDict, total=False):
    execution_point: str
    push: Push


def changed_paths(changes: list[Change]) -> set[Path] | None:
    paths: set[Path] = set()
    for change in changes:
        path, old_path = change.get("path"), change.get("old_path")
        if not path or (change.get("status") in {"renamed", "copied"} and not old_path):
            return None
        paths.add(Path(path))
        if old_path:
            paths.add(Path(old_path))
    return paths


def test_scopes(path: Path) -> set[Path] | None:
    if path in TEST_CONFIG or path.is_relative_to(RUNNER) or path.full_match("rulesets/*/mise.toml"):
        return None
    if path.suffix.lower() == ".md" or any(path.is_relative_to(directory) for directory in ("docs", "rulesets", "why")):
        return set()
    if path.is_relative_to(WORKFLOW_SCRIPTS):
        return {WORKFLOW_SCRIPTS}
    # This workflow test reads action manifests across all action directories.
    scopes: set[Path] = set()
    if path.is_relative_to("actions") and path.name == "action.yml":
        scopes.add(WORKFLOW_SCRIPTS / "test_action_manifests.py")
    # This workflow test loads the shared mise release task.
    if path.is_relative_to("mise-tasks/release"):
        return {WORKFLOW_SCRIPTS / "test_mise_release_task.py"}
    for parent in COMPONENTS:
        if path.is_relative_to(parent) and len(path.parts) > len(parent.parts) + 1:
            scopes.add(Path(*path.parts[: len(parent.parts) + 1]))
            return scopes
    return scopes or None


def select_scopes(context: RunContext) -> tuple[Iterable[Path], str | None]:
    if (point := context.get("execution_point")) != "pre-push":
        return ALL_SCOPES, f"execution point is {point or 'unavailable'}"
    if not (updates := context.get("push", {}).get("updates")):
        return ALL_SCOPES, "push updates are unavailable"

    scopes: set[Path] = set()
    paths: set[Path] = set()
    for update in updates:
        if update.get("range_available") is not True:
            return ALL_SCOPES, "a push range is unavailable"
        files = update.get("changed_files")
        update_paths = changed_paths(files) if files is not None else None
        if update.get("files_truncated") is not False or update.get("omitted_files") != 0 or update_paths is None:
            return ALL_SCOPES, "a changed-file list is incomplete"
        paths.update(update_paths)

    for path in sorted(paths):
        selected = test_scopes(path)
        if selected is None:
            return ALL_SCOPES, f"no safe selective run for {path}"
        scopes.update(selected)
    return scopes, None


def select_tests(root: Path, context: RunContext) -> tuple[list[Path], str | None]:
    scopes, reason = select_scopes(context)
    tests: set[Path] = set()
    for scope in scopes:
        target = root / scope
        candidates = [target] if target.is_file() else target.rglob("test_*.py")
        for path in candidates:
            relative = path.relative_to(root)
            if "node_modules" not in relative.parts and path.is_file():
                tests.add(relative)
    return sorted(tests), reason


def run_test(test: Path) -> tuple[float, str | None]:
    start = perf_counter()
    result = subprocess.run(
        [sys.executable, "-B", str(test)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        check=False,
    )
    return perf_counter() - start, result.stdout if result.returncode else None


def main() -> int:
    context: RunContext = {}
    if len(sys.argv) > 1:
        context = cast("RunContext", json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))
    tests, reason = select_tests(Path.cwd(), context)
    if reason is not None:
        print(f"Running the full Python test suite because {reason}.", flush=True)
    if not tests:
        print("No Python test files selected.")
        return 0
    print("Selected Python test files:", *(f"  {test}" for test in tests), sep="\n", flush=True)
    failed = False
    timings: list[tuple[Path, float]] = []
    with ThreadPoolExecutor(max_workers=os.cpu_count() or 1) as executor:
        for test, (duration, failure_output) in zip(tests, executor.map(run_test, tests), strict=True):
            timings.append((test, duration))
            if failure_output is not None:
                failed = True
                print(f"FAIL: {test}", file=sys.stderr)
                if failure_output:
                    print(failure_output, end="" if failure_output.endswith("\n") else "\n", file=sys.stderr)

    if timings:
        print("Slowest Python test files:")
        for test, duration in sorted(timings, key=itemgetter(1), reverse=True)[:5]:
            print(f"  {duration:.2f} s  {test}")
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:  # A crash is a technical failure, never a FAIL verdict.
        print(f"ERROR: {type(error).__name__}: {error}", file=sys.stderr)
        raise SystemExit(2) from error
