"""Exercise the stack verification offline with a stubbed Gradle wrapper."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("check.py").resolve()
BUILD = 'plugins { kotlin("jvm") version "2.4.21" }\ntasks.configureEach { compilerOptions { allWarningsAsErrors.set(true) } }\n'
STUB = (
    '#!/bin/sh\ncase "$*" in *" tasks --all") ;; *) exit 2 ;; esac\n'
    "test ! -e queried || exit 3\ntouch queried\n"
    "echo 'Verification tasks\nktlintCheck - Runs the Kotlin linter\napp:detektMain\napp:detektTest'\n"
)
BROKEN = STUB + "echo 'JAVA_HOME is not set' >&2\nexit 1\n"


def project(prefix: str = "", build: str = BUILD, wrapper: str = STUB) -> dict[str, str]:
    return {
        f"{prefix}Main.kt": "fun main() = Unit\n",
        f"{prefix}build.gradle.kts": build,
        f"{prefix}gradlew": wrapper,
        f"{prefix}gradle/wrapper/gradle-wrapper.properties": "",
    }


class KotlinStackTests(unittest.TestCase):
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

    def test_subproject_of_a_tracked_parent_build_is_not_a_root(self) -> None:
        files = {**project(build=""), "settings.gradle.kts": 'include("app")\n', "app/build.gradle.kts": BUILD, "app/Main.kt": ""}
        result = self.run_check(files)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_missing_kotlin_and_build_fail(self) -> None:
        self.assert_fails({"notes.txt": ""}, "No tracked Kotlin sources")
        self.assert_fails({"Main.kt": ""}, "No Gradle build with Kotlin DSL")

    def test_other_build_tools_fail(self) -> None:
        for name in ("pom.xml", "build.gradle", "settings.gradle", "app/pom.xml"):
            with self.subTest(name=name):
                self.assert_fails({**project(), name: ""}, f"{name}: use Gradle with Kotlin DSL")

    def test_missing_wrapper_files_fail(self) -> None:
        for name in ("gradlew", "gradle/wrapper/gradle-wrapper.properties"):
            with self.subTest(name=name):
                files = project()
                del files[name]
                self.assert_fails(files, f"{name}: track the Gradle wrapper")

    def test_kotlin_plugin_and_warnings_as_errors_are_required(self) -> None:
        self.assert_fails(project(build="allWarningsAsErrors = true\n"), 'apply kotlin("jvm")')
        self.assert_fails(project(build='kotlin("jvm")\n'), "set allWarningsAsErrors")
        self.assert_fails(project(build='kotlin("jvm")\nallWarningsAsErrors.set(false)\n'), "set allWarningsAsErrors")
        self.assert_fails(project(build=f"// {BUILD}"), 'apply kotlin("jvm")')
        self.assert_fails(project(build='val text = "kotlin"\n/* kotlin("jvm") allWarningsAsErrors = true */\n'), 'apply kotlin("jvm")')

    def test_missing_task_fails(self) -> None:
        for task in ("ktlintCheck", "detektMain", "detektTest"):
            with self.subTest(task=task):
                result = self.run_check(project(wrapper=STUB.replace(task, f"{task}Extra")))
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertEqual(result.stdout.strip(), f"FAIL: build.gradle.kts: the task {task} is missing")

    def test_unusable_gradle_is_an_error(self) -> None:
        result = self.run_check(project(wrapper=BROKEN))
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("ERROR: could not verify the Kotlin stack", result.stderr)

    def test_tracked_but_missing_wrapper_file_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            _ = subprocess.run(["git", "init", "-q", str(repo)], check=True)
            for name, contents in project().items():
                path = repo / name
                path.parent.mkdir(parents=True, exist_ok=True)
                _ = path.write_text(contents, encoding="utf-8")
            _ = subprocess.run(["git", "add", "."], cwd=repo, check=True)
            (repo / "gradlew").unlink()
            result = subprocess.run([sys.executable, str(SCRIPT)], cwd=repo, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    _ = unittest.main()
