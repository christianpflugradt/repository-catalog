"""Offline tests for the Python test source Rule."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import cast

SCRIPT = Path(__file__).with_name("check.py").resolve()
EXCEPTIONS = ".please/exceptions/python-skipped-tests.txt"
FINDING = "@pytest.mark.skip\ndef test_example(): return 42\n"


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


class PythonSkippedTestsTests(unittest.TestCase):
    def test_unconditional_decorators_fail(self) -> None:
        for decorator in (
            "pytest.mark.skip",
            'pytest.mark.skip(reason="disabled")',
            'pytest.mark.skipif(True, reason="disabled")',
            'unittest.skip("disabled")',
            'unittest.skipIf(True, "disabled")',
            'unittest.skipUnless(False, "disabled")',
        ):
            with self.subTest(decorator=decorator):
                result = run_check({".github/scripts/test_example.py": f"@{decorator}\nasync def test_example(): return 42\n"})
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(".github/scripts/test_example.py:1: unconditionally skipped test: test_example", result.stdout)

    def test_class_and_method_are_reported(self) -> None:
        snippet = """\
@unittest.skip("class")
class Example(unittest.TestCase):
    @pytest.mark.skip
    def test_example(self): return 42
"""
        result = run_check({"example_test.py": snippet})
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("unconditionally skipped test: Example", result.stdout)
        self.assertIn("unconditionally skipped test: test_example", result.stdout)

    def test_conditional_and_expected_failures_pass(self) -> None:
        snippet = """\
@pytest.mark.skipif(sys.platform != "linux", reason="Linux only")
@pytest.mark.xfail(reason="known defect")
def test_platform(): return 42

class Example(unittest.TestCase):
    @unittest.skipUnless(shutil.which("docker"), "Docker required")
    @unittest.expectedFailure
    def test_docker(self):
        if not docker_running():
            self.skipTest("Docker is not running")

def test_outer():
    @unittest.skip("irrelevant on this helper")
    def test_inner(): return 42
    test_inner()
"""
        result = run_check(
            {"test_example.py": snippet, "__init__.py": "", "helper.py": "@pytest.mark.skip\ndef test_helper(): return 42\n"}
        )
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
