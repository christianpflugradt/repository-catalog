"""Run detekt with resolved types through Gradle and verify its single detekt.yml configuration."""

import os
import re
import subprocess
import sys
from pathlib import Path

COMMENTS = re.compile(r'(""".*?"""|"(?:\\.|[^"\\\n])*")|//[^\n]*|/\*.*?\*/', re.DOTALL)
INACTIVE = re.compile(r"\bactive\s*:\s*false\b")
BASELINE = re.compile(r"baseline.*\.xml$")
DETEKT_CONFIG = re.compile(r"detekt.*\.ya?ml$")
SOURCE_SETTING = re.compile(r"\bsource\s*(?:=|\.)")
KT_FILES = re.compile(r"(\d+) number of kt files")
UNANALYSED = re.compile(r"> Task ((?::[^:\r\n]+)*:)(detekt\w*) (NO-SOURCE|SKIPPED)")
ANALYSED = re.compile(r"^> Task ((?::[^:\r\n]+)*:)detekt(Main|Test)(?: UP-TO-DATE| FROM-CACHE)?$", re.MULTILINE)
BUILD_SETTINGS = {
    r"buildUponDefaultConfig\s*=\s*true": "set buildUponDefaultConfig = true",
    r"allRules\s*=\s*true": "set allRules = true",
    r"detekt\.yml": "use detekt.yml as the configuration",
}
FORBIDDEN_SETTINGS = {r"\bignoreFailures\b": "remove ignoreFailures", r"\bbaseline\b": "remove the baseline"}


def without_comments(source: str) -> str:
    return COMMENTS.sub(lambda match: match.group(1) or "", source)


def gradle_roots(tracked: set[Path]) -> list[Path]:
    parents = {path.parent for path in tracked if path.name == "settings.gradle.kts" and "include(" in path.read_text(encoding="utf-8")}
    builds = sorted(path.parent for path in tracked if path.name == "build.gradle.kts")
    return [build for build in builds if not parents.intersection(build.parents)]


def owned(root: Path, roots: list[Path], paths: set[Path]) -> list[Path]:
    nested = [other for other in roots if root in other.parents]
    return sorted(path for path in paths if root in path.parents and not any(other in path.parents for other in nested))


DETEKT_TASKS = ("detektMain", "detektTest")


def gradle_command(*arguments: str) -> list[str]:
    offline = [] if os.environ.get("CI") == "true" else ["--offline"]
    return ["./gradlew", *offline, "--console=plain", *arguments]


def gradle(root: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(gradle_command(*arguments), cwd=root, capture_output=True, text=True, check=False)


def undocumented_exceptions(path: Path) -> list[str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    failures: list[str] = []
    for index, line in enumerate(lines):
        if not INACTIVE.search(line):
            continue
        above = lines[index - 1].strip() if index else ""
        above_key = lines[index - 2].strip() if index > 1 and above.endswith(":") else ""
        if "#" not in line and not above.startswith("#") and not above_key.startswith("#"):
            failures.append(f"{path}:{index + 1}: give the rule that is off a reason as a comment above it")
    return failures


def config_violations(root: Path, builds: list[Path], tracked: set[Path], configs: set[Path]) -> list[str]:
    config = root / "detekt.yml"
    failures = undocumented_exceptions(config) if config in tracked else [f"{config}: add the only detekt configuration next to the build"]
    failures.extend(
        f"{path}: use only detekt.yml next to the build"
        for path in sorted(tracked)
        if DETEKT_CONFIG.match(path.name) and path not in configs
    )
    failures.extend(f"{path}: remove the detekt baseline" for path in sorted(tracked) if BASELINE.search(path.name))
    text = without_comments("\n".join(path.read_text(encoding="utf-8") for path in builds))
    failures.extend(f"{root / 'build.gradle.kts'}: {advice}" for pattern, advice in BUILD_SETTINGS.items() if not re.search(pattern, text))
    failures.extend(f"{root / 'build.gradle.kts'}: {advice}" for pattern, advice in FORBIDDEN_SETTINGS.items() if re.search(pattern, text))
    if SOURCE_SETTING.search(text) and not ("src/main" in text and "src/test" in text):
        failures.append(f"{root / 'build.gradle.kts'}: analyse src/main and src/test")
    return failures


def unanalysed_sources(output: str, root: Path, tracked: set[Path]) -> list[str]:
    failures: list[str] = []
    for match in UNANALYSED.finditer(output):
        name = match.group(2)
        source_set = "src/main" if "Main" in name else "src/test" if "Test" in name else ""
        project = root.joinpath(*match.group(1).strip(":").split(":"))
        if source_set and any(path.suffix == ".kt" and project / source_set in path.parents for path in tracked):
            failures.append(f"{project}: {name} analysed no sources ({match.group(3)})")
    return failures


def analysed_files(output: str, root: Path, builds: list[Path]) -> int:
    directories = {path.parent for path in builds if path.name == "build.gradle.kts"}
    reports: set[Path] = set()
    for match in ANALYSED.finditer(output):
        project = root.joinpath(*match.group(1).strip(":").split(":"))
        if project in directories:
            reports.add(project / "build" / "reports" / "detekt" / f"{match.group(2).lower()}.md")
    counts = [KT_FILES.search(report.read_text(encoding="utf-8")) for report in reports if report.is_file()]
    return sum(int(count.group(1)) for count in counts if count)


def run_detekt(root: Path, roots: list[Path], tracked: set[Path], builds: list[Path]) -> list[str]:
    result = gradle(root, *DETEKT_TASKS)
    output = result.stdout + result.stderr
    if result.returncode != 0 and "Analysis failed with" not in output:
        raise RuntimeError(f"Gradle exited {result.returncode}")
    failures = unanalysed_sources(output, root, tracked)
    if result.returncode != 0:
        print(output, end="")
        failures.append(f"{root / 'build.gradle.kts'}: detekt found issues")
    expected = len(owned(root, roots, {path for path in tracked if path.suffix == ".kt"}))
    if not failures and (analysed := analysed_files(output, root, builds)) != expected:
        raise RuntimeError(f"detekt analysed {analysed} of {expected} tracked Kotlin files in {root}")
    return failures


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z"], check=True, capture_output=True)
    tracked = {Path(os.fsdecode(path)) for path in result.stdout.split(b"\0") if path}
    roots = gradle_roots(tracked)
    builds = {root: owned(root, roots, {path for path in tracked if path.name.endswith(".gradle.kts")}) for root in roots}
    configs = {root / "detekt.yml" for root in roots}
    failures = [] if roots else ["No Gradle build with Kotlin DSL (build.gradle.kts)"]
    for root in roots:
        failures.extend(config_violations(root, builds[root], tracked, configs))
    if not failures:
        for root in roots:
            failures.extend(run_detekt(root, roots, tracked, builds[root]))
    for failure in failures:
        print(f"FAIL: {failure}")
    return int(bool(failures))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: could not lint Kotlin ({type(error).__name__}: {error})", file=sys.stderr)
        raise SystemExit(2) from error
