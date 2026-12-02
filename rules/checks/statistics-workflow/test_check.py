"""Violation detection of the statistics-workflow check on parsed workflows."""

import copy
import importlib.util
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Protocol, cast

type Json = dict[str, object]

SCRIPT = Path(__file__).resolve().parent / "check.py"


class Check(Protocol):
    def violations(self, document: Json) -> list[str]: ...


def load_check() -> Check:
    spec = importlib.util.spec_from_file_location("statistics_workflow", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("Check", cast("object", module))


mod = load_check()

SHA = "0123456789abcdef0123456789abcdef01234567"
G = "christianpflugradt/repository-catalog"
WORKFLOW: Json = {
    "name": "Statistics",
    "on": {"push": {"branches": ["main"]}},
    "permissions": {"contents": "read"},
    "jobs": {
        "collect": {
            "runs-on": "ubuntu-24.04",
            "timeout-minutes": 30,
            "steps": [{"uses": "actions/checkout@v7", "with": {"persist-credentials": False}}],
        },
        "publish": {
            "needs": ["collect"],
            "if": "github.ref == 'refs/heads/main'",
            "uses": f"{G}/.github/workflows/statistics-publish.yml@{SHA} # updates/workflows/statistics",
            "with": {"project": "example"},
            "secrets": {"STATISTICS_TOKEN": "${{ secrets.STATISTICS_TOKEN }}"},
        },
    },
}


def jobs(document: Json) -> Json:
    return cast("Json", document["jobs"])


def job(document: Json, name: str) -> Json:
    return cast("Json", jobs(document)[name])


def steps(document: Json, name: str) -> list[Json]:
    return cast("list[Json]", job(document, name)["steps"])


def changed(mutate: Callable[[Json], object]) -> list[str]:
    document = copy.deepcopy(WORKFLOW)
    _ = mutate(document)
    return mod.violations(document)


class StatisticsWorkflowTests(unittest.TestCase):
    def test_standard_workflow_passes(self) -> None:
        self.assertEqual(mod.violations(WORKFLOW), [])

    def test_several_collect_jobs_must_all_be_awaited(self) -> None:
        def two(d: Json) -> None:
            jobs(d)["collect-backend"] = copy.deepcopy(jobs(d).pop("collect"))
            jobs(d)["collect-renderer"] = copy.deepcopy(job(d, "collect-backend"))
            job(d, "publish")["needs"] = ["collect-backend", "collect-renderer"]

        self.assertEqual(changed(two), [])
        self.assertTrue(changed(lambda d: (two(d), job(d, "publish").update(needs=["collect-backend"]))))

    def test_triggers_and_name(self) -> None:
        self.assertTrue(changed(lambda d: d.update(name="Stats")))
        self.assertTrue(changed(lambda d: cast("Json", d["on"]).update(workflow_dispatch={})))
        self.assertTrue(changed(lambda d: cast("Json", cast("Json", d["on"])["push"]).update(branches=["main", "dev"])))

    def test_publish_calls_the_pinned_shared_workflow(self) -> None:
        self.assertTrue(changed(lambda d: job(d, "publish").update(uses=f"{G}/.github/workflows/statistics-publish.yml@main")))
        self.assertTrue(changed(lambda d: job(d, "publish").update(uses=f"other/repo/.github/workflows/statistics-publish.yml@{SHA}")))
        self.assertTrue(changed(lambda d: job(d, "publish").pop("uses")))

    def test_publish_passes_project_and_the_token_explicitly(self) -> None:
        self.assertTrue(changed(lambda d: job(d, "publish").pop("with")))
        self.assertTrue(changed(lambda d: job(d, "publish").pop("secrets")))
        self.assertTrue(changed(lambda d: job(d, "publish").update(secrets="inherit")))
        self.assertTrue(changed(lambda d: cast("Json", job(d, "publish")["secrets"]).update(OTHER="x")))

    def test_publish_has_no_own_steps_and_runs_only_on_main(self) -> None:
        self.assertTrue(changed(lambda d: job(d, "publish").update(steps=[{"run": "gh api x"}])))
        self.assertTrue(changed(lambda d: job(d, "publish").pop("if")))

    def test_only_publish_uses_the_secret(self) -> None:
        self.assertTrue(changed(lambda d: steps(d, "collect").append({"env": {"T": "${{ secrets.STATISTICS_TOKEN }}"}})))

    def test_permissions_checkout_and_timeouts(self) -> None:
        self.assertTrue(changed(lambda d: d.update(permissions={"contents": "write"})))
        self.assertTrue(changed(lambda d: job(d, "collect").update(permissions={"contents": "write"})))
        self.assertTrue(changed(lambda d: job(d, "collect").pop("timeout-minutes")))
        self.assertTrue(changed(lambda d: cast("Json", steps(d, "collect")[0]["with"]).update(**{"persist-credentials": True})))


if __name__ == "__main__":
    _ = unittest.main()
