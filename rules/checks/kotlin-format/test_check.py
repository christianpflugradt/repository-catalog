"""Exercise the ktlint run and its configuration checks offline with a stubbed Gradle wrapper."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("check.py").resolve()
EDITORCONFIG = "root = true\n\n[*.{kt,kts}]\nktlint_code_style = intellij_idea\n"
CLEAN = "#!/bin/sh\nexit 0\n"
VIOLATIONS = "#!/bin/sh\necho 'KtLint found code style violations. Please see the following reports:'\nexit 1\n"
BROKEN = "#!/bin/sh\necho 'JAVA_HOME is not set' >&2\nexit 1\n"
NO_SOURCE = "#!/bin/sh\necho '> Task :ktlintMainSourceSetCheck NO-SOURCE'\necho '> Task :app:ktlintTestSourceSetCheck SKIPPED'\nexit 0\n"


def project(prefix: str = "", wrapper: str = CLEAN, editorconfig: str = EDITORCONFIG) -> dict[str, str]:
    return {
        f"{prefix}src/main/kotlin/Main.kt": "fun main() = Unit\n",
        f"{prefix}build.gradle.kts": "// The build.\n",
        f"{prefix}gradlew": wrapper,
        ".editorconfig": editorconfig,
    }


class KotlinFormatTests(unittest.TestCase):
    def run_check(self, files: dict[str, str]) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            _ = subprocess.run(["git", "init", "-q", str(repo)], check=True)
            for name, contents in files.items():
                path = repo / name
                path.parent.mkdir(parents=True, exist_ok=True)
                _ = path.write_text(contents, encoding="utf-8")
                if path.name == "gradlew":
                    path.chmod(0o755)
            _ = subprocess.run(["git", "add", "."], cwd=repo, check=True)
            return subprocess.run([sys.executable, str(SCRIPT)], cwd=repo, capture_output=True, text=True, check=False)

    def assert_fails(self, files: dict[str, str], message: str) -> None:
        result = self.run_check(files)
        self.assertIn(message, result.stdout + result.stderr)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_valid_repository_and_subdirectory_project_pass(self) -> None:
        for prefix in ("", "app/"):
            with self.subTest(prefix=prefix):
                result = self.run_check(project(prefix))
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_missing_build_fails(self) -> None:
        self.assert_fails({"Main.kt": ""}, "No Gradle build with Kotlin DSL")

    def test_code_style_must_be_set_in_editorconfig(self) -> None:
        self.assert_fails(project(editorconfig="root = true\n"), "set ktlint_code_style explicitly")

    def test_disabled_rule_needs_a_reason_above_it(self) -> None:
        reasoned = f"{EDITORCONFIG}# The rule contradicts the code style.\nktlint_standard_class-signature = disabled\n"
        result = self.run_check(project(editorconfig=reasoned))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for config in (
            f"{EDITORCONFIG}ktlint_standard_class-signature = disabled\n",
            f"{EDITORCONFIG}ktlint_standard_class-signature = disabled # Same line.\n",
            f"{EDITORCONFIG}# Reason.\n\nktlint_standard = disabled\n",
        ):
            with self.subTest(config=config):
                self.assert_fails(project(editorconfig=config), "give the disabled rule a reason")

    def test_additional_editorconfig_in_the_build_fails(self) -> None:
        files = {**project(), "build.gradle.kts": 'ktlint { additionalEditorconfig.set(mapOf("a" to "b")) }\n'}
        self.assert_fails(files, "not in additionalEditorconfig")
        files = {**project(), "build.gradle.kts": '// additionalEditorconfig\nval text = "additionalEditorconfig"\n'}
        self.assertEqual(self.run_check(files).returncode, 0)

    def test_ktlint_findings_fail(self) -> None:
        self.assert_fails(project(wrapper=VIOLATIONS), "ktlint found code style violations")

    def test_task_without_analysed_sources_fails(self) -> None:
        files = {**project(wrapper=NO_SOURCE), "src/test/kotlin/MainTest.kt": "", "app/src/test/kotlin/Other.kt": ""}
        self.assert_fails(files, "ktlintMainSourceSetCheck analysed no sources (NO-SOURCE)")
        result = self.run_check(project(wrapper=NO_SOURCE))
        self.assertIn("ktlintMainSourceSetCheck", result.stdout)
        self.assertEqual(result.returncode, 1)
        files = {**project(wrapper="#!/bin/sh\necho '> Task :ktlintTestSourceSetCheck NO-SOURCE'\n"), "src/main/kotlin/A.kt": ""}
        self.assertEqual(self.run_check(files).returncode, 0)

    def test_unusable_gradle_is_an_error(self) -> None:
        self.assertEqual(self.run_check(project(wrapper=BROKEN)).returncode, 2)


if __name__ == "__main__":
    _ = unittest.main()
