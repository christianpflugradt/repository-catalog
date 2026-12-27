"""Violation detection of the private-ci-workflow check on parsed workflows."""

import copy
import importlib.util
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Protocol, cast


class CheckModule(Protocol):
    def violations(self, document: dict[str, object]) -> list[str]: ...


SCRIPT = Path(__file__).resolve().parent / "check.py"
spec = importlib.util.spec_from_file_location("private_ci_workflow", SCRIPT)
if spec is None or spec.loader is None:
    raise ImportError(SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
mod = cast("CheckModule", cast("object", module))

SHA = "0123456789abcdef0123456789abcdef01234567"
G = "christianpflugradt/repository-catalog"
WORKFLOW: dict[str, object] = {
    "name": "CI",
    "on": {"pull_request": None},
    "permissions": {"contents": "read"},
    "concurrency": {"group": "ci-${{ github.ref }}", "cancel-in-progress": True},
    "jobs": {"check": {"uses": f"{G}/.github/workflows/ci-check-private.yml@{SHA} # updates/workflows/ci"}},
}


def section(document: dict[str, object], *path: str) -> dict[str, object]:
    node = document
    for key in path:
        node = cast("dict[str, object]", node[key])
    return node


def changed(mutate: Callable[[dict[str, object]], object]) -> list[str]:
    document = copy.deepcopy(WORKFLOW)
    _ = mutate(document)
    return mod.violations(document)


class PrivateCiWorkflowTests(unittest.TestCase):
    def test_lean_workflow_passes(self) -> None:
        self.assertEqual(mod.violations(WORKFLOW), [])

    def test_push_to_main_passes(self) -> None:
        self.assertEqual(changed(lambda d: section(d, "on").update(push={"branches": ["main"]})), [])

    def test_push_must_be_limited_to_main(self) -> None:
        self.assertTrue(changed(lambda d: section(d, "on").update(push=None)))
        self.assertTrue(changed(lambda d: section(d, "on").update(push={"branches": ["main", "dev"]})))

    def test_missing_concurrency_fails(self) -> None:
        self.assertTrue(changed(lambda d: d.pop("concurrency")))

    def test_check_calls_the_pinned_shared_workflow(self) -> None:
        self.assertTrue(changed(lambda d: section(d, "jobs", "check").update(uses=f"{G}/.github/workflows/ci-check-private.yml@main")))
        self.assertTrue(changed(lambda d: section(d, "jobs", "check").update(uses=f"{G}/.github/workflows/ci-check.yml@{SHA}")))
        self.assertTrue(changed(lambda d: section(d, "jobs", "check").update(steps=[{"run": "true"}])))

    def test_reviews_stay_out(self) -> None:
        self.assertTrue(changed(lambda d: section(d, "jobs", "check").update(secrets={"GEMINI_API_KEY": "${{ secrets.GEMINI_API_KEY }}"})))

    def test_gateway_url_accepts_an_optional_key(self) -> None:
        both = {"GATEWAY_URL": "${{ secrets.GATEWAY_URL }}", "GATEWAY_KEY": "${{ secrets.GATEWAY_KEY }}"}
        self.assertEqual(changed(lambda d: section(d, "jobs", "check").update(secrets=both)), [])
        self.assertEqual(changed(lambda d: section(d, "jobs", "check").update(secrets={"GATEWAY_URL": both["GATEWAY_URL"]})), [])
        self.assertTrue(changed(lambda d: section(d, "jobs", "check").update(secrets={"GATEWAY_KEY": both["GATEWAY_KEY"]})))
        self.assertTrue(
            changed(lambda d: section(d, "jobs", "check").update(secrets={**both, "GEMINI_API_KEY": "${{ secrets.GEMINI_API_KEY }}"}))
        )

    def test_runner_input_must_be_versioned_or_self_hosted(self) -> None:
        self.assertEqual(changed(lambda d: section(d, "jobs", "check").update({"with": {"runner": "ubuntu-26.04"}})), [])
        self.assertEqual(changed(lambda d: section(d, "jobs", "check").update({"with": {"runner": "self-hosted"}})), [])
        self.assertTrue(changed(lambda d: section(d, "jobs", "check").update({"with": {"runner": "strato"}})))
        self.assertTrue(changed(lambda d: section(d, "jobs", "check").update({"with": {"runner": "ubuntu-latest"}})))

    def test_matrix_fails(self) -> None:
        self.assertTrue(changed(lambda d: section(d, "jobs", "check").update(strategy={"matrix": {"os": ["a"]}})))

    def test_own_runner_needs_no_savings(self) -> None:
        def comfortable(d: dict[str, object]) -> None:
            _ = d.pop("concurrency")
            section(d, "on").update(push=None, schedule=[{"cron": "0 3 * * *"}])
            section(d, "jobs", "check").update({"with": {"runner": "self-hosted"}, "strategy": {"matrix": {"part": ["a", "b"]}}})

        self.assertEqual(changed(comfortable), [])

    def test_own_runner_keeps_the_structure(self) -> None:
        def own(d: dict[str, object]) -> dict[str, object]:
            section(d, "jobs", "check").update({"with": {"runner": "self-hosted"}})
            return d

        self.assertTrue(changed(lambda d: own(d).update(permissions={"contents": "write"})))
        self.assertTrue(changed(lambda d: own(d).update(on={"push": None})))
        self.assertTrue(changed(lambda d: section(own(d), "jobs", "check").update(steps=[{"run": "true"}])))


if __name__ == "__main__":
    _ = unittest.main()
