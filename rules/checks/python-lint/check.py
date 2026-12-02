"""Enforce a single Ruff configuration and lint every tracked Python source."""

import os
import re
import subprocess
import sys
import tokenize
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import cast

CONFIG = Path(".ruff.toml")
SUPPRESSION = re.compile(
    r"#\s*(?:noqa\b|(?:ruff|pyright|basedpyright|pylint|flake8|isort)\s*:|type\s*:\s*ignore\b|(?:fmt|yapf)\s*:\s*(?:off|skip)\b)",
    re.IGNORECASE,
)
TOML_PATTERNS = (
    r'"""(?:\\.|[^\\])*?"""',
    r'"(?:(?:\\.)|[^"\\])*"',
    r"'''.*?'''",
    r"'[^']*'",
    r"#[^\n]*",
    r"[\w-]+",
    r"[^\s]",
)
TOML_TOKEN = re.compile("|".join(TOML_PATTERNS), re.DOTALL)
IGNORE_LISTS = {"ignore", "extend-ignore"}
IGNORE_MAPS = {"per-file-ignores", "extend-per-file-ignores"}
DOTTED_ASSIGNMENT_OFFSET = 3


def mapping(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


type Token = tuple[str, int, str]


@dataclass(frozen=True)
class TomlScan:
    comments: set[int]
    standalone: set[int]
    tokens: list[Token]


def scan_toml(source: str) -> TomlScan:
    comments: set[int] = set()
    standalone: set[int] = set()
    tokens: list[Token] = []
    for match in TOML_TOKEN.finditer(source):
        value = match.group()
        line = source.count("\n", 0, match.start()) + 1
        if value.startswith("#"):
            if value[1:].strip():
                comments.add(line)
                if not source[source.rfind("\n", 0, match.start()) + 1 : match.start()].strip():
                    standalone.add(line)
        else:
            key = cast("str", tomllib.loads(f"key = {value}")["key"]) if value.startswith(('"', "'")) else value
            tokens.append((value, line, key))
    return TomlScan(comments, standalone, tokens)


def open_bracket(tokens: list[Token], index: int, stack: list[str], *, ignore_table: bool) -> bool:
    if index and tokens[index - 1][0] == "=":
        stack.append(tokens[index - 2][2])
        return ignore_table
    reset = not stack and tokens[index][0] == "["
    stack.append("")
    return False if reset else ignore_table


def close_bracket(tokens: list[Token], index: int, stack: list[str], *, ignore_table: bool) -> bool:
    _ = stack.pop()
    return ignore_table or (tokens[index][0] == "]" and tokens[index - 1][2] in IGNORE_MAPS and not stack)


def is_ignore_entry(tokens: list[Token], index: int, stack: list[str], *, ignore_table: bool) -> bool:
    key = tokens[index][2]
    previous = tokens[index - 1][0] if index else ""
    following = tokens[index + 1][0] if index + 1 < len(tokens) else ""
    in_list = bool(stack) and stack[-1] in IGNORE_LISTS and previous in {"[", ","}
    in_map = ((bool(stack) and stack[-1] in IGNORE_MAPS) or (not stack and ignore_table)) and following == "="
    dotted = key in IGNORE_MAPS and following == "." and tokens[index + DOTTED_ASSIGNMENT_OFFSET][0] == "="
    return in_list or in_map or dotted


def undocumented_ignores(source: str) -> list[int]:
    """Locate ignore entries in already parsed TOML and check nearby comments."""
    scan = scan_toml(source)
    tokens = scan.tokens
    undocumented: list[int] = []
    stack: list[str] = []
    ignore_table = False
    for index, (value, line, _key) in enumerate(tokens):
        if value in ("[", "{"):
            ignore_table = open_bracket(tokens, index, stack, ignore_table=ignore_table)
        elif value in ("]", "}"):
            ignore_table = close_bracket(tokens, index, stack, ignore_table=ignore_table)
        elif (
            is_ignore_entry(tokens, index, stack, ignore_table=ignore_table)
            and line not in scan.comments
            and line - 1 not in scan.standalone
        ):
            undocumented.append(line)
    return undocumented


def config_violations(source: str) -> list[str]:
    config: dict[str, object] = tomllib.loads(source)
    lint = mapping(config.get("lint", {}))
    failures: list[str] = []
    if lint.get("select", config.get("select")) != ["ALL"] or ("select" in config and config["select"] != ["ALL"]):
        failures.append('Set select = ["ALL"] in .ruff.toml')
    settings = {"exclude", "extend-exclude", "extend"}
    present = settings.intersection(config.keys() | lint.keys() | mapping(config.get("format", {})).keys())
    failures.extend(f".ruff.toml: {setting} is forbidden" for setting in sorted(present))
    failures.extend(f".ruff.toml:{line}: each ignore entry needs a reason" for line in undocumented_ignores(source))
    return failures


def has_ruff_table(path: Path) -> bool:
    with path.open("rb") as source:
        document: dict[str, object] = tomllib.load(source)
    return "ruff" in mapping(document.get("tool", {}))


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
    result = subprocess.run([*command, *map(str, scripts)], capture_output=True, text=True, check=False)
    if result.returncode not in {0, 1}:
        raise RuntimeError(f"Ruff exited {result.returncode}")
    print(result.stdout, end="")
    return result.returncode


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: could not lint Python ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
