"""Require the shared structure of release.yml: the shared plan and readiness workflows, candidate jobs and the only job that publishes."""

import fnmatch
import json
import os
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
        print(f"FAIL: {target} does not exist ({point})")
        return 1
    found = violations(parse(content))
    for message in found:
        print(f"FAIL: {target} {message}")
    if not found:
        print(f"PASS: {target} follows the shared structure ({point})")
    return 1 if found else 0


GOVERNANCE = "christianpflugradt/repository-catalog"
PLAN = ".github/workflows/release-plan.yml"
READINESS = ".github/workflows/release-readiness.yml"
ACTIONS = "actions/release"
REQUIRED_JOBS = {"plan", "release-readiness", "release-candidate", "publish"}
CANDIDATE_JOB = re.compile(r"release-candidate(-[a-z0-9]+)*")
KNOWN_ACTIONS = {"check-ci", "check-image", "evidence", "governance", "plan", "publish", "publish-image", "publish-release"}
FORBIDDEN_FILES = ("release.config.*", ".releaserc*")
ARTIFACT_POLICY_SHAPE = '.github/release-artifacts.json must be an object with "root" and a non-empty "targets"'


def governed(step_or_job: Json, path: str) -> bool:
    """True when the job or step uses the shared workflow or action of the governance repository, pinned to a full commit SHA."""
    return re.fullmatch(rf"{re.escape(GOVERNANCE)}/{re.escape(path)}@[0-9a-f]{{40}}( #.*)?", str(step_or_job.get("uses", ""))) is not None


def needs(job: Json) -> set[object]:
    return set(as_list(job.get("needs")))


def publishes(step: Json) -> bool:
    return any(uses_governance(step, f"{ACTIONS}/{name}") for name in ("publish", "publish-release", "publish-image"))


def publishes_images(step: Json) -> bool:
    """True for publish-image, and for publish with images: 'true'."""
    return uses_governance(step, f"{ACTIONS}/publish-image") or (
        uses_governance(step, f"{ACTIONS}/publish") and flag(with_value(step, "images")) == "true"
    )


def operation(step: Json, name: str) -> bool:
    return uses_governance(step, f"{ACTIONS}/evidence") and with_value(step, "operation") == name


def uses_governance(step: Json, path: str) -> bool:
    return str(step.get("uses", "")).startswith(f"{GOVERNANCE}/{path}@")


def has_step(job: Json, test: Test) -> bool:
    return any(test(step) for step in steps(job))


def plan_violations(job: Json) -> list[str]:
    found: list[str] = []
    if not governed(job, PLAN):
        found.append(f"job plan must use the shared workflow {PLAN} pinned to a full commit SHA")
    if job.get("if") != "github.ref == 'refs/heads/main'":
        found.append("job plan must run only on refs/heads/main")
    if job.get("permissions") != {"contents": "write"}:
        found.append("job plan must have exactly contents: write")
    return found


def readiness_violations(job: Json) -> list[str]:
    found: list[str] = []
    if not governed(job, READINESS):
        found.append(f"job release-readiness must use the shared workflow {READINESS} pinned to a full commit SHA")
    if needs(job) != {"plan"}:
        found.append("job release-readiness must need plan only, so that it runs in parallel with the candidate")
    if job.get("permissions") != {"contents": "read", "actions": "read"}:
        found.append("job release-readiness must have exactly contents: read and actions: read")
    if with_value(job, "source-sha") != "${{ needs.plan.outputs.source_sha }}":
        found.append("job release-readiness must pass the source_sha output of plan as source-sha")
    return found


def writes_of(job: Json) -> set[str]:
    return {key for key, value in as_dict(job.get("permissions")).items() if value == "write"}


def candidate_violations(job_id: str, job: Json, *, publishes_images: bool) -> list[str]:
    found: list[str] = []
    if not needs(job) or "plan" not in needs(job) or not all(need == "plan" or CANDIDATE_JOB.fullmatch(str(need)) for need in needs(job)):
        found.append(
            f"job {job_id} must need plan, and otherwise only other candidate jobs, so that it runs in parallel with release-readiness"
        )
    if writes_of(job) - {"id-token"}:
        found.append(f"job {job_id} must not have write permissions other than id-token; only publish may publish")
    expected: list[tuple[str, Test]] = [
        (f"{ACTIONS}/governance pinned to a full commit SHA", lambda s: uses_governance(s, f"{ACTIONS}/governance"))
    ]
    if publishes_images:
        expected.append(
            (f"{ACTIONS}/check-image, because the repository publishes images", lambda s: uses_governance(s, f"{ACTIONS}/check-image"))
        )
    expected.append(("the evidence action with operation record", lambda s: operation(s, "record")))
    return found + expect_steps(job_id, job, expected)


