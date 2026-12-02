"""Verify the Gradle Kotlin stack of every Gradle root in tracked files."""

import os
import re
import subprocess
import sys
from pathlib import Path

ALTERNATIVES = {"pom.xml", "build.gradle", "settings.gradle"}
WRAPPER = ("gradlew", "gradlew.bat", "gradle/wrapper/gradle-wrapper.properties")
TASKS = ("ktlintCheck", "detektMain", "detektTest")
KOTLIN_PLUGIN = re.compile(r'kotlin\(\s*"jvm"\s*\)|org\.jetbrains\.kotlin\.jvm')
WARNINGS_AS_ERRORS = re.compile(r"allWarningsAsErrors\s*(?:\.set\(\s*true\s*\)|=\s*true)")
COMMENTS = re.compile(r'(""".*?"""|"(?:\\.|[^"\\\n])*")|//[^\n]*|/\*.*?\*/', re.DOTALL)


def without_comments(source: str) -> str:
    return COMMENTS.sub(lambda match: match.group(1) or "", source)


def gradle_roots(tracked: set[Path]) -> list[Path]:
    parents = {path.parent for path in tracked if path.name == "settings.gradle.kts" and "include(" in path.read_text(encoding="utf-8")}
    builds = sorted(path.parent for path in tracked if path.name == "build.gradle.kts")
    return [build for build in builds if not parents.intersection(build.parents)]


def owned_builds(root: Path, roots: list[Path], tracked: set[Path]) -> list[Path]:
    nested = [other for other in roots if root in other.parents]
    return sorted(
        path
        for path in tracked
        if path.name.endswith(".gradle.kts")
        and (path.parent == root or root in path.parents)
        and not any(n in path.parents or n == path.parent for n in nested)
    )


def gradle(root: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    offline = [] if os.environ.get("CI") == "true" else ["--offline"]
    return subprocess.run(["./gradlew", *offline, "--console=plain", *arguments], cwd=root, capture_output=True, text=True, check=False)


def build_violations(root: Path, builds: list[Path]) -> list[str]:
    text = without_comments("\n".join(path.read_text(encoding="utf-8") for path in builds))
    failures: list[str] = []
    if not KOTLIN_PLUGIN.search(text):
        failures.append(f'{root / "build.gradle.kts"}: apply kotlin("jvm")')
    if not WARNINGS_AS_ERRORS.search(text):
        failures.append(f"{root / 'build.gradle.kts'}: set allWarningsAsErrors to true")
    return failures


def missing_tasks(root: Path) -> list[str]:
    missing: list[str] = []
    for task in TASKS:
        result = gradle(root, "help", "--task", task)
        if result.returncode == 0:
            continue
        if f"Task '{task}' not found" not in result.stdout + result.stderr:
            raise RuntimeError(f"Gradle exited {result.returncode}")
        missing.append(f"{root / 'build.gradle.kts'}: the task {task} is missing")
    return missing


def root_violations(root: Path, roots: list[Path], tracked: set[Path]) -> list[str]:
    failures = [f"{root / name}: track the Gradle wrapper" for name in WRAPPER if root / name not in tracked]
    failures.extend(build_violations(root, owned_builds(root, roots, tracked)))
    return failures or missing_tasks(root)


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z"], check=True, capture_output=True)
    tracked = {Path(os.fsdecode(path)) for path in result.stdout.split(b"\0") if path}
    roots = gradle_roots(tracked)
    failures: list[str] = []
    if not any(path.suffix == ".kt" for path in tracked):
        failures.append("No tracked Kotlin sources")
    failures.extend(f"{path}: use Gradle with Kotlin DSL" for path in sorted(tracked) if path.name in ALTERNATIVES)
    if not roots:
        failures.append("No Gradle build with Kotlin DSL (build.gradle.kts)")
    for root in roots:
        failures.extend(root_violations(root, roots, tracked))
    for failure in failures:
        print(f"FAIL: {failure}")
    return int(bool(failures))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: could not verify the Kotlin stack ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
