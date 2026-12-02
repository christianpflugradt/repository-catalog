"""Run basedpyright with the repository's single strict configuration."""

import json
import os
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

CONFIG = Path("pyrightconfig.json")


def outside_project(config: dict, directory: Path) -> Path:
    root = Path.cwd()
    environments = []
    for settings in config.get("executionEnvironments", []):
        environment = {**settings, "root": str(root / settings["root"])}
        if "extraPaths" in settings:
            environment["extraPaths"] = [str(root / path) for path in settings["extraPaths"]]
        environments.append(environment)
    overlay = {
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
    project.write_text(json.dumps(overlay), encoding="utf-8")
    return project


def check_types(project: Path, scripts: list[Path]) -> int:
    python = ".venv/bin/python" if Path(".venv/bin/python").is_file() else sys.executable
    command = ["basedpyright", "--project", str(project), "--pythonpath", python, "--warnings", "--outputjson"]
    result = subprocess.run([*command, *(f"./{path}" for path in scripts)], capture_output=True, text=True)
    if result.returncode not in {0, 1} or result.stderr.strip():
        raise RuntimeError(f"basedpyright exited {result.returncode} or reported a configuration error")
    report = json.loads(result.stdout)
    analyzed = report["summary"]["filesAnalyzed"]
    if analyzed != len(scripts):
        print(f"ERROR: basedpyright did not analyze every tracked Python file ({analyzed} of {len(scripts)})", file=sys.stderr)
        return 2
    for diagnostic in report["generalDiagnostics"]:
        path = Path(diagnostic["file"]).relative_to(Path.cwd())
        line = diagnostic["range"]["start"]["line"] + 1
        print(f"{path}:{line}: {diagnostic['message']}")
    return result.returncode


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z"], check=True, capture_output=True)
    tracked = sorted({Path(os.fsdecode(path)) for path in result.stdout.split(b"\0") if path})
    scripts = [path for path in tracked if path.suffix == ".py"]
    if not CONFIG.is_file():
        print(f"FAIL: missing {CONFIG}")
        return 1
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    if config.get("typeCheckingMode") != "all":
        print(f'FAIL: set "typeCheckingMode" to "all" in {CONFIG}')
        return 1
    skipped_settings = {"extends", "ignore", "exclude", "baselineFile"}.intersection(config)
    if skipped_settings or Path(".basedpyright/baseline.json").exists():
        print(f"FAIL: {CONFIG} must cover all tracked Python with no inherited configuration or baseline")
        return 1
    for path in tracked:
        if path.name == "pyrightconfig.json" and path != CONFIG:
            print(f"FAIL: use only the root {CONFIG}")
            return 1
        if path.name == "pyproject.toml":
            with path.open("rb") as source:
                settings = tomllib.load(source).get("tool", {})
            if {"pyright", "basedpyright"}.intersection(settings):
                print(f"FAIL: {path} declares a second type checker configuration")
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
        sys.exit(2)
