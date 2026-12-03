"""Offline tests for the Python test source Rule."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import cast

SCRIPT = Path(__file__).with_name("check.py").resolve()
EXCEPTIONS = ".please/exceptions/python-tests-without-assertions.txt"
FINDING = "def test_example(): pass\n"


def run_check(files: dict[str, str], *, tools: str = "normal", patterns: str | None = None) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as temporary:
        repo = Path(temporary)
        _ = subprocess.run(["git", "init", "-q", str(repo)], check=True)
        for name, contents in files.items():
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            _ = path.write_text(contents, encoding="utf-8")
        _ = subprocess.run(["git", "add", "."], cwd=repo, check=True)
        env = None
        if tools != "normal":
            executables = repo / "bin"
            executables.mkdir()
            (executables / "git").symlink_to(cast("str", shutil.which("git")))
            if tools == "incomplete":
                scanner = executables / "ast-grep"
                _ = scanner.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                scanner.chmod(0o755)
            env = {"PATH": str(executables)}
        script = SCRIPT
        if patterns is not None:
            script = repo / "check.py"
            _ = shutil.copyfile(SCRIPT, script)
            _ = script.with_name("ast-grep.yml").write_text(patterns, encoding="utf-8")
        return subprocess.run([sys.executable, str(script)], cwd=repo, env=env, capture_output=True, text=True, check=False)


class PythonPlaceholderTests(unittest.TestCase):
    def test_placeholders_fail(self) -> None:
        for statement in ("pass", "...", "assert True", 'assert (True), "placeholder"'):
            with self.subTest(statement=statement):
                result = run_check({".github/scripts/test_example.py": f"async def test_example():\n    # TODO\n    {statement}\n"})
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(".github/scripts/test_example.py:1: placeholder test: test_example", result.stdout)

    def test_unittest_tautology_fails(self) -> None:
        result = run_check(
            {"example_test.py": 'class Example(unittest.TestCase):\n    def test_example(self): self.assertTrue(True, "why")\n'}
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("example_test.py:2: placeholder test: test_example", result.stdout)

    def test_helpers_smoke_tests_and_ordinary_functions_pass(self) -> None:
        snippet = """\
class Counts(Protocol):
    def test_count(self): ...

class Example(unittest.TestCase):
    def test_through_helper(self):
        self.verdict()

    def test_with_real_assertion(self):
        self.assertTrue(True)
        self.assertEqual(run(), 0)

def test_accepts_valid_input():
    validate()

def test_real_assertion():
    assert run() == 0, True
"""
        result = run_check({"test_example.py": snippet, "__init__.py": "", "production.py": "def test_helper(): pass\n"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_exception_requires_a_tracked_match_and_reason(self) -> None:
        result = run_check({"test_example.py": FINDING, EXCEPTIONS: "# header\ntest_example.py::test_example  # reason\n"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for entry in ("test_example.py::test_example", "test_*.py::test_example  # reason", "test_example.py::test_other  # reason"):
            with self.subTest(entry=entry):
                result = run_check({"test_example.py": FINDING, EXCEPTIONS: entry + "\n"})
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(EXCEPTIONS, result.stdout)

    def test_scan_failures_are_errors(self) -> None:
        for tools in ("missing", "incomplete"):
            with self.subTest(tools=tools):
                result = run_check({"test_example.py": FINDING}, tools=tools)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(run_check({"test_example.py": FINDING}, patterns="[invalid").returncode, 2)
        result = run_check({"test_example.py": "def test_broken( :\n    pass\n"})
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("cannot parse", result.stderr)

    def test_only_empty_python_files_pass_but_no_python_fails(self) -> None:
        self.assertEqual(run_check({"__init__.py": ""}).returncode, 0)
        self.assertEqual(run_check({"README.md": ""}).returncode, 1)


if __name__ == "__main__":
    _ = unittest.main()
