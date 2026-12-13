"""Mise task detection in local Rules, the test task and technical failures."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import final, override

ENVIRONMENT = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
SCRIPT = Path(__file__).resolve().parent / "check.py"


@final
class RuleCommandsTests(unittest.TestCase):
    repo: Path = Path()

    @override
    def setUp(self) -> None:
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="rule-commands-tests-")))

    def add_rule(self, command: str, root: str = ".please/checks") -> Path:
        name = "tests"
        directory = self.repo / root / name
        directory.mkdir(parents=True, exist_ok=True)
        _ = (directory / "rule.toml").write_text(f'id = "{name}"\n\n[check]\ncommand = {json.dumps(command)}\n')
        return directory

    def run_rule(self, expected: int, point: str = "check") -> subprocess.CompletedProcess[str]:
        context = self.repo / "context.json"
        _ = context.write_text(json.dumps({"execution_point": point}))
        result = subprocess.run(
            [sys.executable, str(SCRIPT), str(context)], cwd=self.repo, env=ENVIRONMENT, capture_output=True, text=True, check=False
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def test_mise_task_commands_fail(self) -> None:
        for command in ("mise run test", "mise r lint", 'sh -c "mise run build"', "mise tasks run x", "mise -q run x"):
            with self.subTest(command=command):
                _ = self.add_rule(command)
                self.assertIn("runs a mise task", self.run_rule(1).stdout)

    def test_direct_commands_pass(self) -> None:
        for command in ("mise exec -- cargo test", "cargo test", "python3 -m unittest", "mise run-parallel", "mise tasks ls"):
            with self.subTest(command=command):
                _ = self.add_rule(command)
                _ = self.run_rule(0)

    def test_script_named_in_the_command_is_scanned(self) -> None:
        directory = self.add_rule("sh @rule/run.sh")
        _ = (directory / "run.sh").write_text("#!/bin/sh\nmise run test\n")
        _ = (directory / "other.sh").write_text("mise run unrelated\n")
        self.assertIn("run.sh runs a mise task", self.run_rule(1).stdout)
        _ = (directory / "run.sh").write_text("#!/bin/sh\ncargo test\n")
        _ = self.run_rule(0)

    def test_catalog_shaped_rules_are_checked(self) -> None:
        for root in (".please/rules/checks", ".please/rules/reviews"):
            with self.subTest(root=root):
                _ = self.add_rule("cargo test", root)
                _ = self.run_rule(0)
                _ = self.add_rule("mise run test", root)
                self.assertIn(f"{root}/tests/rule.toml runs a mise task", self.run_rule(1).stdout)
                _ = self.add_rule("cargo test", root)

    def test_mixed_local_layouts_fail_even_with_valid_commands(self) -> None:
        _ = self.add_rule("cargo test")
        _ = self.add_rule("cargo test", ".please/rules/reviews")
        self.assertIn(
            "mixed local layouts: .please/checks/tests/rule.toml and .please/rules/reviews/tests/rule.toml",
            self.run_rule(1).stdout,
        )

    def test_test_task_fails_but_other_names_pass(self) -> None:
        _ = (self.repo / "mise.toml").write_text('[tasks.test-ui]\nrun = "x"\n[tasks.lint]\nrun = "y"\n')
        _ = self.run_rule(0)
        _ = (self.repo / "mise.toml").write_text('[tasks.test]\nrun = "x"\n')
        self.assertIn("defines a test task", self.run_rule(1).stdout)
        _ = (self.repo / "mise.toml").write_text('[tasks]\ntest = "x"\n')
        _ = self.run_rule(1)

    def test_repository_without_rules_or_mise_toml_passes(self) -> None:
        for point in ("pre-commit", "check"):
            with self.subTest(point=point):
                _ = self.run_rule(0, point)

    def test_invalid_files_are_errors(self) -> None:
        _ = (self.repo / "mise.toml").write_text("[tasks\n")
        _ = self.run_rule(2)
        (self.repo / "mise.toml").unlink()
        directory = self.add_rule("cargo test")
        _ = (directory / "rule.toml").write_bytes(b"\xff\xfe")
        _ = self.run_rule(2)
        _ = (directory / "rule.toml").write_text("id = [")
        _ = self.run_rule(2)

    def test_unsupported_point_is_an_error(self) -> None:
        _ = self.run_rule(2, "pre-push")


if __name__ == "__main__":
    _ = unittest.main()
