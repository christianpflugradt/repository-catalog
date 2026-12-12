"""Offline regression tests for tracking publication using a synthetic Git catalog."""

import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Protocol, cast, final, override
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().with_name("update-import-tracking.py")


class Tracking(Protocol):
    PREFIX: str

    def git(self, root: Path, *args: str) -> bytes: ...
    def packages(self, root: Path, revision: str) -> list[str]: ...
    def plan(self, root: Path, revision: str) -> list[str]: ...
    def latest_run(self, runs: list[dict[str, object]]) -> dict[str, object] | None: ...
    def wait_for_gate(
        self,
        required: list[str],
        if_run: list[str],
        fetch: Callable[[str], dict[str, object] | None],
        timeout_seconds: float,
        sleep: Callable[[float], None],
    ) -> None: ...

    GateError: type[Exception]


def load_tracking() -> Tracking:
    spec = importlib.util.spec_from_file_location("tracking", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(SCRIPT.name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("Tracking", cast("object", module))


tracking = load_tracking()


@final
class TrackingTests(unittest.TestCase):
    root: Path = Path()
    initial: str = ""

    @override
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        environment = {key: value for key, value in os.environ.items() if not key.startswith(("GIT_", "PLEASE_"))}
        environment.update(
            GIT_AUTHOR_NAME="Test",
            GIT_AUTHOR_EMAIL="test@example.invalid",
            GIT_COMMITTER_NAME="Test",
            GIT_COMMITTER_EMAIL="test@example.invalid",
        )
        self.enterContext(patch.dict(os.environ, environment, clear=True))
        _ = self.git("init", "--template=", "-b", "main")
        self.write("rulesets/sample/ruleset.toml", 'rules = ["rules/checks/example"]\n')
        self.write("rules/checks/example/rule.toml", 'id = "example"\n')
        self.write("rules/checks/example/check.py", 'print("original")\n')
        self.write("adapters/sample/adapter.toml", 'command = "python3"\n')
        self.write("adapters/sample/adapter.py", 'print("provider")\n')
        self.write("mise-tasks/sample/task", "#!/bin/sh\necho task\n")
        self.write("actions/sample/plan/action.yml", "name: Plan\n")
        self.write("actions/sample/lib/plan.mjs", "export {};\n")
        self.write(".github/workflows/release-plan.yml", "name: plan\n")
        self.write(".github/workflows/ci.yml", "name: ci\n")
        self.initial = self.commit()
        for package in tracking.packages(self.root, self.initial):
            self.track(package, self.initial)

    def git(self, *args: str) -> str:
        return tracking.git(self.root, *args).decode().strip()

    def write(self, name: str, content: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_text(content)

    def commit(self) -> str:
        _ = self.git("add", ".")
        _ = self.git("commit", "-m", "fixture")
        return self.git("rev-parse", "HEAD")

    def track(self, package: str, commit: str) -> None:
        _ = self.git("update-ref", tracking.PREFIX + package, commit)

    def updates(self) -> list[str]:
        return tracking.plan(self.root, self.git("rev-parse", "HEAD"))

    def test_pin_only_merge_and_unrelated_changes_do_not_publish(self) -> None:
        self.write(".please/config.toml", f'ref = "{self.initial}"\n')
        self.write("README.md", "documentation\n")
        self.write("rules/checks/unrelated/check.py", "unrelated\n")
        _ = self.commit()
        self.assertEqual(self.updates(), [])

    def test_rule_change_updates_only_its_ruleset_and_stops_after_pin_merge(self) -> None:
        self.write("rules/checks/example/check.py", 'print("changed")\n')
        changed = self.commit()
        self.assertEqual(self.updates(), [f"{changed}:refs/heads/updates/rulesets/sample"])
        self.track("rulesets/sample", changed)
        self.write(".please/config.toml", f'ref = "{changed}"\n')
        _ = self.commit()
        self.assertEqual(self.updates(), [])

    def test_adapter_change_updates_only_adapter(self) -> None:
        self.write("adapters/sample/adapter.py", 'print("changed")\n')
        changed = self.commit()
        self.assertEqual(self.updates(), [f"{changed}:refs/heads/updates/adapters/sample"])

    def test_task_group_change_updates_only_that_group(self) -> None:
        self.write("mise-tasks/sample/task", "#!/bin/sh\necho changed\n")
        self.write("mise-tasks/sample/helper", "helper\n")
        changed = self.commit()
        self.assertEqual(self.updates(), [f"{changed}:refs/heads/updates/mise-tasks/sample"])
        self.track("mise-tasks/sample", changed)
        self.write("mise-tasks/other/task", "#!/bin/sh\n")
        added = self.commit()
        self.assertEqual(self.updates(), [f"{added}:refs/heads/updates/mise-tasks/other"])

    def test_action_group_change_updates_only_that_group(self) -> None:
        self.write("actions/sample/lib/plan.mjs", "export const changed = true;\n")
        changed = self.commit()
        self.assertEqual(self.updates(), [f"{changed}:refs/heads/updates/actions/sample"])

    def test_release_workflows_form_one_package_and_other_workflows_do_not_count(self) -> None:
        self.write(".github/workflows/ci.yml", "name: changed ci\n")
        _ = self.commit()
        self.assertEqual(self.updates(), [])
        self.write(".github/workflows/release-readiness.yml", "name: readiness\n")
        added = self.commit()
        self.assertEqual(self.updates(), [f"{added}:refs/heads/updates/workflows/release"])

    def test_statistics_workflows_form_their_own_package(self) -> None:
        self.write(".github/workflows/statistics-publish.yml", "name: publish\n")
        added = self.commit()
        self.assertEqual(self.updates(), [f"{added}:refs/heads/updates/workflows/statistics"])

    def test_rule_registration_workflow_forms_its_own_package(self) -> None:
        self.write(".github/workflows/rule-registration.yml", "name: registration\n")
        added = self.commit()
        self.assertEqual(self.updates(), [f"{added}:refs/heads/updates/workflows/rule"])

    def test_ci_workflows_form_their_own_package(self) -> None:
        self.write(".github/workflows/ci-check.yml", "name: check\n")
        added = self.commit()
        self.assertEqual(self.updates(), [f"{added}:refs/heads/updates/workflows/ci"])

    def test_resource_addition_deletion_and_mode_change_count(self) -> None:
        for operation in ("add", "delete", "mode"):
            with self.subTest(operation=operation):
                if operation == "add":
                    self.write("rules/checks/example/data.txt", "resource\n")
                elif operation == "delete":
                    (self.root / "rules/checks/example/data.txt").unlink()
                else:
                    _ = self.git("update-index", "--chmod=+x", "rules/checks/example/check.py")
                    (self.root / "rules/checks/example/check.py").chmod(0o755)
                changed = self.commit()
                self.assertEqual(self.updates(), [f"{changed}:refs/heads/updates/rulesets/sample"])
                self.track("rulesets/sample", changed)

    def test_rule_membership_change_counts_even_with_unchanged_rule_bytes(self) -> None:
        self.write("rulesets/sample/ruleset.toml", "rules = []\n")
        changed = self.commit()
        self.assertEqual(self.updates(), [f"{changed}:refs/heads/updates/rulesets/sample"])

    def test_missing_rule_and_removed_package_fail_closed(self) -> None:
        (self.root / "rules/checks/example/rule.toml").unlink()
        _ = self.commit()
        with self.assertRaises(subprocess.CalledProcessError):
            _ = self.updates()
        (self.root / "rulesets/sample/ruleset.toml").unlink()
        _ = self.commit()
        with self.assertRaisesRegex(ValueError, "retiring packages"):
            _ = self.updates()

    def test_tracking_branch_from_before_the_definition_rename_is_compared(self) -> None:
        _ = self.git("mv", "rulesets/sample/ruleset.toml", "rulesets/sample/config.toml")
        legacy = self.commit()
        self.track("rulesets/sample", legacy)
        _ = self.git("mv", "rulesets/sample/config.toml", "rulesets/sample/ruleset.toml")
        renamed = self.commit()
        self.assertEqual(self.updates(), [f"{renamed}:refs/heads/updates/rulesets/sample"])

    def test_initialization_and_late_ci_completion(self) -> None:
        _ = self.git("update-ref", "-d", tracking.PREFIX + "adapters/sample")
        self.assertEqual(self.updates(), [f"{self.initial}:refs/heads/updates/adapters/sample"])
        self.track("adapters/sample", self.initial)
        self.write("rules/checks/example/check.py", "changed\n")
        changed = self.commit()
        self.track("rulesets/sample", changed)
        self.assertEqual(tracking.plan(self.root, self.initial), [])

    def test_divergent_tracking_branch_is_not_overwritten(self) -> None:
        _ = self.git("checkout", "--orphan", "diverged")
        _ = self.git("commit", "-m", "unrelated history")
        self.track("rulesets/sample", self.git("rev-parse", "HEAD"))
        with self.assertRaisesRegex(ValueError, "diverges"):
            _ = tracking.plan(self.root, self.initial)

    def test_publication_to_local_remote_is_idempotent_after_pin_merge(self) -> None:
        with tempfile.TemporaryDirectory() as remote:
            _ = subprocess.run(["git", "init", "--bare", "--template=", remote], check=True, capture_output=True)
            _ = self.git("remote", "add", "origin", remote)

            def publish() -> None:
                _ = subprocess.run([sys.executable, "-B", str(SCRIPT), "--publish"], cwd=self.root, check=True, capture_output=True)

            publish()
            self.write("rules/checks/example/check.py", "changed\n")
            changed = self.commit()
            publish()
            self.write(".please/config.toml", f'ref = "{changed}"\n')
            _ = self.commit()
            publish()
            self.assertEqual(self.git("rev-parse", tracking.PREFIX + "rulesets/sample"), changed)
            self.assertEqual(self.git("rev-parse", tracking.PREFIX + "adapters/sample"), self.initial)


def finished(conclusion: str, run_id: int = 1) -> dict[str, object]:
    return {"id": run_id, "status": "completed", "conclusion": conclusion, "html_url": f"https://example.invalid/{run_id}"}


RUNNING: dict[str, object] = {"id": 1, "status": "in_progress", "conclusion": None}


@final
class GateTests(unittest.TestCase):
    def gate(self, runs: dict[str, list[dict[str, object]]], required: list[str], if_run: list[str], ticks: int = 100) -> list[float]:
        """Run the gate against successive answers per workflow; the last answer repeats. Returns the sleeps."""
        positions = dict.fromkeys(runs, 0)
        sleeps: list[float] = []

        def fetch(workflow: str) -> dict[str, object] | None:
            answers = runs.get(workflow, [])
            if not answers:
                return None
            answer = answers[min(positions[workflow], len(answers) - 1)]
            positions[workflow] += 1
            return answer

        def sleep(seconds: float) -> None:
            sleeps.append(seconds)

        tracking.wait_for_gate(required, if_run, fetch, ticks * 15, sleep)
        return sleeps

    def test_successful_workflows_pass_without_waiting(self) -> None:
        self.assertEqual(
            self.gate({"ci.yml": [finished("success")], "register.yml": [finished("success")]}, ["ci.yml"], ["register.yml"]), []
        )

    def test_a_workflow_that_did_not_run_is_fine_when_only_required_if_run(self) -> None:
        self.assertEqual(self.gate({"ci.yml": [finished("success")]}, ["ci.yml"], ["register.yml"]), [])

    def test_missing_required_run_fails(self) -> None:
        with self.assertRaisesRegex(tracking.GateError, r"ci\.yml has no run"):
            _ = self.gate({}, ["ci.yml"], [])

    def test_failed_cancelled_and_skipped_required_runs_fail(self) -> None:
        for conclusion in ("failure", "cancelled", "skipped", "timed_out"):
            with self.subTest(conclusion=conclusion), self.assertRaisesRegex(tracking.GateError, f"concluded {conclusion}"):
                _ = self.gate({"ci.yml": [finished(conclusion)]}, ["ci.yml"], [])

    def test_failed_registration_fails_even_when_ci_succeeded(self) -> None:
        with self.assertRaisesRegex(tracking.GateError, r"register\.yml concluded failure"):
            _ = self.gate({"ci.yml": [finished("success")], "register.yml": [finished("failure")]}, ["ci.yml"], ["register.yml"])

    def test_running_workflow_is_waited_for(self) -> None:
        sleeps = self.gate(
            {"ci.yml": [finished("success")], "register.yml": [RUNNING, RUNNING, finished("success")]}, ["ci.yml"], ["register.yml"]
        )
        self.assertEqual(len(sleeps), 2)

    def test_a_run_that_fails_after_waiting_fails_the_gate(self) -> None:
        with self.assertRaisesRegex(tracking.GateError, "concluded failure"):
            _ = self.gate({"ci.yml": [RUNNING, finished("failure")]}, ["ci.yml"], [])

    def test_a_failure_does_not_wait_for_other_running_workflows(self) -> None:
        with self.assertRaisesRegex(tracking.GateError, "concluded failure"):
            _ = self.gate({"ci.yml": [finished("failure")], "register.yml": [RUNNING]}, ["ci.yml"], ["register.yml"], ticks=0)

    def test_a_run_that_never_finishes_fails_at_the_wait_limit(self) -> None:
        with self.assertRaisesRegex(tracking.GateError, "still running"):
            _ = self.gate({"ci.yml": [RUNNING]}, ["ci.yml"], [], ticks=3)

    def test_the_newest_run_decides(self) -> None:
        self.assertEqual(
            tracking.latest_run([finished("failure", 7), finished("success", 9), finished("failure", 8)]), finished("success", 9)
        )
        self.assertIsNone(tracking.latest_run([]))


if __name__ == "__main__":
    _ = unittest.main()
