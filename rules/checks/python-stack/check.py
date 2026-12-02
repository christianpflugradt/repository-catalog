"""Verify the Python dependency declarations and lockfiles in tracked files."""

import fnmatch
import os
import subprocess
import sys
import tokenize
import tomllib
from pathlib import Path
from typing import cast

ALTERNATIVES = (
    "requirements*.txt",
    "constraints*.txt",
    "requirements*.in",
    "constraints*.in",
    "Pipfile",
    "Pipfile.lock",
    "setup.py",
    "setup.cfg",
    "poetry.lock",
    "pdm*.lock",
    "pixi.toml",
    "pixi.lock",
    "flit.ini",
    "pylock.toml",
    "pylock.*.toml",
    "environment*.yml",
    "environment*.yaml",
    "conda-lock*.yml",
    "conda-lock*.yaml",
)
DYNAMIC_DEPENDENCIES = {"dependencies", "optional-dependencies"}


def mapping(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


def script_dependencies(path: Path) -> bool:
    with tokenize.open(path) as source:
        for token in tokenize.generate_tokens(source.readline):
            if token.type != tokenize.COMMENT or token.start[1] != 0 or token.string != "# /// script":
                continue
            metadata: list[str] = []
            for raw in source:
                line = raw.rstrip("\r\n")
                if line == "# ///":
                    declared: dict[str, object] = tomllib.loads("\n".join(metadata))
                    if declared.get("dependencies"):
                        return True
                    break
                if line != "#" and not line.startswith("# "):
                    break
                metadata.append(line[2:])
    return False


def project_violations(path: Path, tracked: set[Path]) -> list[str]:
    with path.open("rb") as source:
        data: dict[str, object] = tomllib.load(source)
    tool = mapping(data.get("tool"))
    project = mapping(data.get("project"))
    alternatives: list[str] = [f"[tool.{name}]" for name in ("poetry", "pdm", "pipenv", "pixi") if name in tool]
    if "metadata" in mapping(tool.get("flit")):
        alternatives.append("[tool.flit.metadata]")
    if "dev-dependencies" in mapping(tool.get("uv")):
        alternatives.append("tool.uv.dev-dependencies")
    if DYNAMIC_DEPENDENCIES.intersection(cast("list[str]", project.get("dynamic", []))):
        alternatives.append("dynamic project dependencies")
    failures = [f"{path}: {name} is forbidden" for name in alternatives]
    dependencies = project.get("dependencies") or project.get("optional-dependencies") or data.get("dependency-groups")
    if dependencies and path.with_name("uv.lock") not in tracked:
        failures.append(f"{path}: dependencies require a tracked uv.lock alongside it")
    return failures


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z"], check=True, capture_output=True)
    tracked = {Path(os.fsdecode(path)) for path in result.stdout.split(b"\0") if path}
    failures: list[str] = []
    if not any(path.name.endswith(".py") for path in tracked):
        failures.append("No tracked Python sources")
    for path in sorted(tracked):
        if any(fnmatch.fnmatchcase(path.name, pattern) for pattern in ALTERNATIVES):
            failures.append(f"{path}: use pyproject.toml and uv.lock for Python dependencies")
        elif path.name == "pyproject.toml":
            failures.extend(project_violations(path, tracked))
        elif path.name.endswith(".py") and script_dependencies(path):
            failures.append(f"{path}: declare dependencies in pyproject.toml instead of script metadata")
    for failure in failures:
        print(f"FAIL: {failure}")
    return int(bool(failures))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: could not verify the Python stack ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
