"""Verify that local rule owners can register via the shared GitHub workflow."""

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
VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")
STANDARD_ROOTS = (".please/checks", "rules/checks", "rules/reviews", "rulesets")
GATEWAY_URL = {"GATEWAY_URL": "${{ secrets.GATEWAY_URL }}"}
GATEWAY_KEY = {"GATEWAY_KEY": "${{ secrets.GATEWAY_KEY }}"}
PERMISSIONS = {"contents": "read", "id-token": "write"}
PUBLISH_AUTH_MESSAGE = (
    '.please/config.toml must set publish.auth to "github-oidc" or use API-key authentication with publish.key_env = "PLEASE_GATEWAY_KEY"'
)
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


def rule_files() -> list[Path]:
    candidates = subprocess.check_output(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z", "--", ":(glob)**/rule.toml", ":(glob)**/ruleset.toml"],
        text=True,
    )
    return [Path(name) for name in sorted(set(candidates.split("\0")) - {""}) if Path(name).is_file()]


def required_path(file: Path) -> str:
    name = file.as_posix()
    for root in STANDARD_ROOTS:
        if name.startswith(f"{root}/") and len(file.relative_to(root).parts) > 1:
            return f"{root}/**/{file.name}"
    return name


def check_rules(rules: list[Path]) -> tuple[set[str], list[str]]:
    required = {".please/config.toml", CALLER}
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
            failures.append(f'{rule} must declare a version such as "1.0"')
        knowledge = rule.with_suffix(".yaml")
        if not knowledge.is_file():
            failures.append(f"{knowledge} is missing")
        required.update((required_path(rule), required_path(knowledge)))
        prompt = (as_json(definition.get("review")) or {}).get("prompt")
        if isinstance(prompt, str):
            required.add(required_path(rule.parent / prompt))
    return required, failures


def trigger_failures(workflow: Json, required: set[str]) -> list[str]:
    failures: list[str] = []
    events = as_json(workflow.get("on"))
    if events is None or set(events) - {"push", "workflow_dispatch"} or "push" not in events:
        failures.append("must run on push and may also use workflow_dispatch")
        events = {}
    push = as_json(events.get("push"))
    if push is None or push.get("branches") != ["main"]:
        failures.append("must limit pushes to branches: [main]")
        push = {}
    paths = as_list(push.get("paths"))
    if paths is None or any(not isinstance(path, str) or path.startswith("!") for path in paths):
        failures.append("must declare a positive push.paths filter")
    else:
        declared = {str(path) for path in paths}
        failures.extend(f"push.paths must include {path}" for path in sorted(required - declared))
        failures.extend(f"push.paths includes an unrelated path: {path}" for path in sorted(declared - required))
    return failures


def job_failures(repo: str, workflow: Json, job: Json, *, oidc: bool) -> list[str]:
    failures: list[str] = []
    if job.get("permissions", workflow.get("permissions")) != PERMISSIONS:
        failures.append("must grant contents: read and id-token: write to the register job")
    reference = str(job.get("uses", ""))
    uses = rf"{re.escape(CATALOG + '/' + SHARED)}@[0-9a-f]{{40}}"
    if not re.fullmatch(uses, reference) and not (repo == CATALOG and reference == f"./{SHARED}"):
        failures.append(f"must use the shared {SHARED} pinned to a full commit SHA, or the relative path in the catalog")
    if set(job) - JOB_KEYS:
        failures.append("register must only call the shared workflow")
    secrets = job.get("secrets")
    if secrets != GATEWAY_URL | GATEWAY_KEY and not (oidc and secrets == GATEWAY_URL):
        failures.append("register must pass GATEWAY_URL explicitly and pass GATEWAY_KEY for API-key authentication")
    return failures


def check_workflow(repo: str, required: set[str], *, oidc: bool) -> list[str]:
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
    return failures + job_failures(repo, workflow, job, oidc=oidc)


def main() -> int:
    repo = repository()
    if not repo:
        print("PASS: no GitHub origin for rule registration")
        return 0
    if repo == EXAMPLES:
        print("PASS: documentation examples are excluded from registration")
        return 0
    rules = rule_files()
    if not rules:
        print("PASS: no local rule definitions to register")
        return 0
    required, failures = check_rules(rules)
    if repo == CATALOG:
        required.add(SHARED)
    config = Path(".please/config.toml")
    settings: Json = tomllib.loads(config.read_text(encoding="utf-8")) if config.is_file() else {}
    publish = as_json(settings.get("publish")) or {}
    oidc = publish.get("auth") == "github-oidc"
    if not oidc and (publish.get("auth", "api-key") != "api-key" or publish.get("key_env") != "PLEASE_GATEWAY_KEY"):
        failures.append(PUBLISH_AUTH_MESSAGE)
    failures.extend(f"{CALLER} {message}" for message in check_workflow(repo, required, oidc=oidc))
    for failure in failures:
        print(f"FAIL: {failure}")
    if not failures:
        print("PASS: local rule versions use the shared registration workflow")
    return int(bool(failures))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: could not check rule registration ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
