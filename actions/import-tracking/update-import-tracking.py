"""Publish content-aware import branches for rulesets, adapter profiles, mise task groups and actions
pointing to commits already tested by CI."""

import argparse
import json
import os
import re
import subprocess
import sys
import time
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import NotRequired, TypedDict, cast

GROUP_DEPTH = 2
POLL_SECONDS = 15
PREFIX = "refs/remotes/origin/updates/"
PACKAGE = re.compile(r"(?:(?:rulesets|adapters|mise-tasks|actions)/[a-z0-9][a-z0-9-]*|workflows/(?:ci|release|rule|statistics))")
WORKFLOW = re.compile(r"\.github/workflows/(ci|release|rule|statistics)-[a-z-]+\.yml")
RULE = re.compile(r"rules/(?:checks|reviews)/[a-z0-9][a-z0-9-]*")


def git(root: Path, *args: str) -> bytes:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, check=True, timeout=120).stdout


def ancestor(root: Path, older: str, newer: str) -> bool:
    result = subprocess.run(["git", "merge-base", "--is-ancestor", older, newer], cwd=root, capture_output=True, check=False, timeout=120)
    if result.returncode not in (0, 1):
        raise RuntimeError(result.stderr.decode(errors="replace"))
    return result.returncode == 0


def packages(root: Path, revision: str) -> list[str]:
    names = (
        git(root, "ls-tree", "-r", "--name-only", revision, "--", "rulesets", "adapters", "mise-tasks", "actions", ".github/workflows")
        .decode()
        .splitlines()
    )
    found: set[str] = set()
    for name in names:
        if (name.startswith("rulesets/") and name.endswith("/ruleset.toml")) or (
            name.startswith("adapters/") and name.endswith("/adapter.toml")
        ):
            found.add(str(Path(name).parent))
        elif match := WORKFLOW.fullmatch(name):
            # The reusable workflows of one family form one package, because GitHub allows no subdirectories for them.
            found.add(f"workflows/{match.group(1)}")
        elif name.startswith(("mise-tasks/", "actions/")) and name.count("/") >= GROUP_DEPTH:
            # A task group or action group is every file below its directory, such as mise-tasks/release or actions/release.
            found.add("/".join(name.split("/")[:GROUP_DEPTH]))
    return sorted(found)


def definition(root: Path, revision: str, package: str) -> bytes:
    try:
        return git(root, "show", f"{revision}:{package}/ruleset.toml")
    except subprocess.CalledProcessError:
        # Tracking branches published before the rename still point at config.toml.
        return git(root, "show", f"{revision}:{package}/config.toml")


def rule_id(entry: object) -> str:
    if isinstance(entry, str):
        return entry
    identifier = cast("dict[str, object]", entry)["id"]
    if not isinstance(identifier, str):
        raise TypeError
    return identifier


def workflow_paths(root: Path, revision: str, package: str) -> set[str]:
    listing = git(root, "ls-tree", "--name-only", "-z", revision, ".github/workflows/").decode().split("\0")
    family = package.removeprefix("workflows/")
    return {name for name in listing if (match := WORKFLOW.fullmatch(name)) and match.group(1) == family}


def rule_paths(root: Path, revision: str, package: str) -> set[str]:
    config = cast("dict[str, object]", tomllib.loads(definition(root, revision, package).decode()))
    # This catalog uses direct Rule references, without nested imports.
    if "imports" in config or "rule_sets" in config:
        raise ValueError(f"nested imports are unsupported: {package}")
    paths: set[str] = set()
    for entry in cast("list[object]", config["rules"]):
        rule = rule_id(entry)
        if not RULE.fullmatch(rule):
            raise ValueError(f"unsupported Rule path: {rule}")
        _ = git(root, "cat-file", "-e", f"{revision}:{rule}/rule.toml")
        paths.add(rule)
    return paths


def snapshot(root: Path, revision: str, package: str) -> bytes:
    if not PACKAGE.fullmatch(package):
        raise ValueError(f"unsupported package path: {package}")
    paths = {package}
    if package.startswith("workflows/"):
        paths = workflow_paths(root, revision, package)
    elif package.startswith("rulesets/"):
        paths |= rule_paths(root, revision, package)
    elif package.startswith("adapters/"):
        _ = git(root, "cat-file", "-e", f"{revision}:{package}/adapter.toml")
    # Tree entries cover bytes, filenames and modes; commit metadata is excluded.
    return git(root, "ls-tree", "-r", "-z", revision, "--", *sorted(paths))


