"""Violation detection of the dependency-audit-workflow check on parsed workflows."""

import copy
import importlib.util
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import ClassVar, Protocol, cast

type Document = dict[str, object]


class DependencyAuditWorkflow(Protocol):
    def violations(self, document: Document) -> list[str]: ...

    def manifest_violations(self, paths: list[str], patterns: list[str]) -> list[str]: ...

    def read_patterns(self, path: Path) -> list[str]: ...


def load_module(name: str, path: Path) -> object:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SCRIPT = Path(__file__).resolve().parent / "check.py"
mod = cast("DependencyAuditWorkflow", load_module("dependency_audit_workflow", SCRIPT))

SHA = "0123456789abcdef0123456789abcdef01234567"
OTHER = "76543210fedcba9876543210fedcba9876543210"
AUDIT = "christianpflugradt/repository-catalog/actions/dependency-audit"
WORKFLOW: Document = {
    "name": "Dependency Audit",
    "on": {"schedule": [{"cron": "17 3 * * *"}], "workflow_dispatch": None},
    "permissions": {"contents": "read"},
    "env": {"AUDIT_FAIL_ON": "medium"},
    "jobs": {
        "audit": {
            "runs-on": "ubuntu-24.04",
            "timeout-minutes": 30,
            "steps": [
                {"uses": f"actions/checkout@{SHA}", "with": {"persist-credentials": False}},
                {"uses": f"{AUDIT}/npm@{SHA} # updates/actions/dependency-audit", "with": {"directory": "."}},
                {"uses": f"{AUDIT}/report@{SHA}", "if": "${{ !cancelled() }}", "with": {"fail-on": "${{ env.AUDIT_FAIL_ON }}"}},
            ],
        }
    },
}


def section(document: Document, *path: str) -> Document:
    node = document
    for key in path:
        node = cast("Document", node[key])
    return node


def audit_steps(document: Document) -> list[Document]:
    return cast("list[Document]", section(document, "jobs", "audit")["steps"])


def changed(mutate: Callable[[Document], object]) -> list[str]:
    document = copy.deepcopy(WORKFLOW)
    _ = mutate(document)
    return mod.violations(document)


def schedule(*crons: str) -> Callable[[Document], object]:
    return lambda d: section(d, "on").update(schedule=[{"cron": cron} for cron in crons])


def trigger(event: str) -> Callable[[Document], object]:
    return lambda d: section(d, "on").update({event: None})


def threshold(value: str) -> Callable[[Document], object]:
    return lambda d: section(d, "env").update(AUDIT_FAIL_ON=value)


def audit_step(index: int) -> Callable[[Document], Document]:
    return lambda d: audit_steps(d)[index]


def pin(index: int, uses: str) -> Callable[[Document], object]:
    return lambda d: audit_steps(d)[index].update(uses=uses)


def add_cargo(document: Document, sha: str = SHA) -> None:
    audit_steps(document).insert(2, {"uses": f"{AUDIT}/cargo@{sha}", "with": {"directory": "backend"}})