def publish_violations(job: Json, others: set[str]) -> list[str]:
    found: list[str] = []
    if needs(job) != set(others):
        found.append("job publish must need every other job, so that nothing runs after or beside the publication")
    condition = str(job.get("if", ""))
    found.extend(
        f"job publish must run only when {name} succeeded"
        for name in sorted(others - {"plan"})
        if f"needs.{name}.result == 'success'" not in condition
    )
    if len([s for s in steps(job) if publishes(s)]) != 1:
        found.append("job publish must publish exactly once, with publish (files, images or both)")
    found += expect_steps(
        "publish",
        job,
        [
            ("the evidence action with operation verify", lambda s: operation(s, "verify")),
            ("the publish action", publishes),
        ],
    )
    writes = writes_of(job)
    if any(publishes_images(s) for s in steps(job)):
        if writes != {"contents", "packages", "id-token", "attestations"}:
            found.append("job publish must have exactly contents, packages, id-token and attestations: write when it publishes images")
    elif writes not in ({"contents"}, {"contents", "id-token"}):
        found.append("job publish must have contents: write, and id-token: write to record the release, when it publishes files")
    return found


def header_violations(document: Json) -> list[str]:
    found: list[str] = []
    if document.get("name") != "Release":
        found.append('name must be "Release"')
    events = triggers(document)
    if "workflow_dispatch" not in events:
        found.append("must run on workflow_dispatch")
    if {"push", "pull_request", "pull_request_target"} & set(events):
        found.append("must not run on push or pull requests")
    concurrency = as_dict(document.get("concurrency"))
    if concurrency.get("group") != "release-main" or flag(concurrency.get("cancel-in-progress")) != "false":
        found.append("concurrency must be group release-main without cancel-in-progress")
    return found


def step_violations(job_id: str, step: Json) -> list[str]:
    found: list[str] = []
    if re.search(r"semantic-release|npm run release", str(step.get("run", ""))):
        found.append(f"job {job_id} must not run Semantic Release itself; the shared actions do")
    if str(step.get("uses", "")).startswith(GOVERNANCE) and not re.search(r"@[0-9a-f]{40}", str(step["uses"])):
        found.append(f"job {job_id} uses a governance action without a full commit SHA")
    action = re.fullmatch(rf"{re.escape(GOVERNANCE)}/{re.escape(ACTIONS)}/([a-z-]+)@.*", str(step.get("uses", "")))
    if action and action[1] not in KNOWN_ACTIONS:
        found.append(f"job {job_id} uses the unknown release action {action[1]}; it was renamed or removed")
    return found


def violations(document: Json) -> list[str]:
    found = header_violations(document)
    listed = jobs(document)
    candidates = {job_id for job_id in listed if CANDIDATE_JOB.fullmatch(job_id)}
    unexpected = set(listed) - REQUIRED_JOBS - candidates
    if not set(listed) >= REQUIRED_JOBS or unexpected:
        found.append(
            f"jobs must be {', '.join(sorted(REQUIRED_JOBS))} and, if needed, further candidate jobs named release-candidate-<name>"
        )
        return found + common(document)
    found += plan_violations(listed["plan"]) + readiness_violations(listed["release-readiness"])
    image_release = has_step(listed["publish"], publishes_images)
    for job_id in sorted(candidates):
        found += candidate_violations(job_id, listed[job_id], publishes_images=image_release)
    found += publish_violations(listed["publish"], set(listed) - {"publish"})
    for job_id, job in listed.items():
        for step in steps(job):
            found += step_violations(job_id, step)
    return found + common(document)


def repository_violations(selected: str) -> list[str]:
    """Own release machinery next to the shared one, and the missing artifact policy."""
    names = tracked_names(selected)
    found = [
        f"{name} must not exist; the shared release actions own the Semantic Release policy"
        for pattern in FORBIDDEN_FILES
        for name in names
        if fnmatch.fnmatchcase(name, pattern)
    ]
    package = read_file(selected, "package.json")
    if package is not None and "release" in as_dict(load_json(package)):
        found.append('package.json must not have a "release" key; the shared release actions own the Semantic Release policy')
    policy = read_file(selected, ".github/release-artifacts.json")
    if policy is None:
        found.append(".github/release-artifacts.json is missing")
    else:
        data = load_json(policy)
        if not isinstance(data, dict):
            found.append(ARTIFACT_POLICY_SHAPE)
        else:
            declared = cast("Json", data)
            if set(declared) != {"root", "targets"} or not isinstance(declared["targets"], dict) or not declared["targets"]:
                found.append(ARTIFACT_POLICY_SHAPE)
    return found


def tracked_names(selected: str) -> list[str]:
    """Root file names of the selected snapshot."""
    if selected == "head":
        raw = subprocess.run(["git", "ls-tree", "-z", "--name-only", "HEAD"], capture_output=True, check=False)
    else:
        raw = subprocess.run(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", ":(top,glob)*"], capture_output=True, check=False
        )
    if raw.returncode:
        raise RuntimeError(f"git failed (exit {raw.returncode})")
    return sorted({os.fsdecode(path) for path in raw.stdout.split(b"\0") if path and b"/" not in path})


def main() -> int:
    if len(sys.argv) != ARGUMENT_COUNT:
        raise ValueError("expected argument: context file")
    status = run(sys.argv, "release.yml", violations)
    point = execution_point(sys.argv[1])
    found = repository_violations(select_snapshot(point))
    for message in found:
        print(f"FAIL: {message}")
    return 1 if (status or found) else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: {type(error).__name__}: {error}", file=sys.stderr)
        raise SystemExit(2) from error
