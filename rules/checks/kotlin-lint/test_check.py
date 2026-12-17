"""Exercise the detekt run and its configuration checks offline with a stubbed Gradle wrapper."""

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

if TYPE_CHECKING:
    from . import check
else:
    import check

SCRIPT = Path(__file__).with_name("check.py").resolve()
BUILD = 'detekt {\n    buildUponDefaultConfig = true\n    allRules = true\n    config.setFrom("$projectDir/detekt.yml")\n}\n'
CONFIG = "comments:\n  # Readable code instead of comments.\n  UndocumentedPublicClass:\n    active: false\n"
BROKEN = "#!/bin/sh\necho 'JAVA_HOME is not set' >&2\nexit 1\n"
EXECUTED = "> Task :detektMain\n> Task :detektTest"
MAIN_INPUT = "src/main/kotlin/Main.kt"
TEST_INPUT = "src/test/kotlin/MainTest.kt"


def dry_run(main: str = MAIN_INPUT, test: str = TEST_INPUT) -> str:
    """Mirror the dry-run output of the detekt Gradle plugin, which 2.0.0-alpha.6 and alpha.7 print alike."""
    inputs = {"detektMain": [main, "src/main/kotlin/.gitkeep"], "detektTest": [test]}
    lines = ["Invoking detekt with dry-run."] * 2 + [f"Task: {task}" for task in inputs]
    for paths in inputs.values():
        joined = ":".join(f"$PWD/{path}" for path in paths if path)
        lines.append(
            f"Arguments: --input {joined} --classpath $PWD/build/classes/kotlin/main --config $PWD/detekt.yml"
            if joined
            else "Arguments: --config $PWD/detekt.yml"
        )
    lines.append("Ignore failures: false")
    return "\n".join(lines)


def wrapper(output: str = EXECUTED, code: int = 0, dry: str | None = None) -> str:
    return (
        '#!/bin/sh\ncase "$*" in *-Pdetekt-dry-run=true*) '
        f"printf '%s\\n' \"{dry if dry is not None else dry_run()}\"; exit 0;; esac\n"
        f"echo '{output}'\nexit {code}\n"
    )


def project(prefix: str = "", gradlew: str | None = None, build: str = BUILD, config: str = CONFIG) -> dict[str, str]:
    return {
        f"{prefix}src/main/kotlin/Main.kt": "fun main() = Unit\n",
        f"{prefix}src/test/kotlin/MainTest.kt": "class MainTest\n",
        f"{prefix}build.gradle.kts": build,
        f"{prefix}detekt.yml": config,
        f"{prefix}gradlew": gradlew or wrapper(),
    }


DOC = Path(__file__).resolve().parents[3] / "docs" / "kotlin.md"


def documented_command(rule: str) -> str:
    """Return the fenced block directly under the Rule's lint task heading."""
    pattern = rf"^### Lint task: {rule}\n\n```sh\n(.*?)\n```$"
    match = re.search(pattern, DOC.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL)
    if match is None:
        raise AssertionError(f"{DOC} documents no lint task for {rule}")
    return match.group(1)


