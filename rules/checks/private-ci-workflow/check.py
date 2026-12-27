"""Require the shared CI workflow for private repositories, and a lean one where it uses minutes of the allowance."""

import json
import re
import stat
import subprocess
import sys
from collections.abc import Callable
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


def parse(content: bytes) -> dict[str, object]:
    """Return the workflow as a dict; invalid YAML or a non-mapping document is a technical failure."""
    result = subprocess.run(["yq", "--output-format=json", "."], input=content, capture_output=True, check=False)
    if result.returncode:
        raise ValueError(f"yq cannot parse the workflow: {result.stderr.decode(errors='replace').strip()}")
    document = cast("object", json.loads(result.stdout))
    if isinstance(document, dict):
        return cast("dict[str, object]", document)
    raise ValueError("the workflow is not a YAML mapping")


def flag(value: object) -> str:
    """Compare booleans and their quoted spellings alike."""
    return str(value).lower()


def as_list(value: object) -> list[object]:
    if value is None:
        return []
    return cast("list[object]", value) if isinstance(value, list) else [value]


def as_dict(value: object) -> dict[str, object]:
    return mapping(value)


def triggers(document: dict[str, object]) -> dict[str, object]:
    """Map each trigger event to its configuration, whichever form `on` is written in."""
    declared = document.get("on")
    if isinstance(declared, dict):
        return cast("dict[str, object]", declared)
    return {event: None for event in as_list(declared) if isinstance(event, str)}


def jobs(document: dict[str, object]) -> dict[str, dict[str, object]]:
    return {name: as_dict(job) for name, job in as_dict(document.get("jobs")).items()}


def common(document: dict[str, object]) -> list[str]:
    """Rules every shared workflow follows: read-only default permissions and timeouts."""
    found: list[str] = []
    if document.get("permissions") != {"contents": "read"}:
        found.append("top-level permissions must be exactly contents: read")
    for job_id, job in jobs(document).items():
        reusable = "uses" in job
        if "timeout-minutes" not in job and not reusable:
            found.append(f"job {job_id} sets no timeout-minutes")
    return found


def run(argv: list[str], name: str, violations: Callable[[dict[str, object]], list[str]]) -> int:
    """Evaluate one workflow file of the snapshot selected by the execution point; return the exit status."""
    if len(argv) != EXPECTED_ARGUMENTS:
        raise ValueError("expected argument: context file")
    point = execution_point(argv[1])
    target = f".github/workflows/{name}"
    content = read_file(select_snapshot(point), target)
    if content is None:
        print(f"FAIL: {target} is missing")
        return 1
    found = violations(parse(content))
    for message in found:
        print(f"FAIL: {target} {message}")
    if not found:
        print(f"PASS: {target} follows the shared structure ({point})")
    return 1 if found else 0


OWN_RUNNER = "self-hosted"
RUNNER = re.compile(rf"(?:ubuntu|macos|windows)-\d+(?:\.\d+)*|{OWN_RUNNER}")
EVENTS = {"pull_request", "push", "workflow_dispatch"}
GOVERNANCE = "christianpflugradt/repository-catalog"
CHECK = ".github/workflows/ci-check-private.yml"
GATEWAY_URL = {"GATEWAY_URL": "${{ secrets.GATEWAY_URL }}"}
GATEWAY_KEY = {"GATEWAY_KEY": "${{ secrets.GATEWAY_KEY }}"}
SECRETS_SCOPE = "job check may pass only GATEWAY_URL and, with the URL, GATEWAY_KEY as the secrets of the same name,"
SECRETS_REASON = "because no review runs in CI"


def governed(job: dict[str, object], path: str) -> bool:
    """True when the job calls the shared workflow of the governance repository, pinned to a full commit SHA."""
    return re.fullmatch(rf"{re.escape(GOVERNANCE)}/{re.escape(path)}@[0-9a-f]{{40}}( #.*)?", str(job.get("uses", ""))) is not None


def check_violations(job: dict[str, object]) -> list[str]:
    """The caller job only calls the shared workflow and hands over at most the gateway secrets."""
    found: list[str] = []
    if not governed(job, CHECK):
        found.append(f"job check must use the shared workflow {CHECK} pinned to a full commit SHA")
    if "steps" in job:
        found.append("job check must not define its own steps; the shared workflow runs the checks")
    inputs = as_dict(job.get("with"))
    if inputs.get("runner") is not None and not RUNNER.fullmatch(str(inputs["runner"])):
        found.append(f"input runner must name a versioned runner such as ubuntu-26.04 or self-hosted, not {inputs['runner']!r}")
    if as_dict(job.get("secrets")) not in ({}, GATEWAY_URL, GATEWAY_URL | GATEWAY_KEY):
        found.append(f"{SECRETS_SCOPE} {SECRETS_REASON}")
    return found


def uses_minutes(job: dict[str, object]) -> bool:
    """False on the owner's own runner, which uses nothing of the monthly allowance."""
    return as_dict(job.get("with")).get("runner") != OWN_RUNNER


def usage_violations(document: dict[str, object], job: dict[str, object]) -> list[str]:
    """What keeps the usage low: few triggers, no superseded runs and no matrix."""
    found: list[str] = []
    events = triggers(document)
    extra = sorted(set(events) - EVENTS)
    if extra:
        found.append(f"may only run on pull_request, push to main and workflow_dispatch, not on {', '.join(extra)}")
    if "push" in events and as_list(as_dict(events["push"]).get("branches")) != ["main"]:
        found.append("push must be limited to branches: [main]")
    if flag(as_dict(document.get("concurrency")).get("cancel-in-progress")) != "true":
        found.append("requires concurrency with cancel-in-progress: true")
    if "matrix" in as_dict(job.get("strategy")):
        found.append("job check must not use a matrix")
    return found


def violations(document: dict[str, object]) -> list[str]:
    found: list[str] = []
    if document.get("name") != "CI":
        found.append('name must be "CI"')
    if "pull_request" not in triggers(document):
        found.append("must run on pull_request")
    job = jobs(document).get("check")
    if job is None:
        found.append("job check is missing")
    else:
        found += check_violations(job)
    if job is None or uses_minutes(job):
        found += usage_violations(document, job or {})
    return found + common(document)


def main() -> int:
    return run(sys.argv, "ci.yml", violations)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(2)
    except Exception as exc:
        print(f"ERROR: unexpected {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(2) from exc
