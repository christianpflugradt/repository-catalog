"""Find copied code in the consumer's tracked sources with PMD CPD."""

import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from typing import cast

EXCEPTIONS = Path(".please/duplication-exceptions.txt")
MIN_LINES = 5
MIN_TOKENS = 75
LANGUAGES = {
    ".js": ("ecmascript", ".js"),
    ".mjs": ("ecmascript", ".js"),
    ".kt": ("kotlin", ".kt"),
    ".kts": ("kotlin", ".kt"),
    ".py": ("python", ".py"),
    ".rs": ("rust", ".rs"),
    ".swift": ("swift", ".swift"),
    ".ts": ("typescript", ".ts"),
    ".tsx": ("typescript", ".ts"),
}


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


def findings(report: bytes, paths: dict[str, str]) -> list[str]:
    if b"<!DOCTYPE" in report:
        raise RuntimeError("PMD CPD returned an unexpected document type")
    root = ET.fromstring(report.decode("utf-8"))
    reported = [item.attrib["path"] for item in root.findall("{*}file")]
    if root.tag != "{https://pmd-code.org/schema/cpd-report}pmd-cpd" or sorted(reported) != sorted(paths):
        raise RuntimeError(f"PMD CPD did not account for every input ({len(reported)} reported, {len(paths)} expected)")
    matches: list[str] = []
    for clone in root.findall("{*}duplication"):
        tokens = int(clone.attrib["tokens"])
        if tokens < MIN_TOKENS or int(clone.attrib["lines"]) < MIN_LINES:
            continue
        locations = [f"{paths[item.attrib['path']]!a}:{int(item.attrib['line'])}" for item in clone.findall("{*}file")]
        matches.append(f"{tokens} tokens of duplicate code at {', '.join(locations)}")
    return matches


def scan(language: str, sources: list[tuple[str, str]]) -> list[str]:
    # PMD filters by extension and splits file lists on commas and line breaks.
    with TemporaryDirectory() as work:
        directory = Path(work).resolve()
        paths: dict[str, str] = {}
        for index, (source, suffix) in enumerate(sources):
            if Path(source).is_symlink() or not Path(source).is_file():
                raise RuntimeError(f"tracked source {source!a} is missing or is not a regular file")
            name = f"{index}{suffix}"
            _ = copyfile(source, directory / name)
            paths[str(directory / name)] = source
        _ = (directory / "sources.txt").write_text("\n".join(Path(path).name for path in paths), encoding="utf-8")
        result = subprocess.run(
            [
                "pmd",
                "cpd",
                "--language",
                language,
                "--minimum-tokens",
                str(MIN_TOKENS),
                "--format",
                "xml",
                "--file-list",
                "sources.txt",
            ],
            cwd=directory,
            capture_output=True,
            check=False,
        )
        if result.returncode not in {0, 4}:
            raise RuntimeError(f"PMD CPD could not analyze {language} sources (exit {result.returncode})")
        return findings(result.stdout, paths)


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z"], capture_output=True, check=True)
    tracked = {os.fsdecode(path) for path in result.stdout.split(b"\0") if path}
    sources = {path: LANGUAGES[Path(path).suffix] for path in tracked if Path(path).suffix in LANGUAGES}
    excluded, failures = read_exceptions(set(sources))
    groups: dict[str, list[tuple[str, str]]] = {}
    for path in sorted(sources.keys() - excluded):
        language, suffix = sources[path]
        groups.setdefault(language, []).append((path, suffix))
    for language, group in groups.items():
        failures.extend(scan(language, group))
    for failure in failures:
        print(f"FAIL: {failure}")
    return int(bool(failures))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except FileNotFoundError as error:
        message = (
            "PMD CPD is missing; install the ruleset's mise tools" if cast("object", error.filename) == "pmd" else type(error).__name__
        )
        print(f"ERROR: {message}", file=sys.stderr)
        raise SystemExit(2) from error
    except (RuntimeError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(2) from error
    except Exception as error:
        print(f"ERROR: could not check for duplicate code ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
