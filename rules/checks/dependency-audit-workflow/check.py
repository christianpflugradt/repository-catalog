"""Require the shared structure of dependency-audit.yml, or no known dependency manifest when the repository declares none."""

import fnmatch
import json
import os
import re
import stat
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import cast

# Imported rule resources must remain immutable.
sys.dont_write_bytecode = True

ARGUMENT_COUNT = 2
MANIFEST_ARGUMENT_COUNT = 4
CRON_FIELDS = 5
MINUTES_PER_HOUR = 60
SNAPSHOTS = {"pre-commit": "worktree", "check": "worktree", "pre-push": "head"}


def as_dict(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


def execution_point(context_file: str) -> str:
    with Path(context_file).open(encoding="utf-8") as handle:
        context = cast("object", json.load(handle))
    point = as_dict(context).get("execution_point")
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


def parse(content: bytes) -> dict[str, object]:
    """Return the workflow as a dict; invalid YAML or a non-mapping document is a technical failure."""
    result = subprocess.run(["yq", "--output-format=json", "."], input=content, capture_output=True, check=False)
    if result.returncode:
        raise ValueError(f"yq cannot parse the workflow: {result.stderr.decode(errors='replace').strip()}")
    document = cast("object", json.loads(result.stdout))
    match document:
        case dict():
            return cast("dict[str, object]", document)
        case _:
            raise ValueError("the workflow is not a YAML mapping")


def flag(value: object) -> str:
    """Compare booleans and their quoted spellings alike."""
    return str(value).lower()


def as_list(value: object) -> list[object]:
    if value is None:
        return []
    return cast("list[object]", value) if isinstance(value, list) else [value]


def triggers(document: dict[str, object]) -> dict[str, object]:
    """Map each trigger event to its configuration, whichever form `on` is written in."""
    declared = document.get("on")
    if isinstance(declared, dict):
        return cast("dict[str, object]", declared)
    return {event: None for event in as_list(declared) if isinstance(event, str)}


def jobs(document: dict[str, object]) -> dict[str, dict[str, object]]:
    return {name: as_dict(job) for name, job in as_dict(document.get("jobs")).items()}


def steps(job: dict[str, object]) -> list[dict[str, object]]:
    return [as_dict(step) for step in as_list(job.get("steps"))]


def uses(step: dict[str, object], action: str) -> bool:
    """True when the step uses the action, whatever its version reference."""
    return str(step.get("uses", "")).split("@", 1)[0] == action


def with_value(step: dict[str, object], key: str) -> object:
    return as_dict(step.get("with")).get(key)


def runs(step: dict[str, object], command: str) -> bool:
    return str(step.get("run", "")).strip() == command


def please_behave(step: dict[str, object], point: str) -> bool:
    return uses(step, "please-behave/action") and with_value(step, "execution-point") == point


def expect_steps(job_id: str, job: dict[str, object], expected: list[tuple[str, Callable[[dict[str, object]], bool]]]) -> list[str]:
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


SEVERITIES = ("low", "medium", "high", "critical")
THRESHOLD = "AUDIT_FAIL_ON"
LATEST_HOUR = 4  # 04:xx UTC is before 07:00 in Europe/Berlin in both summer and winter time.


REMEDY = "remove the declaration and add .github/workflows/dependency-audit.yml"
GOVERNANCE_ACTION = re.compile(r"christianpflugradt/repository-catalog/actions/dependency-audit/([a-z0-9-]+)@([0-9a-f]{40})( #.*)?")


def is_audit(job_id: str) -> bool:
    return job_id == "audit" or job_id.startswith("audit-")


def audit_action(step: dict[str, object]) -> tuple[str, str] | None:
    """The name and the commit of the shared audit action a step calls, or None for any other step."""
    match = GOVERNANCE_ACTION.fullmatch(str(step.get("uses", "")))
    return (match.group(1), match.group(2)) if match else None


def audit_steps_violations(job_id: str, job: dict[str, object]) -> list[str]:
    """The audit job calls at least one audit action and ends with the report, all pinned to one commit of the governance repository."""
    listed = steps(job)
    calls = [audit_action(step) for step in listed]
    if any(
        str(step.get("uses", "")).startswith("christianpflugradt/repository-catalog/actions/dependency-audit") and call is None
        for step, call in zip(listed, calls, strict=True)
    ):
        return [f"job {job_id} must pin every dependency audit action to a full commit SHA"]
    found: list[str] = []
    if len({call[1] for call in calls if call}) > 1:
        found.append(f"job {job_id} must call all dependency audit actions at the same commit")
    if not any(call and call[0] != "report" for call in calls):
        found.append(f"job {job_id} must call at least one audit action of actions/dependency-audit before the report")
    if not listed or not calls[-1] or calls[-1][0] != "report":
        found.append(f"job {job_id} must end with the report action of actions/dependency-audit")
    else:
        report = listed[-1]
        if "!cancelled()" not in str(report.get("if", "")).replace(" ", ""):
            found.append(f"job {job_id} must run the report with if: ${{{{ !cancelled() }}}}, so that it judges failed scans too")
        if with_value(report, "fail-on") != f"${{{{ env.{THRESHOLD} }}}}":
            found.append(f"the report of job {job_id} must take fail-on from ${{{{ env.{THRESHOLD} }}}}")
    if sum(1 for call in calls if call and call[0] == "report") > 1:
        found.append(f"job {job_id} must call the report action once")
    return found


def grants_write(job: dict[str, object]) -> bool:
    return "write" in as_dict(job.get("permissions")).values()


def schedule_violations(events: dict[str, object]) -> list[str]:
    """The audit runs daily or weekly at a fixed early time, at a minute off the busy top of the hour."""
    entries = as_list(as_dict(events).get("schedule"))
    if len(entries) != 1:
        return ["must have exactly one schedule entry"]
    fields = str(as_dict(entries[0]).get("cron", "")).split()
    if len(fields) != CRON_FIELDS or fields[2:4] != ["*", "*"] or not (fields[4] == "*" or re.fullmatch(r"[0-7]", fields[4])):
        return ["schedule must run daily or weekly: day of month and month are *, day of week is * or one weekday number"]
    minute, hour = fields[0], fields[1]
    if not (minute.isdigit() and hour.isdigit()):
        return ["schedule must use a fixed hour and minute"]
    found: list[str] = []
    if not 1 <= int(minute) < MINUTES_PER_HOUR:
        found.append("schedule minute must be 1 to 59, not the top of the hour")
    if int(hour) > LATEST_HOUR:
        found.append(f"schedule hour must be 0 to {LATEST_HOUR} UTC, before 07:00 in Europe/Berlin")
    return found


def job_violations(job_id: str, job: dict[str, object]) -> list[str]:
    found: list[str] = []
    if grants_write(job):
        found.append(f"job {job_id} must not grant write permissions")
    if is_audit(job_id):
        found += audit_steps_violations(job_id, job)
    for step in steps(job):
        if uses(step, "actions/checkout") and flag(with_value(step, "persist-credentials")) != "false":
            found.append(f"job {job_id} must check out with persist-credentials: false")
    return found


def violations(document: dict[str, object]) -> list[str]:
    found: list[str] = []
    if document.get("name") != "Dependency Audit":
        found.append('name must be "Dependency Audit"')
    events = triggers(document)
    found += schedule_violations(events)
    if "workflow_dispatch" not in events:
        found.append("must run on workflow_dispatch")
    if {"push", "pull_request", "pull_request_target"} & set(events):
        found.append("must not run on push or pull requests")
    threshold = as_dict(document.get("env")).get(THRESHOLD)
    if threshold not in SEVERITIES:
        found.append(f"top-level env {THRESHOLD} must be one of: {', '.join(SEVERITIES)}")
    listed = jobs(document)
    if not any(is_audit(job_id) for job_id in listed):
        found.append("a job audit or audit-<name> is missing")
    for job_id, job in listed.items():
        found += job_violations(job_id, job)
    return found + common(document)


def tracked_paths(selected: str) -> list[str]:
    """Paths of the selected snapshot in every directory."""
    if selected == "head":
        raw = subprocess.run(["git", "ls-tree", "-rz", "--name-only", "HEAD"], capture_output=True, check=False)
    else:
        raw = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], capture_output=True, check=False)
    if raw.returncode:
        raise RuntimeError(f"git failed (exit {raw.returncode})")
    paths = {os.fsdecode(path) for path in raw.stdout.split(b"\0") if path}
    return sorted(path for path in paths if selected == "head" or Path(path).is_symlink() or Path(path).exists())


