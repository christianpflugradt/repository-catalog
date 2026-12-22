"""Verify that local definitions can register via the shared GitHub workflow."""

import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import cast

type Json = dict[str, object]

CALLER = ".github/workflows/register-rules.yml"
SHARED = ".github/workflows/rule-registration.yml"
CATALOG = "christianpflugradt/repository-catalog"
EXAMPLES = "please-behave/docs"
ORIGIN = re.compile(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([^/]+/[^/]+)", re.IGNORECASE)
VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*))?")
STANDARD_ROOTS = (
    ".please/checks",
    ".please/rules/checks",
    ".please/rules/reviews",
    ".please/rulesets",
    "rules/checks",
    "rules/reviews",
    "rulesets",
)
LEGACY_LOCAL = re.compile(r"\.please/(?:(?:checks|reviews)/[^/]+/rule\.toml|rule-sets/[^/]+\.toml)")
CURRENT_LOCAL = re.compile(r"\.please/(?:rules/(?:checks|reviews)/[^/]+/rule\.toml|rulesets/[^/]+/ruleset\.toml)")
GATEWAY_URL = {"GATEWAY_URL": "${{ secrets.GATEWAY_URL }}"}
PERMISSIONS = {"contents": "read", "id-token": "write"}
PUBLISH_AUTH_MESSAGE = ".please/config.toml must not set publish.auth or publish.key_env, which Please Behave 2.2.0 removed"
TRIGGERS = {"push", "pull_request", "workflow_dispatch"}
JOB_KEYS = {"uses", "with", "secrets", "name", "permissions"}


def as_json(value: object) -> Json | None:
    return cast("Json", value) if isinstance(value, dict) else None


def as_list(value: object) -> list[object] | None:
    return cast("list[object]", value) if isinstance(value, list) else None


def repository() -> str:
    result = subprocess.run(["git", "config", "--get", "remote.origin.url"], capture_output=True, text=True, check=False)
    if result.returncode == 1:
        return ""
    result.check_returncode()
    match = ORIGIN.fullmatch(result.stdout.strip())
    return match[1].removesuffix(".git").lower() if match else ""


def definition_files() -> list[Path]:
    candidates = subprocess.check_output(
        [
            "git",
            "ls-files",
            "--cached",
            "--others",
            "--exclude-standard",
            "-z",
            "--",
            ":(glob)**/rule.toml",
            ":(glob)**/ruleset.toml",
            ":(glob)**/policy.toml",
            ":(glob)**/assignments/*/assignment.toml",
            ":(glob).please/rule-sets/*.toml",
        ],
        text=True,
    )
    return [Path(name) for name in sorted(set(candidates.split("\0")) - {""}) if Path(name).is_file()]


def required_path(file: Path) -> str:
    name = file.as_posix()
    for root in STANDARD_ROOTS:
        if name.startswith(f"{root}/") and len(file.relative_to(root).parts) > 1:
            return f"{root}/**/{file.name}"
    return name


def shared_trigger(path: str) -> str:
    return f"{path.rstrip('/')}/**" if Path(path).is_dir() else path


def glob_literal(path: Path) -> str:
    return re.sub(r"([\\*?+\[\]!])", r"\\\1", path.as_posix())


def policy_triggers(definitions: list[Path]) -> set[str]:
    """Require each policy and, where it has assignment files, one filter for all of them."""
    collections = {path.parents[1] for path in definitions if path.name == "assignment.toml"}
    required: set[str] = set()
    for policy in (path for path in definitions if path.name == "policy.toml"):
        required.add(glob_literal(policy))
        if (collection := policy.parent / "assignments") in collections:
            required.add(f"{glob_literal(collection)}/**/assignment.toml")
    return required


def check_rules(rules: list[Path]) -> tuple[set[str], list[str]]:
    required: set[str] = set()
    failures: list[str] = []
    for rule in rules:
        with rule.open("rb") as source:
            try:
                definition: Json = tomllib.load(source)
            except tomllib.TOMLDecodeError:
                failures.append(f"{rule} must be valid TOML")
                continue
        version = definition.get("version")
        if not isinstance(version, str) or not VERSION.fullmatch(version):
            failures.append(f'{rule} must declare a version such as "1.0" or "1.0.1"')
        knowledge = rule.with_suffix(".yaml")
        if not knowledge.is_file():
            failures.append(f"{knowledge} is missing")
        required.update((required_path(rule), required_path(knowledge)))
        shared = as_list(definition.get("shared_paths")) or []
        required.update(shared_trigger(str(path)) for path in shared)
        prompt = (as_json(definition.get("review")) or {}).get("prompt")
        if isinstance(prompt, str):
            required.add(required_path(rule.parent / prompt))
    return required, failures


