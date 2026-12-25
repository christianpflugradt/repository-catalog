"""Offline behavior checks for source selection, test recognition, exceptions and jscpd reports."""

import importlib.util
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    import re
    from collections.abc import Callable
    from importlib.abc import Loader
    from importlib.machinery import ModuleSpec

SCRIPT = Path(__file__).with_name("check.py").resolve()
EXCEPTIONS = ".please/duplication-exceptions.txt"
CODE = "value = 1\n" * 10
ARGUMENTS = "--format python --min-tokens 75 --min-lines 5 --max-size 64mb --no-gitignore --reporters json --output report --silent ."


def report(sources: int, locations: tuple[str, str] | None) -> str:
    duplicates = []
    if locations:
        first, second = locations
        duplicates = [
            {
                "tokens": 75,
                "firstFile": {"name": first, "startLoc": {"line": 1}},
                "secondFile": {"name": second, "startLoc": {"line": 9}},
            }
        ]
    return json.dumps({"statistics": {"total": {"sources": sources}}, "duplicates": duplicates})


def run_check(
    files: dict[str, str], analyzed: int | None = None, locations: tuple[str, str] | None = None, expected: str = "0.py 1.py"
) -> subprocess.CompletedProcess[str]:
    with TemporaryDirectory() as work:
        repo = Path(work)
        _ = subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        for name, contents in files.items():
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            _ = path.write_text(contents, encoding="utf-8")
        _ = subprocess.run(["git", "add", "--force", "."], cwd=repo, check=True)
        tools = repo / "bin"
        tools.mkdir()
        for tool in ("git", "mkdir"):
            (tools / tool).symlink_to(cast("str", shutil.which(tool)))
        if analyzed is not None:
            jscpd = tools / "jscpd"
            _ = jscpd.write_text(
                f"""#!/bin/sh
[ "$*" = "{ARGUMENTS}" ] || exit 5
list=$(for name in *; do printf '%s ' "$name"; done)
[ "$list" = "{expected} " ] || exit 5
mkdir report
printf '%s\\n' '{report(analyzed, locations)}' > report/jscpd-report.json
""",
                encoding="utf-8",
            )
            jscpd.chmod(0o755)
        return subprocess.run(
            [sys.executable, str(SCRIPT)], cwd=repo, env={"PATH": str(tools)}, capture_output=True, text=True, check=False
        )