def read_patterns(path: str | Path) -> list[str]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")]


def manifest_violations(paths: list[str], patterns: list[str]) -> list[str]:
    """Dependency manifests found anywhere in the project; matching is on the file name and case-sensitive."""
    return [path for path in paths if any(fnmatch.fnmatchcase(PurePosixPath(path).name, pattern) for pattern in patterns)]


def declared_none(context_file: str, patterns_file: str) -> int:
    point = execution_point(context_file)
    found = manifest_violations(tracked_paths(select_snapshot(point)), read_patterns(patterns_file))
    for path in found:
        print(f"FAIL: dependencies is none, but {path!a} declares dependencies; {REMEDY}")
    if not found:
        print(f"PASS: no known dependency manifest ({point})")
    return 1 if found else 0


def main() -> int:
    if len(sys.argv) != MANIFEST_ARGUMENT_COUNT:
        raise ValueError("expected arguments: context file, dependencies, manifests file")
    if sys.argv[2] == "audited":
        return run(sys.argv[:2], "dependency-audit.yml", violations)
    if sys.argv[2] == "none":
        return declared_none(sys.argv[1], sys.argv[3])
    raise ValueError("dependencies must be audited or none")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(2)
    except Exception as exc:  # A crash is a technical failure, never a FAIL verdict.
        print(f"ERROR: unexpected {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(2) from exc
