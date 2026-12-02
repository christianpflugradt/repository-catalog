"""Run ktlint through Gradle and verify its single .editorconfig configuration."""

import os
import re
import subprocess
import sys
from pathlib import Path

DISABLED = re.compile(r"\s*(ktlint_[\w-]+)\s*=\s*disabled\b", re.IGNORECASE)
CODE_STYLE = re.compile(r"\s*ktlint_code_style\s*=", re.IGNORECASE)
NON_CODE = re.compile(r'""".*?"""|"(?:\\.|[^"\\\n])*"|//[^\n]*|/\*.*?\*/', re.DOTALL)
UNANALYSED = re.compile(r"> Task ((?::[\w-]+)*:)(ktlint\w*) (NO-SOURCE|SKIPPED)")


def code_only(source: str) -> str:
    return NON_CODE.sub("", source)


def gradle_roots(tracked: set[Path]) -> list[Path]:
    parents = {path.parent for path in tracked if path.name == "settings.gradle.kts" and "include(" in path.read_text(encoding="utf-8")}
    builds = sorted(path.parent for path in tracked if path.name == "build.gradle.kts")
    return [build for build in builds if not parents.intersection(build.parents)]


def owned(root: Path, roots: list[Path], paths: set[Path]) -> list[Path]:
    nested = [other for other in roots if root in other.parents]
    return sorted(path for path in paths if root in path.parents and not any(other in path.parents for other in nested))


def gradle(root: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    offline = [] if os.environ.get("CI") == "true" else ["--offline"]
    return subprocess.run(["./gradlew", *offline, "--console=plain", *arguments], cwd=root, capture_output=True, text=True, check=False)


def editorconfig_violations(root: Path, tracked: set[Path]) -> list[str]:
    files = [path for path in (directory / ".editorconfig" for directory in (root, *root.parents)) if path in tracked]
    lines = {path: path.read_text(encoding="utf-8").splitlines() for path in files}
    failures: list[str] = []
    if not any(CODE_STYLE.match(line) for text in lines.values() for line in text):
        failures.append(f"{root / '.editorconfig'}: set ktlint_code_style explicitly")
    for path, text in lines.items():
        failures.extend(
            f"{path}:{number}: give the disabled rule a reason as a comment above it"
            for number, line in enumerate(text, start=1)
            if DISABLED.match(line) and (number == 1 or not text[number - 2].lstrip().startswith(("#", ";")))
        )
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


def root_violations(root: Path, roots: list[Path], tracked: set[Path]) -> list[str]:
    failures = editorconfig_violations(root, tracked)
    builds = owned(root, roots, {path for path in tracked if path.name.endswith(".gradle.kts")})
    if any("additionalEditorconfig" in code_only(path.read_text(encoding="utf-8")) for path in builds):
        failures.append(f"{root / 'build.gradle.kts'}: configure ktlint in .editorconfig, not in additionalEditorconfig")
    return failures


def run_ktlint(root: Path, tracked: set[Path]) -> list[str]:
    result = gradle(root, "ktlintCheck")
    output = result.stdout + result.stderr
    failures = unanalysed_sources(output, root, tracked)
    if result.returncode != 0 and "code style violations" not in output:
        raise RuntimeError(f"Gradle exited {result.returncode}")
    if result.returncode != 0:
        print(output, end="")
        failures.append(f"{root / 'build.gradle.kts'}: ktlint found code style violations")
    return failures


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z"], check=True, capture_output=True)
    tracked = {Path(os.fsdecode(path)) for path in result.stdout.split(b"\0") if path}
    roots = gradle_roots(tracked)
    failures = [] if roots else ["No Gradle build with Kotlin DSL (build.gradle.kts)"]
    for root in roots:
        failures.extend(root_violations(root, roots, tracked))
    if not failures:
        for root in roots:
            failures.extend(run_ktlint(root, tracked))
    for failure in failures:
        print(f"FAIL: {failure}")
    return int(bool(failures))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: could not verify Kotlin formatting ({type(error).__name__}: {error})", file=sys.stderr)
        raise SystemExit(2) from error
