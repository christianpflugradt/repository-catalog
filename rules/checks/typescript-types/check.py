"""Verify strict compiler options and the files actually checked by each project."""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import cast

REQUIRED_OPTIONS = (
    "strict",
    "noUncheckedIndexedAccess",
    "exactOptionalPropertyTypes",
    "noImplicitOverride",
    "noImplicitReturns",
    "noFallthroughCasesInSwitch",
    "noUnusedLocals",
    "noUnusedParameters",
    "verbatimModuleSyntax",
)
DIAGNOSTIC = re.compile(r"^(?:(?P<location>.+\(\d+,\d+\)): )?error (?P<code>TS\d+):")
TYPESCRIPT = {".ts", ".tsx", ".mts", ".cts"}
CHECK = ("--noEmit", "--checkJs", "false", "--noCheck", "false")


def compiler(project: Path) -> Path:
    for directory in (project.parent, *project.parent.parents):
        binary = directory / "node_modules/.bin/tsc"
        if binary.is_file():
            return binary.absolute()
    raise RuntimeError(f"{project}: local node_modules/.bin/tsc is missing; run the repository setup task")


def tsc_command(binary: str, project: str, *arguments: str) -> list[str]:
    return [binary, "--project", project, "--pretty", "false", *arguments]


def run(project: Path, binary: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        tsc_command(str(binary), project.name, *arguments),
        cwd=project.parent,
        capture_output=True,
        text=True,
        check=False,
    )


def compiler_options(project: Path, binary: Path) -> dict[str, object]:
    result = run(project, binary, "--showConfig")
    if result.returncode or result.stderr:
        raise RuntimeError(f"{project}: tsc could not resolve the configuration")
    report = cast("dict[str, dict[str, object]]", json.loads(result.stdout))
    return report["compilerOptions"]


def check_project(project: Path, binary: Path, options: dict[str, object], build_info: Path) -> tuple[set[Path], bool]:
    incremental = ["--tsBuildInfoFile", str(build_info)] if options.get("incremental", options.get("composite")) is True else []
    result = run(project, binary, *CHECK, "--listFiles", *incremental)
    if result.returncode not in {0, 1, 2} or result.stderr:
        raise RuntimeError(f"{project}: tsc could not check the project")

    analyzed: set[Path] = set()
    findings: list[str] = []
    for line in result.stdout.splitlines():
        diagnostic = DIAGNOSTIC.match(line)
        if diagnostic:
            location, code = diagnostic.groups()
            if location is None or location.split("(", 1)[0].endswith(".json"):
                raise RuntimeError(f"{project}: compiler setup failed ({code})")
            findings.append(f"{project}: {location}: {code}")
        elif Path(line).is_absolute():
            analyzed.add(Path(line).resolve())
    if not analyzed or bool(result.returncode) != bool(findings):
        raise RuntimeError(f"{project}: tsc did not report a complete check")
    for finding in findings:
        print(f"FAIL: {finding}")
    return analyzed, bool(findings)


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z"], check=True, capture_output=True)
    tracked = {Path(os.fsdecode(path)) for path in result.stdout.split(b"\0") if path}
    if not any(path.suffix in {".ts", ".tsx"} for path in tracked):
        print("FAIL: No tracked TypeScript sources")
        return 1
    projects = sorted(path for path in tracked if path.name == "tsconfig.json")
    if not projects:
        print("FAIL: No tracked tsconfig.json")
        return 1

    analyzed: set[Path] = set()
    failed = False
    with tempfile.TemporaryDirectory() as temporary:
        for index, project in enumerate(projects):
            binary = compiler(project)
            options = compiler_options(project, binary)
            for option in REQUIRED_OPTIONS:
                if options.get(option) is not True:
                    print(f"FAIL: {project}: set {option} to true")
                    failed = True
            if options.get("noCheck") is True:
                print(f"FAIL: {project}: noCheck must be disabled")
                failed = True
            files, findings = check_project(project, binary, options, Path(temporary) / f"{index}.tsbuildinfo")
            analyzed.update(files)
            failed |= findings

    missing = sorted(path for path in tracked if path.suffix in TYPESCRIPT and path.resolve() not in analyzed)
    for path in missing:
        print(f"ERROR: {path}: no tsconfig.json checked this tracked source", file=sys.stderr)
    return 2 if missing else int(failed)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(2) from error
    except Exception as error:
        print(f"ERROR: could not verify TypeScript types ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
