"""Require the shared structure of statistics.yml when it exists; scripts, runners and metrics stay with consumers."""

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

type Json = dict[str, object]
type Test = Callable[[Json], bool]

SNAPSHOTS = {"pre-commit": "worktree", "check": "worktree", "pre-push": "head"}
ARGUMENT_COUNT = 2


def load_json(data: str | bytes) -> object:
    return cast("object", json.loads(data))


def execution_point(context_file: str) -> str:
    context = as_dict(load_json(Path(context_file).read_text(encoding="utf-8")))
    point = context.get("execution_point")
    if not isinstance(point, str) or not point:
        raise ValueError("run context has no execution point")
    return point


def select_snapshot(point: str) -> str:
    if point not in SNAPSHOTS:
        raise ValueError(f"unsupported execution point: {point}")
    return SNAPSHOTS[point]


def read_file(selected: str, name: str) -> bytes | None:
    """Return the bytes of a root file in the selected snapshot, or None when it is absent."""
    if selected == "head":
        listed = subprocess.run(["git", "ls-tree", "-z", "HEAD", "--", f":(literal){name}"], capture_output=True, check=False)
        if listed.returncode != 0:
            raise RuntimeError(listed.stderr.decode(errors="replace").strip())
        if not listed.stdout:
            return None
        if listed.stdout.split(b" ", 1)[0] not in (b"100644", b"100755"):
            raise RuntimeError(f"{name} is not a regular file in HEAD")
        shown = subprocess.run(["git", "show", f"HEAD:{name}"], capture_output=True, check=False)
        if shown.returncode != 0:
            raise RuntimeError(shown.stderr.decode(errors="replace").strip())
        return shown.stdout
    path = Path.cwd().resolve() / name
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode):
        raise RuntimeError(f"{name} is not a regular file")
    return path.read_bytes()


def parse(content: bytes) -> Json:
    """Return the workflow as a dict; invalid YAML or a non-mapping document is a technical failure."""
    result = subprocess.run(["yq", "--output-format=json", "."], input=content, capture_output=True, check=False)
    if result.returncode:
        raise ValueError(f"yq cannot parse the workflow: {result.stderr.decode(errors='replace').strip()}")
    document = load_json(result.stdout)
    if type(document) is not dict:
        raise ValueError("the workflow is not a YAML mapping")
    return cast("Json", document)


def flag(value: object) -> str:
    """Compare booleans and their quoted spellings alike."""
    return str(value).lower()


def as_list(value: object) -> list[object]:
    if value is None:
        return []
    return cast("list[object]", value) if isinstance(value, list) else [value]


def as_dict(value: object) -> Json:
    return cast("Json", value) if isinstance(value, dict) else {}


def triggers(document: Json) -> Json:
    """Map each trigger event to its configuration, whichever form `on` is written in."""
    declared = document.get("on")
    if isinstance(declared, dict):
        return cast("Json", declared)
    return {event: None for event in as_list(declared) if isinstance(event, str)}


def jobs(document: Json) -> dict[str, Json]:
    return {name: as_dict(job) for name, job in as_dict(document.get("jobs")).items()}


def steps(job: Json) -> list[Json]:
    return [as_dict(step) for step in as_list(job.get("steps"))]


def uses(step: Json, action: str) -> bool:
    """True when the step uses the action, whatever its version reference."""
    return str(step.get("uses", "")).split("@", 1)[0] == action


def with_value(step: Json, key: str) -> object:
    return as_dict(step.get("with")).get(key)


def expect_steps(job_id: str, job: Json, expected: list[tuple[str, Test]]) -> list[str]:
    """Report each expected (description, test) step missing after its predecessor; extra steps may interleave."""
    found: list[str] = []
    position = 0
    listed = steps(job)
    for description, test in expected:
        for index in range(position, len(listed)):
            if test(listed[index]):
                position = index + 1
                break
        else:
            found.append(f"job {job_id} lacks the step: {description}")
    return found


def common(document: Json) -> list[str]:
    """Rules every shared workflow follows: read-only default permissions and timeouts."""
    found: list[str] = []
    if document.get("permissions") != {"contents": "read"}:
        found.append("top-level permissions must be exactly contents: read")
    for job_id, job in jobs(document).items():
        reusable = "uses" in job
        if "timeout-minutes" not in job and not reusable:
            found.append(f"job {job_id} sets no timeout-minutes")
    return found


