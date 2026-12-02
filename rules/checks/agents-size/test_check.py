"""Approximate token counting, limits, snapshots and technical failures."""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Protocol, cast, final, override


def write_context(directory: str, point: str, **fields: object) -> str:
    path = Path(directory) / f"context-{point}.json"
    _ = path.write_text(json.dumps({"execution_point": point, **fields}))
    return str(path)


class AgentsSize(Protocol):
    def count_tokens(self, text: str) -> int: ...

    def parse_limit(self, value: str | None) -> int: ...


def load_module(name: str, path: Path) -> object:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ENVIRONMENT = {
    **{k: v for k, v in os.environ.items() if not k.startswith("PLEASE_")},
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "PYTHONDONTWRITEBYTECODE": "1",
}
ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "rules/checks/agents-size/check.py"
mod = cast("AgentsSize", load_module("agents_size", SCRIPT))


class CountTests(unittest.TestCase):
    def test_words_and_punctuation_count_separately(self) -> None:
        self.assertEqual(mod.count_tokens("Use `x.y` now."), 8)
        self.assertEqual(mod.count_tokens("# Title\n\n- a, b\n"), 6)
        self.assertEqual(mod.count_tokens("  \n\t"), 0)
        self.assertEqual(mod.count_tokens("Grüße — fine"), 3)

    def test_limit_must_be_a_positive_integer(self) -> None:
        self.assertEqual(mod.parse_limit("1500"), 1500)
        for value in (None, "", "0", "-1", "1.5", "12 ", "abc"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                _ = mod.parse_limit(value)


@final
class RuleTests(unittest.TestCase):
    repo: Path = Path()

    @override
    def setUp(self) -> None:
        temp = self.enterContext(tempfile.TemporaryDirectory(prefix="agents-size-tests-"))
        self.repo = Path(temp)
        _ = self.git("init", "--quiet", "--initial-branch=main")
        _ = (self.repo / "README").write_text("Consumer\n")
        self.commit()

    def git(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false", *args],
            cwd=self.repo,
            env=ENVIRONMENT,
            capture_output=True,
            text=True,
            check=True,
        )

    def commit(self) -> None:
        _ = self.git("add", ".")
        _ = self.git("commit", "--quiet", "-m", "test: record")

    def run_rule(self, point: str = "check", expected: int = 0, limit: str | None = "5") -> subprocess.CompletedProcess[str]:
        arguments = [write_context(str(self.repo), point)]
        if limit is not None:
            arguments.append(limit)
        result = subprocess.run(
            [sys.executable, str(SCRIPT), *arguments], cwd=self.repo, env=ENVIRONMENT, capture_output=True, text=True, check=False
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def test_limit_boundary_at_every_assigned_point(self) -> None:
        _ = (self.repo / "AGENTS.md").write_text("one two three four five\n")
        self.commit()
        for point in ("pre-commit", "check", "pre-push"):
            with self.subTest(point=point):
                self.assertIn("5 approximate tokens (limit 5)", self.run_rule(point).stdout)
                self.assertIn("(limit 4)", self.run_rule(point, 1, "4").stdout)

    def test_absent_file_passes_without_limit_evidence(self) -> None:
        for point in ("pre-commit", "check", "pre-push"):
            with self.subTest(point=point):
                self.assertIn("absent", self.run_rule(point).stdout)

    def test_snapshot_follows_the_execution_point(self) -> None:
        _ = (self.repo / "AGENTS.md").write_text("one two\n")
        self.commit()
        _ = (self.repo / "AGENTS.md").write_text("one two three four five six seven\n")
        _ = self.run_rule("pre-push")
        _ = self.run_rule("check", 1)
        _ = self.run_rule("pre-commit", 1)
        _ = (self.repo / "AGENTS.md").write_text("one\n")
        _ = self.git("add", ".")
        _ = self.run_rule("pre-commit")

    def test_file_added_only_in_worktree_is_absent_at_head(self) -> None:
        _ = (self.repo / "AGENTS.md").write_text("one two three four five six seven\n")
        self.assertIn("absent", self.run_rule("pre-push").stdout)
        _ = self.run_rule("check", 1)

    def test_technical_failures_are_errors(self) -> None:
        _ = (self.repo / "AGENTS.md").write_bytes(b"\xff\xfe")
        for limit in (None, "0", "many"):
            with self.subTest(limit=limit):
                _ = self.run_rule(limit=limit, expected=2)
        _ = self.run_rule(expected=2)
        (self.repo / "AGENTS.md").unlink()
        (self.repo / "AGENTS.md").symlink_to("README")
        _ = self.run_rule(expected=2)

    def test_custom_points_are_unsupported(self) -> None:
        _ = self.run_rule("release", 2)


if __name__ == "__main__":
    _ = unittest.main()