class DuplicateSourceTest(unittest.TestCase):
    def test_duplicates_between_files_include_hidden_paths(self) -> None:
        result = run_check({".github/scripts/with, comma.py": CODE, "visible.py": CODE}, 2, ("0.py", "1.py"))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("'.github/scripts/with, comma.py':1", result.stdout)
        self.assertIn("'visible.py':9", result.stdout)

    def test_duplicate_within_one_file(self) -> None:
        result = run_check({"a.py": CODE, "b.py": CODE}, 2, ("0.py", "0.py"))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("'a.py':1, 'a.py':9", result.stdout)

    def test_below_threshold_and_short_sources_pass(self) -> None:
        self.assertEqual(run_check({"a.py": "a = 1\n", "b.py": "b = 2\n"}, 2).returncode, 0)
        self.assertEqual(run_check({"a.py": "a = 1\n", "b.py": "b = 2\n"}, 0).returncode, 0)

    def test_more_analyzed_sources_than_passed_is_an_error(self) -> None:
        result = run_check({"a.py": CODE, "b.py": CODE}, 3)
        self.assertEqual(result.returncode, 2)
        self.assertIn("analyzed more files than were passed", result.stderr)

    def test_repositories_without_supported_source_pass(self) -> None:
        self.assertEqual(run_check({}).returncode, 0)
        self.assertEqual(run_check({"one.md": CODE, "two.md": CODE}).returncode, 0)

    def test_tests_are_left_out(self) -> None:
        tests = {
            "src/test/kotlin/FooTest.py": CODE,
            "tests/helper.py": CODE,
            "pkg/test_values.py": CODE,
            "pkg/values_test.py": CODE,
            "pkg/conftest.py": CODE,
            "pkg/values.spec.py": CODE,
            "Tests/ValueTests.py": CODE,
            "renderer/test-support/fixtures.py": CODE,
            "pkg/test_support/builders.py": CODE,
        }
        self.assertEqual(run_check(tests).returncode, 0)
        result = run_check({**tests, "a.py": CODE, "b.py": CODE}, 2, ("0.py", "1.py"))
        self.assertEqual(result.returncode, 1, result.stderr)

    def test_rust_test_modules_are_blanked_with_line_numbers_kept(self) -> None:
        spec = cast("ModuleSpec", importlib.util.spec_from_file_location("duplicate_source_check", SCRIPT))
        check = importlib.util.module_from_spec(spec)
        cast("Loader", spec.loader).exec_module(check)
        blank = cast("Callable[[str], str]", check.without_rust_test_modules)
        source = (
            "fn run() -> char { '}' }\n"
            "#[cfg(test)]\n"
            "#[allow(clippy::unwrap_used)]\n"
            "mod tests {\n"
            '    const TEXT: &str = "}{";\n'
            "    // } comment\n"
            "    fn helper() { let _ = '{'; }\n"
            "}\n"
            "fn after() {}\n"
        )
        expected = "fn run() -> char { '}' }\n" + "\n" * 6 + "\nfn after() {}\n"
        self.assertEqual(blank(source), expected)
        self.assertEqual(blank("#[cfg(test)]\nmod tests {\n fn x() {\n"), "#[cfg(test)]\nmod tests {\n fn x() {\n")
        self.assertEqual(blank("fn plain() {}\n"), "fn plain() {}\n")

    def test_kotlin_imports_are_blanked_with_line_numbers_kept(self) -> None:
        spec = cast("ModuleSpec", importlib.util.spec_from_file_location("duplicate_source_check", SCRIPT))
        check = importlib.util.module_from_spec(spec)
        cast("Loader", spec.loader).exec_module(check)
        pattern = cast("re.Pattern[str]", check.KOTLIN_IMPORT)
        source = "package a\nimport a.B\nimport a.C as D\nfun imports() = 1\n"
        self.assertEqual(pattern.sub("", source), "package a\n\n\nfun imports() = 1\n")

    def test_excepted_sources_pass(self) -> None:
        files = {
            "fixtures/one.py": CODE,
            "fixtures/two.py": CODE,
            "example.py": CODE,
            EXCEPTIONS: "# Independent fixtures\nfixtures/\n# Deliberate example\nexample.py\n",
        }
        self.assertEqual(run_check(files).returncode, 0)

    def test_stale_exception_fails(self) -> None:
        result = run_check({EXCEPTIONS: "# Old fixture\ndeleted.py\n"})
        self.assertEqual(result.returncode, 1)
        self.assertIn("matches no tracked source", result.stdout)

    def test_invalid_exceptions_are_errors(self) -> None:
        for entry in ("fixtures", "fixtures/*.py", "../example.py"):
            with self.subTest(entry=entry):
                result = run_check({"fixtures/example.py": CODE, EXCEPTIONS: f"# A fixture\n{entry}\n"})
                self.assertEqual(result.returncode, 2)
                self.assertIn(EXCEPTIONS, result.stderr)

    def test_missing_jscpd_exits_with_error(self) -> None:
        result = run_check({"a.py": CODE})
        self.assertEqual(result.returncode, 2)
        self.assertIn("jscpd is missing", result.stderr)

    def test_failing_jscpd_exits_with_error(self) -> None:
        result = run_check({"a.py": CODE, "b.py": CODE}, 2, expected="wrong")
        self.assertEqual(result.returncode, 2)
        self.assertIn("could not analyze", result.stderr)


if __name__ == "__main__":
    _ = unittest.main()
