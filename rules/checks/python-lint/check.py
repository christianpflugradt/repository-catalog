"""Enforce a single Ruff configuration and lint every tracked Python source."""

import os
import re
import subprocess
import sys
import tokenize
import tomllib
from pathlib import Path

CONFIG = Path(".ruff.toml")
SUPPRESSION = re.compile(
    r"#\s*(?:noqa\b|(?:ruff|pyright|basedpyright|pylint|flake8|isort)\s*:|type\s*:\s*ignore\b|(?:fmt|yapf)\s*:\s*(?:off|skip)\b)",
    re.IGNORECASE,
)
TOML_TOKEN = re.compile(
    r'"""(?:\\.|[^\\])*?"""|"(?:(?:\\.)|[^"\\])*"|'
    r"'''.*?'''|'[^']*'|#[^\n]*|[\w-]+|[^\s]",
    re.DOTALL,
)
IGNORE_LISTS = {"ignore", "extend-ignore"}
IGNORE_MAPS = {"per-file-ignores", "extend-per-file-ignores"}


def undocumented_ignores(source: str) -> list[int]:
    """Locate ignore entries in already parsed TOML and check nearby comments."""
    comments: set[int] = set()
    standalone: set[int] = set()
    tokens: list[tuple[str, int, str]] = []
    for match in TOML_TOKEN.finditer(source):
        value = match.group()
        line = source.count("\n", 0, match.start()) + 1
        if value.startswith("#"):
            if value[1:].strip():
                comments.add(line)
                if not source[source.rfind("\n", 0, match.start()) + 1 : match.start()].strip():
                    standalone.add(line)
        else:
            key = tomllib.loads(f"key = {value}")["key"] if value.startswith(('"', "'")) else value
            tokens.append((value, line, key))

    undocumented = []
    stack = []
    ignore_table = False
    for index, (value, line, key) in enumerate(tokens):
        previous = tokens[index - 1][0] if index else ""
        following = tokens[index + 1][0] if index + 1 < len(tokens) else ""
        if value in ("[", "{"):
            if previous == "=":
                stack.append(tokens[index - 2][2])
            else:
                if not stack and value == "[":
                    ignore_table = False
                stack.append("")
        elif value in ("]", "}"):
            stack.pop()
            if value == "]" and tokens[index - 1][2] in IGNORE_MAPS and not stack:
                ignore_table = True
        elif (
            (
                (stack and stack[-1] in IGNORE_LISTS and previous in {"[", ","})
                or (((stack and stack[-1] in IGNORE_MAPS) or (not stack and ignore_table)) and following == "=")
                or (key in IGNORE_MAPS and following == "." and tokens[index + 3][0] == "=")
            )
            and line not in comments
            and line - 1 not in standalone
        ):
            undocumented.append(line)
    return undocumented


def config_violations(source: str) -> list[str]:
    config = tomllib.loads(source)
    lint = config.get("lint", {})
    failures = []
    if lint.get("select", config.get("select")) != ["ALL"] or ("select" in config and config["select"] != ["ALL"]):
        failures.append('Set select = ["ALL"] in .ruff.toml')
    settings = {"exclude", "extend-exclude", "extend"}
    for setting in sorted(settings.intersection(config.keys() | lint.keys() | config.get("format", {}).keys())):
        failures.append(f".ruff.toml: {setting} is forbidden")
    failures.extend(f".ruff.toml:{line}: each ignore entry needs a reason" for line in undocumented_ignores(source))
    return failures


def has_ruff_table(path: Path) -> bool:
    with path.open("rb") as source:
        return "ruff" in tomllib.load(source).get("tool", {})


def inline_suppressions(path: Path) -> list[str]:
    with tokenize.open(path) as source:
        return [
            f"{path}:{token.start[0]}: inline suppression"
            for token in tokenize.generate_tokens(source.readline)
            if token.type == tokenize.COMMENT and SUPPRESSION.search(token.string)
        ]


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z"], check=True, capture_output=True)
    tracked = sorted({Path(os.fsdecode(path)) for path in result.stdout.split(b"\0") if path})
    scripts = [path for path in tracked if path.suffix == ".py"]
    failures = config_violations(CONFIG.read_text(encoding="utf-8")) if CONFIG.is_file() else ["Missing .ruff.toml"]
    for path in tracked:
        if (path != CONFIG and path.name in {".ruff.toml", "ruff.toml"}) or (path.name == "pyproject.toml" and has_ruff_table(path)):
            failures.append(f"{path}: use only the root .ruff.toml for Ruff")
    for path in scripts:
        failures.extend(inline_suppressions(path))
    if not scripts:
        failures.append("No tracked Python sources")
    for failure in failures:
        print(f"FAIL: {failure}")
    if failures:
        return 1

    command = ["ruff", "check", "--config", str(CONFIG), "--no-fix", "--no-fix-only", "--no-force-exclude", "--no-cache", "--"]
    result = subprocess.run([*command, *map(str, scripts)], capture_output=True, text=True)
    if result.returncode not in {0, 1}:
        raise RuntimeError(f"Ruff exited {result.returncode}")
    print(result.stdout, end="")
    return result.returncode


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: could not lint Python ({type(error).__name__})", file=sys.stderr)
        sys.exit(2)
