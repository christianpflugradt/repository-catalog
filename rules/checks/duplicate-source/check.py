"""Find copied code in the consumer's tracked production sources with jscpd."""

import fnmatch
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from typing import TypedDict, cast

EXCEPTIONS = Path(".please/duplication-exceptions.txt")
MIN_LINES = 5
MIN_TOKENS = 75
FORMATS = {
    ".js": (".js", "javascript"),
    ".mjs": (".js", "javascript"),
    ".kt": (".kt", "kotlin"),
    ".kts": (".kt", "kotlin"),
    ".py": (".py", "python"),
    ".rs": (".rs", "rust"),
    ".swift": (".swift", "swift"),
    ".ts": (".ts", "typescript"),
    ".tsx": (".tsx", "tsx"),
}
TEST_DIRECTORIES = {"__tests__", "test", "tests", "Tests", "androidTest", "testFixtures", "test-support", "test_support"}
TEST_NAMES = (
    "test_*.py",
    "*_test.py",
    "conftest.py",
    "*Test.kt",
    "*Tests.kt",
    "*.test.*",
    "*.spec.*",
    "tests.rs",
    "*_test.rs",
    "*Test.swift",
    "*Tests.swift",
)


def is_test(path: str) -> bool:
    parts = path.split("/")
    return bool(TEST_DIRECTORIES.intersection(parts[:-1])) or any(fnmatch.fnmatchcase(parts[-1], name) for name in TEST_NAMES)


CFG_TEST = re.compile(r"#\[cfg\(test\)\]\s*(?:#\[[^\]]*\]\s*)*(?:pub(?:\([^)]*\))?\s+)?mod\s+\w+\s*\{")
KOTLIN_IMPORT = re.compile(r"(?m)^import[ \t].*$")
CHAR_LITERAL = re.compile(r"'(?:[^\\'\n]|\\.[^']*)'")


def skip_literal(text: str, index: int) -> int | None:
    pair = text[index : index + 2]
    if pair == "//":
        end = text.find("\n", index)
        return len(text) if end < 0 else end
    if pair == "/*":
        end = text.find("*/", index + 2)
        return None if end < 0 else end + 2
    if text[index] == '"':
        index += 1
        while index < len(text) and text[index] != '"':
            index += 2 if text[index] == "\\" else 1
        return index + 1
    if text[index] == "'" and (match := CHAR_LITERAL.match(text, index)):
        return match.end()
    return None


def module_end(text: str, start: int) -> int | None:
    depth = 1
    index = start
    while index < len(text):
        skipped = skip_literal(text, index)
        if skipped is not None:
            index = skipped
            continue
        depth += {"{": 1, "}": -1}.get(text[index], 0)
        index += 1
        if not depth:
            return index
    return None


def without_rust_test_modules(text: str) -> str:
    result: list[str] = []
    position = 0
    while match := CFG_TEST.search(text, position):
        end = module_end(text, match.end())
        if end is None:
            return text
        result.append(text[position : match.start()])
        result.append(re.sub(r"[^\n]", "", text[match.start() : end]))
        position = end
    result.append(text[position:])
    return "".join(result)


def read_exceptions(sources: set[str]) -> tuple[set[str], list[str]]:
    if not EXCEPTIONS.exists() and not EXCEPTIONS.is_symlink():
        return set(), []
    excluded: set[str] = set()
    stale: list[str] = []
    reason = False
    for number, line in enumerate(EXCEPTIONS.read_text(encoding="utf-8").splitlines(), 1):
        entry = line.strip()
        if not entry:
            reason = False
            continue
        if entry.startswith("#"):
            reason = reason or bool(entry[1:].strip())
            continue
        parts = entry.removesuffix("/").split("/")
        if not reason or any(char in entry for char in "*?[]\\") or any(part in {"", ".", ".."} for part in parts):
            raise ValueError(f"{EXCEPTIONS}:{number}: expected a reason and a literal relative path")
        reason = False
        if entry.endswith("/"):
            matched = {path for path in sources if path.startswith(entry)}
        else:
            if any(path.startswith(f"{entry}/") for path in sources):
                raise ValueError(f"{EXCEPTIONS}:{number}: directory paths need a trailing slash")
            matched = sources.intersection({entry})
        if not matched:
            stale.append(f"{EXCEPTIONS}:{number}: {entry!a} matches no tracked source")
        excluded.update(matched)
    return excluded, stale


