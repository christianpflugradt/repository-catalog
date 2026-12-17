"""Run basedpyright with the repository's single strict configuration."""

import json
import os
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import cast

CONFIG = Path("pyrightconfig.json")


def mapping(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


def outside_project(config: dict[str, object], directory: Path) -> Path:
    root = Path.cwd()
    environments: list[dict[str, object]] = []
    for settings in cast("list[dict[str, object]]", config.get("executionEnvironments", [])):
        environment = {**settings, "root": str(root / str(settings["root"]))}
        if "extraPaths" in settings:
            environment["extraPaths"] = [str(root / path) for path in cast("list[str]", settings["extraPaths"])]
        environments.append(environment)
    overlay: dict[str, object] = {
        "extends": str(CONFIG.resolve()),
        "executionEnvironments": [*environments, {"root": str(root)}],
    }
    typings = root / "typings"
    if "stubPath" not in config and typings.is_dir():
        overlay["stubPath"] = str(typings)
    src = root / "src"
    if "extraPaths" not in config and src.is_dir() and not (src / "__init__.py").exists():
        overlay["extraPaths"] = [str(src)]
    project = directory / CONFIG
    _ = project.write_text(json.dumps(overlay), encoding="utf-8")
    return project


def basedpyright_command(project: str, python: str) -> list[str]:
    return ["basedpyright", "--project", project, "--pythonpath", python, "--warnings"]


def check_types(project: Path, scripts: list[Path]) -> int:
    python = ".venv/bin/python" if Path(".venv/bin/python").is_file() else sys.executable
    command = [*basedpyright_command(str(project), python), "--outputjson"]
    result = subprocess.run([*command, *(f"./{path}" for path in scripts)], capture_output=True, text=True, check=False)
    if result.returncode not in {0, 1} or result.stderr.strip():
        raise RuntimeError(f"basedpyright exited {result.returncode} or reported a configuration error")
    report = mapping(cast("object", json.loads(result.stdout)))
    analyzed = mapping(report["summary"])["filesAnalyzed"]
    if analyzed != len(scripts):
        print(f"ERROR: basedpyright did not analyze every tracked Python file ({analyzed} of {len(scripts)})", file=sys.stderr)
        return 2
    for diagnostic in cast("list[dict[str, object]]", report["generalDiagnostics"]):
        path = Path(str(diagnostic["file"])).relative_to(Path.cwd())
        line = cast("int", mapping(mapping(diagnostic["range"])["start"])["line"]) + 1
        print(f"{path}:{line}: {diagnostic['message']}")
    return result.returncode


def config_failure(tracked: list[Path], config: dict[str, object]) -> str | None:
    if config.get("typeCheckingMode") != "all":
        return f'set "typeCheckingMode" to "all" in {CONFIG}'
    skipped_settings = {"extends", "ignore", "exclude", "baselineFile"}.intersection(config)
    if skipped_settings or Path(".basedpyright/baseline.json").exists():
        return f"{CONFIG} must cover all tracked Python with no inherited configuration or baseline"
    for path in tracked:
        if path.name == "pyrightconfig.json" and path != CONFIG:
            return f"use only the root {CONFIG}"
        if path.name == "pyproject.toml":
            with path.open("rb") as source:
                document: dict[str, object] = tomllib.load(source)
            if {"pyright", "basedpyright"}.intersection(mapping(document.get("tool", {}))):
                return f"{path} declares a second type checker configuration"
    return None


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z"], check=True, capture_output=True)
    tracked = sorted({Path(os.fsdecode(path)) for path in result.stdout.split(b"\0") if path})
    scripts = [path for path in tracked if path.suffix == ".py"]
    if not CONFIG.is_file():
        print(f"FAIL: missing {CONFIG}")
        return 1
    config = mapping(cast("object", json.loads(CONFIG.read_text(encoding="utf-8"))))
    failure = config_failure(tracked, config)
    if failure:
        print(f"FAIL: {failure}")
        return 1
    if not scripts:
        print("FAIL: no tracked Python sources")
        return 1
    if not all(path.is_file() for path in scripts):
        raise FileNotFoundError("Tracked Python source is missing")
    if any(part.startswith(".") for path in scripts for part in path.parts):
        # basedpyright 1.40.2 applies its hidden-path exclusion relative to the project root.
        with tempfile.TemporaryDirectory() as temporary:
            return check_types(outside_project(config, Path(temporary).resolve()), scripts)
    return check_types(CONFIG, scripts)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: could not verify Python types ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