def run(argv: list[str], name: str, violations: Callable[[Json], list[str]]) -> int:
    """Evaluate one workflow file of the snapshot selected by the execution point; return the exit status."""
    if len(argv) != ARGUMENT_COUNT:
        raise ValueError("expected argument: context file")
    point = execution_point(argv[1])
    target = f".github/workflows/{name}"
    content = read_file(select_snapshot(point), target)
    if content is None:
        print(f"PASS: {target} does not exist; nothing to check ({point})")
        return 0
    found = violations(parse(content))
    for message in found:
        print(f"FAIL: {target} {message}")
    if not found:
        print(f"PASS: {target} follows the shared structure ({point})")
    return 1 if found else 0


STATISTICS_CONTEXT = "secrets.STATISTICS_TOKEN"
GOVERNANCE = "christianpflugradt/repository-catalog"
PUBLISH = ".github/workflows/statistics-publish.yml"


def is_collect(job_id: str) -> bool:
    return job_id == "collect" or job_id.startswith("collect-")


def grants_write(job: Json) -> bool:
    return "write" in as_dict(job.get("permissions")).values()


def governed(job: Json, path: str) -> bool:
    """True when the job calls the shared workflow of the governance repository, pinned to a full commit SHA."""
    return re.fullmatch(rf"{re.escape(GOVERNANCE)}/{re.escape(path)}@[0-9a-f]{{40}}( #.*)?", str(job.get("uses", ""))) is not None


def publish_violations(job: Json) -> list[str]:
    found: list[str] = []
    if not governed(job, PUBLISH):
        found.append(f"job publish must use the shared workflow {PUBLISH} pinned to a full commit SHA")
    if not str(as_dict(job.get("with")).get("project", "")).strip():
        found.append("job publish must pass the project name as project")
    if as_dict(job.get("secrets")) != {"STATISTICS_TOKEN": "${{ secrets.STATISTICS_TOKEN }}"}:
        found.append(f"job publish must pass exactly STATISTICS_TOKEN as ${{{{ {STATISTICS_CONTEXT} }}}}")
    if "steps" in job:
        found.append("job publish must not define its own steps; the shared workflow sends the statistics")
    return found


def trigger_violations(document: Json) -> list[str]:
    found: list[str] = []
    if document.get("name") != "Statistics":
        found.append('name must be "Statistics"')
    events = triggers(document)
    push = as_dict(events.get("push"))
    if as_list(push.get("branches")) != ["main"]:
        found.append("must run on push to main")
    if set(events) - {"push"}:
        found.append("must run only on push to main, not on any other event")
    return found


def publication_violations(listed: dict[str, Json]) -> list[str]:
    found: list[str] = []
    collectors = [job_id for job_id in listed if is_collect(job_id)]
    if not collectors:
        found.append("a job collect or collect-<name> is missing")
    publish = listed.get("publish")
    if publish is None:
        found.append("job publish is missing")
        return found
    needed = as_list(publish.get("needs"))
    found.extend(f"job publish must need {job_id}" for job_id in collectors if job_id not in needed)
    if "refs/heads/main" not in " ".join(str(publish.get("if", "")).split()):
        found.append("job publish must run only on refs/heads/main")
    return found + publish_violations(publish)


def job_violations(job_id: str, job: Json) -> list[str]:
    found: list[str] = []
    if job_id != "publish" and STATISTICS_CONTEXT in json.dumps(job):
        found.append(f"job {job_id} must not use {STATISTICS_CONTEXT}; only publish may")
    if grants_write(job):
        found.append(f"job {job_id} must not grant write permissions")
    found.extend(
        f"job {job_id} must check out with persist-credentials: false"
        for step in steps(job)
        if uses(step, "actions/checkout") and flag(with_value(step, "persist-credentials")) != "false"
    )
    return found


def violations(document: Json) -> list[str]:
    listed = jobs(document)
    found = trigger_violations(document) + publication_violations(listed)
    for job_id, job in listed.items():
        found += job_violations(job_id, job)
    return found + common(document)


def main() -> int:
    return run(sys.argv, "statistics.yml", violations)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(2)
    except Exception as error:
        print(f"ERROR: unexpected {type(error).__name__}", file=sys.stderr)
        raise SystemExit(2) from error
