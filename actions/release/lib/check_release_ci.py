"""Verify push CI evidence within one trusted GitHub workflow run, including reruns.

Configured through CI_WORKFLOW (default .github/workflows/ci.yml) and CI_REQUIRED_JOBS (one job name per line, default Check)."""

import json
import os
import re
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from http.client import HTTPMessage, HTTPResponse
from typing import Protocol, TypedDict, TypeGuard, cast, final, override
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

type JsonObject = dict[str, object]

API_ROOT = "https://api.github.com"
RESPONSE_LIMIT = 4 * 1024 * 1024
REQUEST_TIMEOUT = 15
PAGE_SIZE = 100
MAX_PAGES = 10
MAX_ENTRIES = 1000
MAX_ATTEMPTS = 100
MAX_JOBS = 64
CONTROL_LIMIT = 32
PASS_EXIT = 0
FAIL_EXIT = 1
ERROR_EXIT = 2
STABLE_KEYS = ("id", "run_attempt", "updated_at", "status", "conclusion")


class NotReadyError(Exception):
    """Valid evidence that does not establish release readiness."""


class Policy(TypedDict):
    repository: str
    workflow: str
    event: str
    branch: str
    required_jobs: list[str]


class JobEvidence(TypedDict):
    id: int
    attempt: int


class Evidence(TypedDict):
    repository: str
    repository_id: int
    workflow: str
    workflow_id: int
    source_sha: str
    run_id: int
    run_attempt: int
    jobs: dict[str, JobEvidence]
    url: str


class Api(Protocol):
    def get(self, path: str, **parameters: str | int) -> JsonObject: ...

    def pages(self, path: str, key: str, **parameters: str | int) -> list[JsonObject]: ...


def require(condition: object, message: str) -> None:
    if not condition:
        raise ValueError(message)


def is_object(value: object) -> TypeGuard[JsonObject]:
    return isinstance(value, dict)


def is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def mapping(value: object, message: str) -> JsonObject:
    if not is_object(value):
        raise ValueError(message)
    return value


def integer(value: object) -> bool:
    return type(value) is int and value > 0


def positive(value: object, message: str) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError(message)
    return value


@final
class NoRedirect(HTTPRedirectHandler):
    @override
    def redirect_request(self, req: Request, fp: object, code: int, msg: str, headers: HTTPMessage, newurl: str) -> Request | None:
        raise ValueError("GitHub API redirects are not accepted")


@final
class GitHub:
    def __init__(self, token: str | None) -> None:
        if not token:
            raise ValueError("GITHUB_TOKEN is required with actions:read and contents:read")
        self.token = token
        self.opener = build_opener(NoRedirect())

    def get(self, path: str, **parameters: str | int) -> JsonObject:
        require(path.startswith("/repos/") and "?" not in path, "invalid API path")
        query = "?" + urlencode(parameters) if parameters else ""
        request = Request(
            "https://api.github.com" + path + query,
            headers={
                "Authorization": "Bearer " + self.token,
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "please-behave-ci-proof",
            },
        )
        try:
            with cast("HTTPResponse", self.opener.open(request, timeout=REQUEST_TIMEOUT)) as response:
                raw = response.read(RESPONSE_LIMIT + 1)
            require(len(raw) <= RESPONSE_LIMIT, "GitHub API response exceeds the limit")
            return mapping(cast("object", json.loads(raw)), "invalid GitHub API object")
        except HTTPError as exc:
            exc.close()
            raise ValueError(f"GitHub API returned HTTP {exc.code}; check permissions and rate limits") from None
        except (URLError, OSError, UnicodeError, json.JSONDecodeError):
            raise ValueError("GitHub API request failed or returned invalid JSON") from None

    def pages(self, path: str, key: str, **parameters: str | int) -> list[JsonObject]:
        rows: list[object] = []
        total: int | None = None
        for page in range(1, MAX_PAGES + 1):
            result = self.get(path, per_page=PAGE_SIZE, page=page, **parameters)
            count, batch = result.get("total_count"), result.get(key)
            if type(count) is not int or not 0 <= count < MAX_ENTRIES:
                raise ValueError("API evidence is incomplete or exceeds 999 entries")
            if not is_list(batch) or len(batch) > PAGE_SIZE:
                raise ValueError("invalid API page")
            require(total is None or total == count, "API evidence changed during pagination")
            total = count
            rows.extend(batch)
            if len(rows) == total:
                return entries(rows)
            require(batch and len(rows) < total, "incomplete API pagination")
        raise ValueError("incomplete API pagination")