def plan(root: Path, revision: str) -> list[str]:
    available = set(packages(root, revision))
    existing: dict[str, str] = {}
    for line in git(root, "for-each-ref", "--format=%(refname) %(objectname)", PREFIX).decode().splitlines():
        reference, commit = line.split()
        existing[reference.removeprefix(PREFIX)] = commit
    removed = existing.keys() - available
    if removed:
        raise ValueError(f"migrate consumers before retiring packages: {', '.join(sorted(removed))}")
    updates: list[str] = []
    for package in sorted(available):
        current = existing.get(package)
        content = snapshot(root, revision, package)
        if current:
            if ancestor(root, revision, current):
                continue  # An equal or newer CI completion has already published.
            if not ancestor(root, current, revision):
                raise ValueError(f"tracking branch diverges from source history: {package}")
            if snapshot(root, current, package) == content:
                continue
        updates.append(f"{revision}:refs/heads/updates/{package}")
    return updates


class Run(TypedDict):
    id: int
    status: str
    conclusion: str | None
    html_url: NotRequired[str]


class GateError(Exception):
    pass


def latest_run(runs: list[Run]) -> Run | None:
    # A re-run keeps its id and a manual run of the same commit gets a newer one, so the highest id is the current verdict.
    return max(runs, key=lambda run: run["id"], default=None)


def verdict(required: list[str], if_run: list[str], fetch: Callable[[str], Run | None]) -> tuple[list[str], list[str]]:
    failed: list[str] = []
    pending: list[str] = []
    for workflow in (*required, *if_run):
        run = fetch(workflow)
        if run is None:
            if workflow in required:
                failed.append(f"{workflow} has no run for this commit")
        elif run["status"] != "completed":
            pending.append(workflow)
        elif run["conclusion"] != "success":
            failed.append(f"{workflow} concluded {run['conclusion']}: {run.get('html_url', 'no link')}")
    return failed, pending


def wait_for_gate(
    required: list[str],
    if_run: list[str],
    fetch: Callable[[str], Run | None],
    timeout_seconds: float,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Return when every required workflow and every workflow that ran succeeded for the commit; raise otherwise."""
    for remaining in range(int(timeout_seconds // POLL_SECONDS), -1, -1):
        failed, pending = verdict(required, if_run, fetch)
        if failed:
            raise GateError("; ".join(failed))
        if not pending:
            return
        if remaining == 0:
            raise GateError(f"still running after the wait limit: {', '.join(pending)}")
        sleep(POLL_SECONDS)


def fetch_run(repository: str, revision: str, workflow: str) -> Run | None:
    result = subprocess.run(
        [
            "gh",
            "api",
            "--method",
            "GET",
            f"repos/{repository}/actions/workflows/{workflow}/runs",
            "-f",
            f"head_sha={revision}",
            "-f",
            "per_page=100",
            "--jq",
            ".workflow_runs",
        ],
        capture_output=True,
        check=False,
        timeout=120,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode(errors="replace").strip() or "gh api failed")
    return latest_run(cast("list[Run]", json.loads(result.stdout)))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument(
        "--publish", action="store_true", help="fetch tracking refs and atomically push changed branches; otherwise preview"
    )
    _ = parser.add_argument("--require", action="append", default=[], help="workflow file that must have succeeded for the commit")
    _ = parser.add_argument(
        "--require-if-run", action="append", default=[], help="workflow file that must have succeeded when it ran for the commit"
    )
    _ = parser.add_argument("--timeout-minutes", type=float, default=20, help="how long to wait for running workflows")
    arguments = parser.parse_args()
    publish = cast("bool", arguments.publish)
    required = cast("list[str]", arguments.require)
    if_run = cast("list[str]", arguments.require_if_run)
    root = Path.cwd()
    revision = git(root, "rev-parse", "HEAD^{commit}").decode().strip()
    if publish:
        if required or if_run:
            repository = os.environ["GITHUB_REPOSITORY"]
            wait_for_gate(
                required,
                if_run,
                lambda workflow: fetch_run(repository, revision, workflow),
                cast("float", arguments.timeout_minutes) * 60,
            )
            print(f"Gate passed for {revision}")
        _ = git(root, "fetch", "--prune", "--no-tags", "origin", f"refs/heads/updates/*:{PREFIX}*")
    updates = plan(root, revision)
    for update in updates:
        print(f"Update {update}")
    if publish and updates:
        _ = git(root, "push", "--atomic", "origin", *updates)
    print(f"{'Published' if publish else 'Planned'} {len(updates)} tracking branch updates")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(2) from error