class Location(TypedDict):
    name: str
    startLoc: dict[str, int]


class Clone(TypedDict):
    tokens: int
    firstFile: Location
    secondFile: Location


class Report(TypedDict):
    statistics: dict[str, dict[str, int]]
    duplicates: list[Clone]


def findings(report: bytes, sources: int, paths: dict[str, str]) -> list[str]:
    document = cast("Report", json.loads(report))
    analyzed = document["statistics"]["total"]["sources"]
    if analyzed > sources:
        raise RuntimeError(f"jscpd analyzed more files than were passed ({analyzed} reported, {sources} passed)")

    def place(location: Location) -> str:
        return f"{paths[location['name']]!a}:{location['startLoc']['line']}"

    return [
        f"{clone['tokens']} tokens of duplicate code at {place(clone['firstFile'])}, {place(clone['secondFile'])}"
        for clone in document["duplicates"]
    ]


def scan(sources: list[tuple[str, str, str]]) -> list[str]:
    with TemporaryDirectory() as work:
        directory = Path(work).resolve()
        paths: dict[str, str] = {}
        for index, (source, suffix, _source_format) in enumerate(sources):
            if Path(source).is_symlink() or not Path(source).is_file():
                raise RuntimeError(f"tracked source {source!a} is missing or is not a regular file")
            name = f"{index}{suffix}"
            if suffix == ".rs":
                text = Path(source).read_text(encoding="utf-8")
                _ = (directory / name).write_text(without_rust_test_modules(text), encoding="utf-8")
            elif suffix == ".kt":
                text = Path(source).read_text(encoding="utf-8")
                _ = (directory / name).write_text(KOTLIN_IMPORT.sub("", text), encoding="utf-8")
            else:
                _ = copyfile(source, directory / name)
            paths[name] = source
        formats = ",".join(sorted({source_format for _source, _suffix, source_format in sources}))
        result = subprocess.run(
            [
                "jscpd",
                "--format",
                formats,
                "--min-tokens",
                str(MIN_TOKENS),
                "--min-lines",
                str(MIN_LINES),
                "--max-size",
                "64mb",
                "--no-gitignore",
                "--reporters",
                "json",
                "--output",
                "report",
                "--silent",
                ".",
            ],
            cwd=directory,
            capture_output=True,
            check=False,
        )
        if result.returncode:
            raise RuntimeError(f"jscpd could not analyze the sources (exit {result.returncode})")
        return findings((directory / "report" / "jscpd-report.json").read_bytes(), len(sources), paths)


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z"], capture_output=True, check=True)
    tracked = {os.fsdecode(path) for path in result.stdout.split(b"\0") if path}
    sources = {path: FORMATS[Path(path).suffix] for path in tracked if Path(path).suffix in FORMATS and not is_test(path)}
    excluded, failures = read_exceptions(set(sources))
    selected = [(path, *sources[path]) for path in sorted(sources.keys() - excluded)]
    if selected:
        failures.extend(scan(selected))
    for failure in failures:
        print(f"FAIL: {failure}")
    return int(bool(failures))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except FileNotFoundError as error:
        message = (
            "jscpd is missing; install the ruleset's mise tools" if cast("object", error.filename) == "jscpd" else type(error).__name__
        )
        print(f"ERROR: {message}", file=sys.stderr)
        raise SystemExit(2) from error
    except (RuntimeError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(2) from error
    except Exception as error:
        print(f"ERROR: could not check for duplicate code ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