def entries(rows: list[object]) -> list[JsonObject]:
    objects = [row for row in rows if is_object(row) and integer(row.get("id"))]
    require(len(objects) == len(rows), "invalid API entries")
    require(len({row["id"] for row in objects}) == len(rows), "duplicate API entries")
    return objects


def policy_from(env: Mapping[str, str]) -> Policy:
    """The CI policy: the repository's push workflow on main and the job names that must have succeeded."""
    jobs = [line.strip() for line in env.get("CI_REQUIRED_JOBS", "Check").splitlines() if line.strip()]
    policy = Policy(
        repository=env.get("GITHUB_REPOSITORY", ""),
        workflow=env.get("CI_WORKFLOW", ".github/workflows/ci.yml"),
        event="push",
        branch="main",
        required_jobs=jobs,
    )
    require(
        re.fullmatch(r"(?:please-behave|christianpflugradt|why-first)/[A-Za-z0-9_.-]+", policy["repository"]),
        "repository must belong to please-behave or christianpflugradt",
    )
    require(re.fullmatch(r"\.github/workflows/[A-Za-z0-9_-]+\.ya?ml", policy["workflow"]), "expected a GitHub workflow file path")
    require(
        1 <= len(jobs) <= MAX_JOBS and all(not any(ord(c) < CONTROL_LIMIT for c in job) for job in jobs),
        "required jobs must list explicit job names, including every required matrix entry",
    )
    require(len(set(jobs)) == len(jobs), "duplicate required job names")
    return policy


@dataclass(frozen=True)
class Expected:
    repo: str
    repository_id: int
    workflow: str
    workflow_id: int
    sha: str
    event: str
    branch: str
    current_run: str


def check_environment(policy: Policy, env: Mapping[str, str], head: str) -> str:
    repo, workflow = policy["repository"], policy["workflow"]
    sha = env.get("GITHUB_SHA", "")
    require(re.fullmatch(r"[0-9a-f]{40}", sha) is not None and sha == head, "checkout does not match GITHUB_SHA")
    require(env.get("GITHUB_REPOSITORY") == repo, "unexpected source repository")
    require(env.get("GITHUB_API_URL", API_ROOT) == API_ROOT, "only GitHub.com is supported")
    require(env.get("GITHUB_RUN_ID", "").isdigit(), "GITHUB_RUN_ID is required")
    current_workflow = env.get("GITHUB_WORKFLOW_REF", "").split("@", 1)[0]
    require(current_workflow.startswith(repo + "/.github/workflows/"), "GITHUB_WORKFLOW_REF is required")
    require(current_workflow != repo + "/" + workflow, "CI proof cannot depend on its own workflow")
    return sha


def repository_id_of(api: Api, env: Mapping[str, str], repo: str) -> int:
    repository = api.get("/repos/" + repo)
    require(repository.get("full_name") == repo, "unexpected repository identity")
    identifier = positive(repository.get("id"), "unexpected repository identity")
    require(str(identifier) == env.get("GITHUB_REPOSITORY_ID"), "repository ID does not match the release context")
    return identifier


def workflow_id_of(api: Api, base: str, workflow: str) -> int:
    definition = api.get(base + "/actions/workflows/" + quote(workflow.rsplit("/", 1)[1], safe=""))
    require(definition.get("path") == workflow, "unexpected CI workflow identity")
    return positive(definition.get("id"), "unexpected CI workflow identity")


def run_order(run: JsonObject) -> tuple[int, int]:
    return (positive(run.get("run_number"), "invalid workflow run numbers"), positive(run.get("id"), "invalid API entries"))


def latest(api: Api, runs_path: str, expected: Expected) -> JsonObject:
    runs = api.pages(runs_path, "workflow_runs", head_sha=expected.sha, event=expected.event, branch=expected.branch)
    if not runs:
        raise NotReadyError("No matching CI run exists for the exact source commit")
    require(all(integer(run.get("run_number")) for run in runs), "invalid workflow run numbers")
    # Do not filter by success: a newer pending or failed run must block.
    return max(runs, key=run_order)


def check_run(run: JsonObject, expected: Expected) -> None:
    require(
        run.get("head_sha") == expected.sha
        and run.get("workflow_id") == expected.workflow_id
        and run.get("event") == expected.event
        and run.get("head_branch") == expected.branch
        and run.get("path") == expected.workflow,
        "CI run does not match the expected source/workflow/event/branch",
    )
    for key in ("repository", "head_repository"):
        owner = run.get(key)
        require(
            is_object(owner) and owner.get("id") == expected.repository_id and owner.get("full_name") == expected.repo,
            "CI run belongs to an untrusted repository",
        )
    require(str(run.get("id")) != expected.current_run, "CI proof cannot use the current release run")
    attempt = positive(run.get("run_attempt"), "unsupported or missing run attempt")
    require(attempt <= MAX_ATTEMPTS, "unsupported or missing run attempt")
    if run.get("status") != "completed" or run.get("conclusion") != "success":
        raise NotReadyError("The latest matching CI run is not completed and successful")