class DependencyAuditWorkflowTests(unittest.TestCase):
    def test_standard_workflow_passes(self) -> None:
        self.assertEqual(mod.violations(WORKFLOW), [])

    def test_schedule_must_be_one_daily_early_fixed_time_off_the_hour(self) -> None:
        for cron in (
            "0 3 * * *",
            "17 5 * * *",
            "17 * * * *",
            "*/15 3 * * *",
            "17 3 * * 1,3",
            "17 3 1 * *",
            "17 3 * 6 1",
            "17 3 * * MON",
            "17 3 *",
        ):
            self.assertTrue(changed(schedule(cron)), cron)
        self.assertTrue(changed(schedule("17 3 * * *", "41 2 * * *")))
        self.assertTrue(changed(lambda d: section(d, "on").pop("schedule")))

    def test_weekly_schedule_passes(self) -> None:
        self.assertEqual(changed(schedule("41 2 * * 1")), [])

    def test_dispatch_is_required_and_change_triggers_fail(self) -> None:
        self.assertTrue(changed(lambda d: section(d, "on").pop("workflow_dispatch")))
        for event in ("push", "pull_request", "pull_request_target"):
            self.assertTrue(changed(trigger(event)), event)

    def test_threshold_must_be_a_known_literal(self) -> None:
        for value in ("critical", "low", "high"):
            self.assertEqual(changed(threshold(value)), [])
        for value in ("none", "Medium", "${{ vars.LEVEL }}"):
            self.assertTrue(changed(threshold(value)), value)
        self.assertTrue(changed(lambda d: d.pop("env")))

    def test_audit_job_naming(self) -> None:
        self.assertEqual(changed(lambda d: section(d, "jobs").update({"audit-npm": section(d, "jobs").pop("audit")})), [])
        self.assertTrue(changed(lambda d: section(d, "jobs").update({"scan": section(d, "jobs").pop("audit")})))

    def test_write_permissions_and_checkout_credentials_fail(self) -> None:
        self.assertTrue(changed(lambda d: section(d, "jobs", "audit").update(permissions={"issues": "write"})))
        self.assertTrue(changed(lambda d: audit_step(0)(d).pop("with")))
        self.assertTrue(changed(lambda d: d.update(permissions={"contents": "write"})))

    def test_the_report_ends_the_job_and_follows_the_threshold(self) -> None:
        self.assertTrue(changed(lambda d: audit_steps(d).pop()))
        self.assertTrue(changed(lambda d: audit_steps(d).append(audit_steps(d)[1])))
        self.assertTrue(changed(lambda d: audit_step(2)(d).pop("if")))
        self.assertTrue(changed(lambda d: audit_step(2)(d).update({"if": "success()"})))
        self.assertTrue(changed(lambda d: section(audit_step(2)(d), "with").update({"fail-on": "high"})))
        self.assertTrue(changed(lambda d: audit_step(2)(d).update({"uses": f"{AUDIT}/report@{SHA}", "with": {}})))

    def test_at_least_one_audit_action_is_called(self) -> None:
        self.assertTrue(changed(lambda d: audit_steps(d).pop(1)))

    def test_several_audits_are_fine_when_they_share_one_commit(self) -> None:
        self.assertEqual(changed(add_cargo), [])
        self.assertTrue(changed(lambda d: add_cargo(d, OTHER)))

    def test_audit_actions_must_be_pinned_to_a_full_commit(self) -> None:
        self.assertTrue(changed(pin(1, f"{AUDIT}/npm@main")))
        self.assertTrue(changed(pin(2, f"{AUDIT}/report@v1")))

    def test_name_and_timeout_fail(self) -> None:
        self.assertTrue(changed(lambda d: d.update(name="Audit")))
        self.assertTrue(changed(lambda d: section(d, "jobs", "audit").pop("timeout-minutes")))


class ManifestTests(unittest.TestCase):
    PATTERNS: ClassVar[list[str]] = ["package.json", "requirements*.txt", "Cargo.toml"]

    def test_manifests_are_found_in_every_directory_by_file_name(self) -> None:
        paths = ["README.md", "app/api/package.json", "requirements-dev.txt", "docs/requirements.md", "Cargo.lock", "x/cargo.toml"]
        self.assertEqual(mod.manifest_violations(paths, self.PATTERNS), ["app/api/package.json", "requirements-dev.txt"])

    def test_no_manifest_is_clean(self) -> None:
        self.assertEqual(mod.manifest_violations(["src/main.py", "notes.txt"], self.PATTERNS), [])

    def test_patterns_ignore_comments_and_blank_lines(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifests.txt"
            _ = path.write_text("# comment\n\npackage.json\n  go.mod  \n", encoding="utf-8")
            self.assertEqual(mod.read_patterns(path), ["package.json", "go.mod"])


if __name__ == "__main__":
    _ = unittest.main()