class KotlinLintTests(unittest.TestCase):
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

    def assert_error(self, files: dict[str, str], message: str = "") -> None:
        result = self.run_check(files)
        self.assertIn(message, result.stderr)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)

    def test_valid_repository_and_subdirectory_project_pass(self) -> None:
        for prefix in ("", "app/"):
            with self.subTest(prefix=prefix):
                result = self.run_check(project(prefix))
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_missing_build_fails(self) -> None:
        self.assert_fails({"Main.kt": ""}, "No Gradle build with Kotlin DSL")

    def test_detekt_configuration_is_required_and_unique(self) -> None:
        files = project()
        del files["detekt.yml"]
        self.assert_fails(files, "add the only detekt configuration")
        self.assert_fails({**project(), "config/detekt.yml": CONFIG}, "use only detekt.yml next to the build")
        self.assert_fails({**project(), "detekt-baseline.xml": ""}, "remove the detekt baseline")

    def test_build_settings_are_verified(self) -> None:
        self.assert_fails(project(build=BUILD.replace("allRules = true", "")), "set allRules = true")
        self.assert_fails(project(build=BUILD.replace("buildUponDefaultConfig = true", "")), "set buildUponDefaultConfig = true")
        self.assert_fails(project(build=BUILD.replace("detekt.yml", "other.yml")), "use detekt.yml as the configuration")
        self.assert_fails(project(build=f"{BUILD}detekt.ignoreFailures = true\n"), "remove ignoreFailures")
        self.assert_fails(project(build=f'{BUILD}detekt.baseline = file("baseline.xml")\n'), "remove the baseline")
        self.assert_fails(project(build=f'{BUILD}detekt.source.setFrom("src/main/kotlin")\n'), "analyse src/main and src/test")
        self.assert_fails(project(build=f'{BUILD}detekt.source.setFrom("src/test/kotlin")\n'), "analyse src/main and src/test")
        build = f'{BUILD}detekt.source.setFrom("src/main/kotlin", "src/test/kotlin")\n// ignoreFailures baseline\n'
        self.assertEqual(self.run_check(project(build=build)).returncode, 0)

    def test_exceptions_need_a_reason(self) -> None:
        for config in (
            "comments:\n  UndocumentedPublicClass:\n    active: false\n",
            "comments:\n  active: false\n",
            "comments:\n  # Reason.\n\n  active: false\n",
        ):
            with self.subTest(config=config):
                self.assert_fails(project(config=config), "give the rule that is off a reason")
        for config in ("comments:\n  active: false # Reason.\n", "# Reason.\ncomments:\n  active: false\n"):
            with self.subTest(config=config):
                self.assertEqual(self.run_check(project(config=config)).returncode, 0)

    def test_detekt_findings_fail(self) -> None:
        self.assert_fails(project(gradlew=wrapper(output="Analysis failed with 3 issues.", code=1)), "detekt found issues")

    def test_task_without_analysed_sources_fails(self) -> None:
        for task in ("detektMain", "detektTest"):
            with self.subTest(task=task):
                gradlew = wrapper(output=f"> Task :{task} NO-SOURCE")
                self.assert_fails(project(gradlew=gradlew), f"{task} analysed no sources (NO-SOURCE)")

    def test_up_to_date_and_cached_tasks_pass(self) -> None:
        for outcome in ("UP-TO-DATE", "FROM-CACHE"):
            with self.subTest(outcome=outcome):
                result = self.run_check(project(gradlew=wrapper(output=f"> Task :detektMain {outcome}\n> Task :detektTest {outcome}")))
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_skipped_task_fails(self) -> None:
        gradlew = wrapper(output="> Task :detektMain SKIPPED\n> Task :detektTest UP-TO-DATE")
        self.assert_fails(project(gradlew=gradlew), "detektMain analysed no sources (SKIPPED)")

    def test_fewer_analysed_files_than_tracked_is_an_error(self) -> None:
        self.assert_error(project(gradlew=wrapper(dry=dry_run(main=""))), "detekt analysed 1 of 2")
        self.assert_error({**project(), "src/integrationTest/kotlin/A.kt": ""}, "detekt analysed 2 of 3")
        self.assert_error(project(gradlew=wrapper(dry="")), "detekt analysed 0 of 2")

    def test_untracked_analysed_files_pass(self) -> None:
        dry = dry_run(main=f"{MAIN_INPUT}:src/main/kotlin/Scratch.kt")
        self.assertEqual(self.run_check(project(gradlew=wrapper(dry=dry))).returncode, 0)

    def test_failing_dry_run_is_an_error(self) -> None:
        gradlew = '#!/bin/sh\ncase "$*" in *-Pdetekt-dry-run=true*) exit 1;; esac\nexit 0\n'
        self.assert_error(project(gradlew=gradlew), "Gradle exited 1 in the detekt dry run")

    def test_unusable_gradle_is_an_error(self) -> None:
        self.assert_error(project(gradlew=BROKEN), "Gradle exited 1")

    def test_lint_task_documents_the_gradle_command(self) -> None:
        with patch.dict(os.environ, {"CI": "false"}):
            self.assertIn(" ".join(check.gradle_command(*check.DETEKT_TASKS)), documented_command("kotlin-lint"))


if __name__ == "__main__":
    _ = unittest.main()
