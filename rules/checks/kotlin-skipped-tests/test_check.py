"""Exercise the Kotlin skipped-tests Rule with offline source fixtures."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import cast

SCRIPT = Path(__file__).with_name("check.py").resolve()
EXCEPTIONS = ".please/exceptions/kotlin-skipped-tests.txt"
SKIPPED = """
import org.junit.jupiter.api.Disabled
import org.junit.jupiter.api.Test

@Disabled("needs hardware")
@Test
fun `hardware test`() {}
"""


def run_check(files: dict[str, str], *, scanner: str = "normal") -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        repo = root / "repo"
        _ = subprocess.run(["git", "init", "-q", str(repo)], check=True)
        for name, contents in files.items():
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            _ = path.write_text(contents, encoding="utf-8")
        _ = subprocess.run(["git", "add", "."], cwd=repo, check=True)

        script = SCRIPT
        env = None
        if scanner == "invalid-config":
            script = root / "check.py"
            _ = shutil.copyfile(SCRIPT, script)
            _ = (root / "ast-grep.yml").write_text("rule: [", encoding="utf-8")
        elif scanner in ("missing", "no-matches"):
            tools = root / "bin"
            tools.mkdir()
            (tools / "git").symlink_to(cast("str", shutil.which("git")))
            if scanner == "no-matches":
                stub = tools / "ast-grep"
                _ = stub.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                stub.chmod(0o755)
            env = {"PATH": str(tools)}
        return subprocess.run([sys.executable, str(script)], cwd=repo, env=env, capture_output=True, text=True, check=False)


class KotlinSkippedTestsTests(unittest.TestCase):
    def test_junit5_reports_a_named_test_from_an_explicit_hidden_path(self) -> None:
        result = run_check({".hidden/Hardware.kt": SKIPPED})
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(".hidden/Hardware.kt:5: skipped test: `hardware test`", result.stdout)

    def test_junit4_reports_ignored_class_and_method_once_each(self) -> None:
        result = run_check(
            {
                "Old.kt": """
import org.junit.*

@Ignore
class OldTests {
    @org.junit.Ignore("fixture unavailable")
    @Test
    fun slow() {}
}
""",
            }
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout.count("skipped test:"), 2)
        self.assertIn("skipped test: OldTests", result.stdout)
        self.assertIn("skipped test: slow", result.stdout)

    def test_kotlin_test_annotation_in_a_tracked_script(self) -> None:
        result = run_check(
            {
                "script.kts": """
import kotlin.test.Ignore

@kotlin.test.Test
@Ignore
fun slow() {}
""",
            }
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("script.kts:4: skipped test: slow", result.stdout)

    def test_enabled_tests_and_unrelated_annotations_pass(self) -> None:
        result = run_check(
            {
                "Enabled.kt": """
import org.junit.jupiter.api.Disabled
import org.junit.jupiter.api.Test
import example.Ignore

// @Disabled
@Test
fun enabled() {}

@Disabled
fun helper() {}

@Ignore
class CustomClass {
    @example.Disabled
    @Test
    fun enabled() {}
}

val note = "@Ignore"
""",
            }
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_listed_exception_passes(self) -> None:
        result = run_check({"Test.kt": SKIPPED, EXCEPTIONS: "# header\nTest.kt::`hardware test`  # needs hardware\n"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_invalid_and_stale_entries_fail(self) -> None:
        for entry in ("Test.kt::`hardware test`", "*.kt::slow  # reason", "missing.kt::slow  # reason", "Test.kt::other  # reason"):
            with self.subTest(entry=entry):
                result = run_check({"Test.kt": SKIPPED, EXCEPTIONS: entry + "\n"})
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(EXCEPTIONS, result.stdout)

    def test_missing_tool_invalid_configuration_and_incomplete_scan_are_errors(self) -> None:
        for scanner, message in (
            ("missing", "FileNotFoundError"),
            ("invalid-config", "ast-grep scan failed"),
            ("no-matches", "0 file matches for 1 tracked files"),
        ):
            with self.subTest(scanner=scanner):
                result = run_check({"Test.kt": SKIPPED}, scanner=scanner)
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertIn(message, result.stderr)

    def test_unparsable_source_is_an_error(self) -> None:
        result = run_check({"Test.kt": "fun broken(???"})
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("cannot parse Test.kt", result.stderr)

    def test_repository_without_kotlin_fails(self) -> None:
        self.assertEqual(run_check({"README.md": ""}).returncode, 1)


if __name__ == "__main__":
    _ = unittest.main()
