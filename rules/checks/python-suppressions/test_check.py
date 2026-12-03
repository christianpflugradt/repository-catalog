"""Exercise the suppression scan offline."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("check.py").resolve()
SOURCE = '"""The text noqa and # ast-grep-ignore belong to a string."""\n'


class PythonSuppressionsTests(unittest.TestCase):
    def run_check(self, files: dict[str, str]) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            _ = subprocess.run(["git", "init", "-q", str(repo)], check=True)
            for name, contents in files.items():
                path = repo / name
                path.parent.mkdir(parents=True, exist_ok=True)
                _ = path.write_text(contents, encoding="utf-8")
            _ = subprocess.run(["git", "add", "."], cwd=repo, check=True)
            return subprocess.run([sys.executable, str(SCRIPT)], cwd=repo, capture_output=True, text=True, check=False)

    def test_clean_source_and_suppression_text_in_a_string_pass(self) -> None:
        result = self.run_check({"script.py": SOURCE})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_inline_suppressions_fail(self) -> None:
        for suppression in (
            "noqa: D100",
            "ruff: noqa",
            "type: ignore",
            "pyright: ignore",
            "fmt: off",
            "fmt: skip",
            "pylint: disable=all",
            "ast-grep-ignore",
            "ast-grep-ignore: python-skipped-tests",
        ):
            with self.subTest(suppression=suppression):
                result = self.run_check({"script.py": f"{SOURCE}# {suppression}\n"})
                self.assertIn("script.py:2: inline suppression", result.stdout)
                self.assertEqual(result.returncode, 1)

    def test_sources_in_subdirectories_and_hidden_directories_are_scanned(self) -> None:
        for name in ("src/script.py", ".github/scripts/script.py"):
            with self.subTest(name=name):
                result = self.run_check({name: f"{SOURCE}x = 1  # noqa\n"})
                self.assertEqual(result.returncode, 1)

    def test_missing_python_fails(self) -> None:
        self.assertEqual(self.run_check({"notes.txt": "# noqa\n"}).returncode, 1)

    def test_unreadable_source_is_an_error(self) -> None:
        self.assertEqual(self.run_check({"script.py": "def broken(:\n"}).returncode, 2)


if __name__ == "__main__":
    _ = unittest.main()
