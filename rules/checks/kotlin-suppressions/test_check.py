"""Exercise the suppression scan offline."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("check.py").resolve()
SOURCE = 'val text = "@Suppress ktlint-disable ast-grep-ignore // @SuppressWarnings"\n// A comment may mention @Suppress.\n'


class KotlinSuppressionsTests(unittest.TestCase):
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

    def test_clean_source_and_suppression_text_in_strings_and_comments_pass(self) -> None:
        raw = 'val raw = """\n@Suppress("x")\n"""\nval quote = \'"\'\n'
        result = self.run_check({"Main.kt": SOURCE + raw})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_inline_suppressions_fail(self) -> None:
        for suppression in (
            '@Suppress("UNUSED_PARAMETER") val a = 1',
            '@file:Suppress("ktlint:standard:function-naming")',
            '@SuppressWarnings("all") val a = 1',
            '@kotlin.Suppress("x") val a = 1',
            "val a = 1 // ktlint-disable no-wildcard-imports",
            "val a = 1 /* ktlint:disable */",
            "// ast-grep-ignore: kotlin-skipped-tests",
            "/* ast-grep-ignore */ val a = 1",
        ):
            with self.subTest(suppression=suppression):
                result = self.run_check({"Main.kt": f"{SOURCE}{suppression}\n"})
                self.assertIn("Main.kt:3: inline suppression", result.stdout)
                self.assertEqual(result.returncode, 1)

    def test_scripts_and_sources_in_subdirectories_are_scanned(self) -> None:
        for name in ("src/main/kotlin/Main.kt", "build.gradle.kts"):
            with self.subTest(name=name):
                result = self.run_check({"Main.kt": SOURCE, name: '@Suppress("x") val a = 1\n'})
                self.assertEqual(result.returncode, 1)

    def test_missing_kotlin_fails(self) -> None:
        self.assertEqual(self.run_check({"notes.txt": "@Suppress\n"}).returncode, 1)
        self.assertEqual(self.run_check({"build.gradle.kts": ""}).returncode, 1)

    def test_unreadable_source_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            _ = subprocess.run(["git", "init", "-q", str(repo)], check=True)
            _ = (repo / "Main.kt").write_bytes(b"\xff\xfe")
            _ = subprocess.run(["git", "add", "."], cwd=repo, check=True)
            result = subprocess.run([sys.executable, str(SCRIPT)], cwd=repo, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    _ = unittest.main()