def path_failures(event: str, events: Json, required: set[str]) -> list[str]:
    trigger = as_json(events.get(event))
    if event == "push" and (trigger is None or trigger.get("branches") != ["main"]):
        return ["must limit pushes to branches: [main]"]
    paths = as_list((trigger or {}).get("paths"))
    if paths is None or any(not isinstance(path, str) or path.startswith("!") for path in paths):
        return [f"must declare a positive {event}.paths filter"]
    declared = {str(path) for path in paths}
    return [
        *(f"{event}.paths must include {path}" for path in sorted(required - declared)),
        *(f"{event}.paths includes an unrelated path: {path}" for path in sorted(declared - required)),
    ]


def trigger_failures(workflow: Json, required: set[str]) -> list[str]:
    failures: list[str] = []
    events = as_json(workflow.get("on"))
    if events is None or set(events) - TRIGGERS or not {"push", "pull_request"} <= set(events):
        failures.append("must run on push and pull_request and may also use workflow_dispatch")
        events = {}
    for event in ("push", "pull_request"):
        failures.extend(path_failures(event, events, required) if events else [])
    return failures


def job_failures(repo: str, workflow: Json, job: Json, *, register_only: bool) -> list[str]:
    failures: list[str] = []
    if job.get("permissions", workflow.get("permissions")) != PERMISSIONS:
        failures.append("must grant contents: read and id-token: write to the register job")
    reference = str(job.get("uses", ""))
    uses = rf"{re.escape(CATALOG + '/' + SHARED)}@[0-9a-f]{{40}}"
    if not re.fullmatch(uses, reference) and not (repo == CATALOG and reference == f"./{SHARED}"):
        failures.append(f"must use the shared {SHARED} pinned to a full commit SHA, or the relative path in the catalog")
    if set(job) - JOB_KEYS:
        failures.append("register must only call the shared workflow")
    inputs = as_json(job.get("with")) or {}
    if inputs.get("register-only", False) is not register_only:
        failures.append(f"register must use register-only: {str(register_only).lower()}")
    if job.get("secrets") != GATEWAY_URL:
        failures.append("register must pass only GATEWAY_URL explicitly")
    return failures


def check_workflow(repo: str, required: set[str], *, register_only: bool) -> list[str]:
    if not Path(CALLER).is_file():
        return ["is missing"]
    parsed = subprocess.run(["yq", "--output-format=json", ".", CALLER], capture_output=True, text=True, check=False)
    if parsed.returncode:
        return ["must be valid YAML"]
    workflow = as_json(cast("object", json.loads(parsed.stdout)))
    if workflow is None:
        return ["must be a YAML mapping"]

    failures = trigger_failures(workflow, required)
    jobs = as_json(workflow.get("jobs"))
    job = as_json(jobs["register"]) if jobs is not None and set(jobs) == {"register"} else None
    if job is None:
        return [*failures, "must contain exactly one job named register"]
    return failures + job_failures(repo, workflow, job, register_only=register_only)


def main() -> int:
    repo = repository()
    if not repo:
        print("PASS: no GitHub origin for rule registration")
        return 0
    definitions = definition_files()
    if repo == EXAMPLES:
        definitions = [path for path in definitions if path.name in {"policy.toml", "assignment.toml"}]
    legacy = next((path for path in definitions if LEGACY_LOCAL.fullmatch(path.as_posix())), None)
    current = next((path for path in definitions if CURRENT_LOCAL.fullmatch(path.as_posix())), None)
    if legacy and current:
        print(f"FAIL: mixed local layouts: {legacy} and {current}")
        return 1
    rules = [path for path in definitions if path.name in {"rule.toml", "ruleset.toml"}]
    policies = [path for path in definitions if path.name == "policy.toml"]
    if not (rules or policies):
        print("PASS: no local definitions to register")
        return 0
    required, failures = check_rules(rules)
    required.add(CALLER)
    required.update(policy_triggers(definitions))
    if repo == CATALOG:
        required.add(SHARED)
    config = Path(".please/config.toml")
    has_config = config.is_file()
    if rules or has_config:
        required.add(config.as_posix())
    settings: Json = tomllib.loads(config.read_text(encoding="utf-8")) if has_config else {}
    publish = as_json(settings.get("publish")) or {}
    if "auth" in publish or "key_env" in publish:
        failures.append(PUBLISH_AUTH_MESSAGE)
    failures.extend(f"{CALLER} {message}" for message in check_workflow(repo, required, register_only=not rules and not has_config))
    for failure in failures:
        print(f"FAIL: {failure}")
    if not failures:
        print("PASS: local definitions use the shared registration workflow")
    return int(bool(failures))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: could not check rule registration ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
