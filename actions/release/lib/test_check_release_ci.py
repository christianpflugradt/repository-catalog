"""Offline GitHub evidence fixtures, including successful partial reruns."""

from __future__ import annotations

import importlib.util
import io
import unittest
from copy import deepcopy
from http.client import HTTPMessage
from pathlib import Path
from typing import TYPE_CHECKING, Self, final
from unittest.mock import patch
from urllib.request import Request

if TYPE_CHECKING:
    from . import check_release_ci as mod
    from .check_release_ci import JsonObject, Policy
else:
    spec = importlib.util.spec_from_file_location("ci_proof", Path(__file__).with_name("check_release_ci.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

SHA = "a" * 40
REPOSITORY = "christianpflugradt/PassingBy"
POLICY: Policy = {
    "repository": REPOSITORY,
    "workflow": ".github/workflows/ci.yml",
    "event": "push",
    "branch": "main",
    "required_jobs": ["Check (linux)", "Check (macos)"],
}
ENV = {
    "GITHUB_SHA": SHA,
    "GITHUB_REPOSITORY": REPOSITORY,
    "GITHUB_REPOSITORY_ID": "7",
    "GITHUB_RUN_ID": "99",
    "GITHUB_WORKFLOW_REF": f"{REPOSITORY}/.github/workflows/release.yml@refs/heads/main",
}
PAGE_SIZE = 100
SECOND = 2


def job(name: str, attempt: int = 1, conclusion: str | None = "success", ident: int = 1) -> JsonObject:
    return {
        "id": ident,
        "name": name,
        "run_id": 10,
        "head_sha": SHA,
        "run_attempt": attempt,
        "status": "completed",
        "conclusion": conclusion,
    }


@final
class API:
    def __init__(self) -> None:
        self.run: JsonObject = {
            "id": 10,
            "run_number": 1,
            "run_attempt": 1,
            "head_sha": SHA,
            "workflow_id": 8,
            "path": POLICY["workflow"],
            "head_branch": "main",
            "event": "push",
            "status": "completed",
            "conclusion": "success",
            "updated_at": "unchanged",
            "repository": {"id": 7, "full_name": REPOSITORY},
            "head_repository": {"id": 7, "full_name": REPOSITORY},
        }
        self.runs: list[JsonObject] = [self.run]
        self.attempts: dict[int, list[JsonObject]] = {1: [job("Check (linux)"), job("Check (macos)", ident=2)]}
        self.reads = 0

    def get(self, path: str, **_: str | int) -> JsonObject:
        if path == f"/repos/{REPOSITORY}":
            return {"id": 7, "full_name": REPOSITORY}
        if path.endswith("/workflows/ci.yml"):
            return {"id": 8, "path": POLICY["workflow"]}
        if path.endswith("/runs/10"):
            self.reads += 1
            return deepcopy(self.run)
        raise AssertionError(path)

    def pages(self, path: str, key: str, **params: str | int) -> list[JsonObject]:
        if key == "workflow_runs":
            if params != {"head_sha": SHA, "event": "push", "branch": "main"}:
                raise AssertionError(params)
            return deepcopy(self.runs)
        return deepcopy(self.attempts[int(path.split("/")[-2])])


def verify(api: API, policy: Policy | None = None, env: dict[str, str] | None = None) -> mod.Evidence:
    return mod.verify(policy or POLICY, env or ENV, SHA, api)


@final
class Response:
    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def read(self, _: int) -> bytes:
        return b"not json"


class ProofTests(unittest.TestCase):
    def test_success_records_exact_identity_and_jobs(self) -> None:
        proof = verify(API())
        self.assertEqual(proof["source_sha"], SHA)
        self.assertEqual(proof["repository_id"], 7)
        self.assertEqual(proof["workflow_id"], 8)
        self.assertEqual(set(proof["jobs"]), set(POLICY["required_jobs"]))

    def test_successful_partial_rerun_retains_successful_previous_jobs(self) -> None:
        api = API()
        api.run["run_attempt"] = 2
        api.attempts[1][1]["conclusion"] = "failure"
        api.attempts[2] = [job("Check (macos)", 2, ident=3)]
        proof = verify(api)
        self.assertEqual(proof["jobs"]["Check (linux)"]["attempt"], 1)
        self.assertEqual(proof["jobs"]["Check (macos)"]["attempt"], 2)

    def test_newest_job_execution_wins_over_old_success(self) -> None:
        api = API()
        api.run["run_attempt"] = 2
        for status in ("failure", "skipped", "cancelled", "neutral", None):
            with self.subTest(status=status):
                api.attempts[2] = [job("Check (linux)", 2, status, ident=3)]
                with self.assertRaises(mod.NotReadyError):
                    _ = verify(api)

    def test_missing_pending_failed_runs_never_pass(self) -> None:
        api = API()
        api.runs = []
        with self.assertRaises(mod.NotReadyError):
            _ = verify(api)
        api.runs = [api.run]
        for status, conclusion in [
            ("queued", None),
            ("in_progress", None),
            ("completed", "failure"),
            ("completed", "cancelled"),
            ("completed", "skipped"),
        ]:
            api.run.update(status=status, conclusion=conclusion)
            with self.assertRaises(mod.NotReadyError):
                _ = verify(api)

    def test_does_not_fall_back_to_older_successful_run(self) -> None:
        api = API()
        old = deepcopy(api.run)
        old.update(id=9, run_number=1)
        api.run.update(run_number=2, conclusion="failure")
        api.runs = [old, api.run]
        with self.assertRaises(mod.NotReadyError):
            _ = verify(api)

    def test_untrusted_identity_and_self_reference_are_rejected(self) -> None:
        api = API()
        for field, value in [
            ("head_sha", "b" * 40),
            ("workflow_id", 9),
            ("event", "pull_request"),
            ("head_branch", "other"),
            ("path", ".github/workflows/other.yml"),
        ]:
            with self.subTest(field=field):
                original = api.run[field]
                api.run[field] = value
                with self.assertRaises(ValueError):
                    _ = verify(api)
                api.run[field] = original
        for key in ("repository", "head_repository"):
            original = api.run[key]
            api.run[key] = {"id": 70, "full_name": "attacker/cli"}
            with self.assertRaises(ValueError):
                _ = verify(api)
            api.run[key] = original
        for change in [
            {"GITHUB_SHA": "b" * 40},
            {"GITHUB_REPOSITORY": "attacker/cli"},
            {"GITHUB_REPOSITORY_ID": "8"},
            {"GITHUB_RUN_ID": "10"},
            {"GITHUB_WORKFLOW_REF": f"{REPOSITORY}/.github/workflows/ci.yml@refs/heads/main"},
            {"GITHUB_API_URL": "https://attacker.invalid"},
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                _ = verify(api, env={**ENV, **change})

    def test_missing_duplicate_foreign_and_pending_jobs_block(self) -> None:
        api = API()
        api.attempts[1] = [job("Check (linux)")]
        with self.assertRaises(mod.NotReadyError):
            _ = verify(api)
        api.attempts[1] = [job("Check (linux)"), job("Check (linux)", ident=2)]
        with self.assertRaises(ValueError):
            _ = verify(api)
        api.attempts[1] = [job("Check (linux)"), job("Check (macos)", ident=2)]
        for field, value in [("run_id", 9), ("head_sha", "b" * 40), ("run_attempt", 2)]:
            original = api.attempts[1][0][field]
            api.attempts[1][0][field] = value
            with self.assertRaises(ValueError):
                _ = verify(api)
            api.attempts[1][0][field] = original
        api.attempts[1][0]["status"] = "in_progress"
        with self.assertRaises(mod.NotReadyError):
            _ = verify(api)

    def test_rerun_during_verification_blocks(self) -> None:
        api = API()
        get = api.get

        def changed(path: str, **parameters: str | int) -> JsonObject:
            result = get(path, **parameters)
            if api.reads == SECOND:
                result["run_attempt"] = 2
            return result

        with patch.object(api, "get", side_effect=changed), self.assertRaises(ValueError):
            _ = verify(api)

    def test_new_run_during_verification_blocks(self) -> None:
        api = API()
        pages = api.pages
        calls = 0

        def newer(path: str, key: str, **params: str | int) -> list[JsonObject]:
            nonlocal calls
            result = pages(path, key, **params)
            if key == "workflow_runs":
                calls += 1
                if calls == SECOND:
                    result[0].update(id=11, run_number=2)
            return result

        with patch.object(api, "pages", side_effect=newer), self.assertRaises(ValueError):
            _ = verify(api)

    def test_policy_is_derived_from_the_context_and_two_inputs(self) -> None:
        env = {"GITHUB_REPOSITORY": REPOSITORY, "CI_REQUIRED_JOBS": "Check (linux)\n\n Check (macos) \n"}
        self.assertEqual(mod.policy_from(env), POLICY)
        self.assertEqual(mod.policy_from({"GITHUB_REPOSITORY": REPOSITORY})["required_jobs"], ["Check"])
        for change in [
            {"CI_REQUIRED_JOBS": " \n"},
            {"CI_REQUIRED_JOBS": "Check\nCheck"},
            {"GITHUB_REPOSITORY": "attacker/cli"},
            {"CI_WORKFLOW": "../ci.yml"},
        ]:
            with self.assertRaises(ValueError):
                _ = mod.policy_from({**env, **change})

    def test_api_pagination_is_complete_and_fails_closed(self) -> None:
        api = mod.GitHub("test-token")
        entries = [{"id": i + 1} for i in range(PAGE_SIZE + 1)]
        pages = [{"total_count": PAGE_SIZE + 1, "jobs": entries[:PAGE_SIZE]}, {"total_count": PAGE_SIZE + 1, "jobs": entries[PAGE_SIZE:]}]
        with patch.object(api, "get", side_effect=pages):
            self.assertEqual(api.pages(f"/repos/{REPOSITORY}/jobs", "jobs"), entries)
        invalid: list[JsonObject] = [
            {"total_count": 1, "jobs": []},
            {"total_count": 1000, "jobs": []},
            {"total_count": 2, "jobs": [{"id": 1}, {"id": 1}]},
            {"total_count": "1", "jobs": []},
        ]
        for result in invalid:
            with patch.object(api, "get", return_value=result), self.assertRaises(ValueError):
                _ = api.pages(f"/repos/{REPOSITORY}/jobs", "jobs")

    def test_api_errors_and_invalid_json_cannot_pass_or_disclose_tokens(self) -> None:
        api = mod.GitHub("private-test-token")
        with (
            patch.object(api.opener, "open", side_effect=OSError("private-test-token")),
            self.assertRaisesRegex(ValueError, "request failed") as error,
        ):
            _ = api.get(f"/repos/{REPOSITORY}")
        self.assertNotIn("private-test-token", str(error.exception))
        with patch.object(api.opener, "open", return_value=Response()), self.assertRaises(ValueError):
            _ = api.get(f"/repos/{REPOSITORY}")
        with self.assertRaises(ValueError):
            _ = mod.GitHub("")
        with self.assertRaises(ValueError):
            _ = mod.NoRedirect().redirect_request(
                Request("https://api.github.com/"), io.BytesIO(), 302, "Found", HTTPMessage(), "https://evil.invalid"
            )


if __name__ == "__main__":
    _ = unittest.main()
