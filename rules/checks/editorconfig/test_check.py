"""Baseline detection, snapshots and technical failures of the editorconfig check."""

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Protocol, cast


def write_context(directory: str, point: str, **fields: object) -> str:
    path = Path(directory) / f"context-{point}.json"
    _ = path.write_text(json.dumps({"execution_point": point, **fields}))
    return str(path)


class Editorconfig(Protocol):
    def violations(self, text: str) -> list[str]: ...


def load_module(name: str, path: Path) -> object:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "rules/checks/editorconfig/check.py"
mod = cast("Editorconfig", load_module("editorconfig", SCRIPT))

BASELINE = (ROOT / ".editorconfig").read_text()


class BaselineTests(unittest.TestCase):
    def test_repository_file_and_extensions_pass(self) -> None:
        self.assertEqual(mod.violations(BASELINE), [])
        extended = BASELINE.replace("[*]\n", "[*]\nmax_line_length = 140\n") + "\n[*.{rs,py}]\nindent_size = 4\n"
        self.assertEqual(mod.violations(extended), [])

    def test_case_comments_and_spacing_are_tolerated(self) -> None:
        text = (
            "; c\nROOT=True\n[*]\nCharset = UTF-8\nend_of_line=lf\ninsert_final_newline = true\n"
            "trim_trailing_whitespace = true\nindent_style = space\nindent_size = 2\n"
            "[*.md]\ntrim_trailing_whitespace = false\n[Makefile]\nindent_style = tab\n"
        )
        self.assertEqual(mod.violations(text), [])

    def test_deviations_are_reported(self) -> None:
        cases: dict[str, int] = {
            "root = true\n": 3,
            BASELINE.replace("root = true", "root = false"): 1,
            BASELINE.replace("indent_size = 2", "indent_size = 4"): 1,
            BASELINE.replace("indent_size = 2\n", ""): 1,
            BASELINE.replace("[*.md]", "[*.txt]"): 1,
            BASELINE.replace("indent_style = tab", "indent_style = space"): 1,
        }
        for text, count in cases.items():
            with self.subTest(text=text):
                self.assertEqual(len(mod.violations(text)), count)


class CommandTests(unittest.TestCase):
    def run_check(self, point: str, content: str | None) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory(prefix="editorconfig-") as temporary:
            repo = Path(temporary)
            for args in (
                ["init", "--quiet"],
                ["config", "user.name", "T"],
                ["config", "user.email", "t@example.invalid"],
                ["config", "commit.gpgsign", "false"],
            ):
                _ = subprocess.run(["git", *args], cwd=repo, check=True)
            if content is not None:
                _ = (repo / ".editorconfig").write_text(content)
            _ = subprocess.run(["git", "add", "."], cwd=repo, check=True)
            _ = subprocess.run(["git", "commit", "--quiet", "--allow-empty", "-m", "test: record"], cwd=repo, check=True)
            context = write_context(temporary, point)
            return subprocess.run([sys.executable, "-B", str(SCRIPT), context], cwd=repo, capture_output=True, text=True, check=False)

    def test_verdicts(self) -> None:
        self.assertEqual(self.run_check("pre-commit", BASELINE).returncode, 0)
        self.assertEqual(self.run_check("check", BASELINE).returncode, 0)
        self.assertEqual(self.run_check("pre-push", BASELINE).returncode, 0)
        missing = self.run_check("check", None)
        self.assertEqual(missing.returncode, 1)
        self.assertIn("missing", missing.stdout)
        self.assertEqual(self.run_check("pre-push", "root = true\n").returncode, 1)

    def test_unsupported_point_is_error(self) -> None:
        result = self.run_check("commit-msg", BASELINE)
        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    _ = unittest.main()