def stable(newer: JsonObject, older: JsonObject) -> bool:
    return all(newer.get(key) == older.get(key) for key in STABLE_KEYS)


@dataclass
class JobSelector:
    """Partial reruns retain successful jobs from older attempts of this SAME run.
    The newest execution of each required name wins, including failures/skips."""

    api: Api
    run_path: str
    run_id: int
    sha: str
    required: set[str]
    selected: dict[str, JobEvidence] = field(default_factory=dict)

    def collect(self, attempt: int) -> None:
        names: set[str] = set()
        for job in self.api.pages(self.run_path + f"/attempts/{attempt}/jobs", "jobs"):
            require(job.get("run_id") == self.run_id and job.get("head_sha") == self.sha, "job does not belong to the selected source/run")
            require(job.get("run_attempt", attempt) == attempt, "job attempt does not match its API endpoint")
            name = job.get("name")
            if not isinstance(name, str) or name not in self.required:
                continue
            require(name not in names, "required job names are ambiguous within an attempt")
            names.add(name)
            if name in self.selected:
                continue
            if job.get("status") != "completed" or job.get("conclusion") != "success":
                raise NotReadyError(f"Required CI job {name!r} did not complete successfully")
            self.selected[name] = {"id": positive(job.get("id"), "invalid API entries"), "attempt": attempt}

    def select(self, attempts: int) -> dict[str, JobEvidence]:
        for attempt in range(attempts, 0, -1):
            self.collect(attempt)
            if set(self.selected) == self.required:
                break
        if set(self.selected) != self.required:
            raise NotReadyError("Missing required CI jobs: " + ", ".join(sorted(self.required - set(self.selected))))
        return self.selected


def verify(policy: Policy, env: Mapping[str, str], head: str, api: Api) -> Evidence:
    repo, workflow = policy["repository"], policy["workflow"]
    sha = check_environment(policy, env, head)
    base = "/repos/" + repo
    expected = Expected(
        repo=repo,
        repository_id=repository_id_of(api, env, repo),
        workflow=workflow,
        workflow_id=workflow_id_of(api, base, workflow),
        sha=sha,
        event=policy["event"],
        branch=policy["branch"],
        current_run=env["GITHUB_RUN_ID"],
    )
    runs_path = base + f"/actions/workflows/{expected.workflow_id}/runs"
    chosen = latest(api, runs_path, expected)
    run_path = base + f"/actions/runs/{positive(chosen.get('id'), 'invalid API entries')}"
    run = api.get(run_path)
    require(run.get("id") == chosen.get("id"), "workflow run identity changed")
    check_run(run, expected)
    run_id, attempts = (
        positive(run.get("id"), "invalid API entries"),
        positive(run.get("run_attempt"), "unsupported or missing run attempt"),
    )
    selected = JobSelector(api, run_path, run_id, sha, set(policy["required_jobs"])).select(attempts)
    after = api.get(run_path)
    check_run(after, expected)
    require(stable(after, run), "CI evidence changed while verifying jobs")
    newest = latest(api, runs_path, expected)
    check_run(newest, expected)
    require(stable(newest, after), "a newer matching CI run or attempt appeared during verification")
    return Evidence(
        repository=repo,
        repository_id=expected.repository_id,
        workflow=workflow,
        workflow_id=expected.workflow_id,
        source_sha=sha,
        run_id=run_id,
        run_attempt=attempts,
        jobs=selected,
        url=f"https://github.com/{repo}/actions/runs/{run_id}",
    )


def main() -> int:
    try:
        policy = policy_from(os.environ)
        result = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=REQUEST_TIMEOUT, check=True)
        evidence = verify(policy, os.environ, result.stdout.strip(), GitHub(os.environ.get("GITHUB_TOKEN")))
    except NotReadyError as exc:
        print(f"FAIL: {exc}")
        return FAIL_EXIT
    except (KeyError, ValueError, TypeError, OSError, subprocess.SubprocessError):
        # Suppress raw API/Git/parser diagnostics, which can contain credentials.
        print(
            "ERROR: CI proof could not be established; check policy, GitHub context, API availability and read permissions", file=sys.stderr
        )
        return ERROR_EXIT
    print("PASS: " + json.dumps(evidence, sort_keys=True))
    return PASS_EXIT


if __name__ == "__main__":
    sys.exit(main())
