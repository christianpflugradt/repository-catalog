"""Offline tests for selecting Python suites from a run context."""

import importlib.util
import unittest
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast, final

type Context = dict[str, object]
type Selector = Callable[[Path, Context], tuple[list[Path], str | None]]

RULE_TEST = "rules/checks/example/test_check.py"
OTHER_RULE_TEST = "rules/checks/other/test_check.py"
ADAPTER_TEST = "adapters/example/test_adapter.py"
ACTION_TEST = "actions/example/lib/test_action.py"
MANIFEST_TEST = ".github/scripts/test_action_manifests.py"
RELEASE_TASK_TEST = ".github/scripts/test_mise_release_task.py"
RUNNER_TEST = ".please/rules/checks/python-tests/test_run.py"
ALL_TESTS = (RULE_TEST, OTHER_RULE_TEST, ADAPTER_TEST, ACTION_TEST, MANIFEST_TEST, RELEASE_TASK_TEST, RUNNER_TEST)


def load_selector() -> Selector:
    runner = Path(__file__).with_name("run.py")
    spec = importlib.util.spec_from_file_location("python_test_runner", runner)
    if spec is None or spec.loader is None:
        raise ImportError(runner.name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("Selector", module.select_tests)


select_tests = load_selector()


def update(*paths: str) -> Context:
    changes = [{"path": path, "status": "modified", "old_path": None} for path in paths]
    return {"range_available": True, "files_truncated": False, "omitted_files": 0, "changed_files": changes}


def push(*updates: Context) -> Context:
    return {"execution_point": "pre-push", "push": {"updates": list(updates)}}


@final
class SelectionTests(unittest.TestCase):
    def assert_selection(self, context: Context, *expected: str, reason: str | None = None) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for path in (*ALL_TESTS, "actions/example/node_modules/dependency/test_example.py"):
                test = root / path
                test.parent.mkdir(parents=True, exist_ok=True)
                test.touch()
            self.assertEqual(select_tests(root, context), (sorted(map(Path, expected)), reason))

    def test_one_rule_selects_only_its_tests(self) -> None:
        self.assert_selection(push(update("rules/checks/example/check.py")), RULE_TEST)

    def test_cross_readers_select_their_own_suite(self) -> None:
        self.assert_selection(push(update("actions/example/nested/action.yml")), ACTION_TEST, MANIFEST_TEST)
        self.assert_selection(push(update("mise-tasks/release/release")), RELEASE_TASK_TEST)

    def test_all_reference_updates_contribute_without_duplicate_tests(self) -> None:
        self.assert_selection(
            push(
                update("adapters/example/adapter.py", ".github/scripts/helper.py"),
                update("actions/example/lib/action.py", "adapters/example/config.toml"),
            ),
            ADAPTER_TEST,
            ACTION_TEST,
            MANIFEST_TEST,
            RELEASE_TASK_TEST,
        )

    def test_renamed_and_deleted_paths_select_affected_suites(self) -> None:
        renamed = update()
        renamed["changed_files"] = [{"path": "docs/manifest-example.yml", "status": "renamed", "old_path": "actions/example/action.yml"}]
        deleted = update()
        deleted["changed_files"] = [{"path": "rules/checks/example/removed.py", "status": "deleted", "old_path": None}]
        moved = update()
        moved["changed_files"] = [
            {"path": "adapters/example/moved.py", "status": "renamed", "old_path": "rules/checks/other/moved.py"},
        ]
        self.assert_selection(push(renamed, deleted, moved), RULE_TEST, OTHER_RULE_TEST, ADAPTER_TEST, ACTION_TEST, MANIFEST_TEST)

    def test_unclaimed_and_configuration_paths_run_everything(self) -> None:
        for path in (
            "unknown.file",
            ".please/rules/checks/python-tests/run.py",
            ".please/config.toml",
            "mise.toml",
            "rulesets/python/mise.toml",
            ".ruff.toml",
            "pyrightconfig.json",
        ):
            with self.subTest(path=path):
                self.assert_selection(push(update(path)), *ALL_TESTS, reason=f"no safe selective run for {path}")

    def test_truncated_and_incomplete_lists_run_everything(self) -> None:
        truncated = update()
        truncated["files_truncated"] = True
        omitted = update()
        omitted["omitted_files"] = 1
        missing = update()
        del missing["changed_files"]
        for incomplete in (truncated, omitted, missing):
            with self.subTest(incomplete=incomplete):
                self.assert_selection(
                    push(update("rules/checks/example/check.py"), incomplete), *ALL_TESTS, reason="a changed-file list is incomplete"
                )

    def test_unavailable_range_runs_everything(self) -> None:
        unavailable = update()
        unavailable["range_available"] = False
        self.assert_selection(push(unavailable), *ALL_TESTS, reason="a push range is unavailable")

    def test_documentation_only_and_empty_diffs_select_no_tests(self) -> None:
        self.assert_selection(push(update("docs/example.json", "README.md", "rulesets/python/ruleset.toml", "docs/rationale/example.yaml")))
        self.assert_selection(push(update()))

    def test_check_and_missing_push_information_run_everything(self) -> None:
        self.assert_selection({"execution_point": "check"}, *ALL_TESTS, reason="execution point is check")
        self.assert_selection({"execution_point": "pre-push"}, *ALL_TESTS, reason="push updates are unavailable")
        self.assert_selection({}, *ALL_TESTS, reason="execution point is unavailable")


if __name__ == "__main__":
    _ = unittest.main()
