"""Verify that each TypeScript package passes both Knip analyses."""

import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import cast

TYPESCRIPT = {".ts", ".tsx", ".mts", ".cts"}
SOURCES = TYPESCRIPT | {".js", ".jsx", ".mjs", ".cjs"}
JSONC = re.compile(r'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*[\s\S]*?\*/|[^\s,:"{}\[\]/]+|[,:{}\[\]]')
IGNORE_KEYS = {
    "ignore",
    "ignoreBinaries",
    "ignoreDependencies",
    "ignoreExportsUsedInFile",
    "ignoreFiles",
    "ignoreGlobalBinaries",
    "ignoreIssues",
    "ignoreMembers",
    "ignoreUnresolved",
    "ignoreWorkspaces",
}
OVERRIDES = {"tags", "include", "exclude", "rules", "preprocessor"}
HELPER = Path(__file__).with_name("analyze.mjs").resolve()


def ignore_entries(tokens: Iterator[re.Match[str]], token: re.Match[str], *, ignored: bool = False) -> Iterator[int]:
    closing = {"{": "}", "[": "]"}.get(token[0])
    if closing is None:
        return
    for entry in tokens:
        if entry[0] == closing:
            return
        if entry[0] == ",":
            continue
        if ignored:
            yield entry.start()
        if closing == "}":
            key = cast("str", json.loads(entry[0]))
            _ = next(tokens)
            value = next(tokens)
            is_ignore = not ignored and key in IGNORE_KEYS
            if is_ignore and value[0] not in {"{", "["}:
                yield entry.start()
            yield from ignore_entries(tokens, value, ignored=is_ignore)
        else:
            yield from ignore_entries(tokens, entry)


def config_failures(path: Path) -> list[str]:
    source = path.read_text(encoding="utf-8-sig")
    parts = list(source)
    tokens: list[re.Match[str]] = []
    reasons: set[int] = set()
    standalone: set[int] = set()
    for token in JSONC.finditer(source):
        comment = token[0]
        if not comment.startswith(("//", "/*")):
            tokens.append(token)
            continue
        if comment[2:].removesuffix("*/").strip():
            end_line = source.count("\n", 0, token.end()) + 1
            start_line = source.rfind("\n", 0, token.start()) + 1
            start = source.count("\n", 0, token.start()) + 1
            if not source[start_line : token.start()].strip():
                standalone.add(end_line)
                if source[token.end() :].partition("\n")[0].strip():
                    reasons.add(end_line)
            else:
                reasons.add(start)
        parts[token.start() : token.end()] = " " * len(comment)
    for previous, current, following in zip(tokens, tokens[1:], tokens[2:], strict=False):
        if current[0] == "," and previous[0] not in {"{", "[", ","} and following[0] in {"}", "]"}:
            parts[current.start()] = " "
    config = cast("object", json.loads("".join(parts)))
    if not isinstance(config, dict):
        raise TypeError(f"{path}: expected a JSONC object")
    stream = iter(tokens)
    counts = Counter(source.count("\n", 0, position) + 1 for position in ignore_entries(stream, next(stream)))
    failures = [
        f"{path}:{line}: give each Knip ignore entry its own reason"
        for line, count in counts.items()
        if count > 1 or (line not in reasons and line - 1 not in standalone)
    ]
    overrides = OVERRIDES.intersection(cast("dict[str, object]", config))
    failures.extend(f"{path}: use documented ignore entries instead of {key}" for key in sorted(overrides))
    return failures


def scan(project: Path, binary: str, sources: set[Path], mode: str) -> list[str]:
    result = subprocess.run(
        ["node", str(HELPER), binary, mode],
        cwd=project,
        input=json.dumps(sorted(str(path.relative_to(project)) for path in sources)),
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode or not result.stdout:
        raise RuntimeError(f"{project} ({mode}): Knip could not analyze the package or load its configuration")
    report = cast("dict[str, object]", json.loads(result.stdout.splitlines()[-1]))
    if report["entry"] is not True or report["tracked"] is not True:
        raise RuntimeError(f"{project} ({mode}): Knip did not analyze an entry point and tracked package source")
    findings = cast("list[str]", report["findings"])
    return [f"{project} ({mode}): {finding}" for finding in findings]


def package_sources(tracked: set[Path]) -> dict[Path, set[Path]]:
    packages: dict[Path, set[Path]] = {path.parent: set() for path in tracked if path.name == "package.json"}
    for source in tracked:
        if source.suffix not in SOURCES:
            continue
        for directory in source.parents:
            if directory in packages:
                packages[directory].add(source)
                break
    return packages


def check_package(config: Path, sources: set[Path]) -> list[str]:
    project = config.parent
    if not (project / "node_modules").is_dir():
        raise RuntimeError(f"{project}: node_modules is missing; run the repository setup task")
    if (binary := shutil.which("knip")) is None:
        raise RuntimeError("Knip is missing; install the ruleset's mise tools")
    manifest = cast("dict[str, object]", json.loads((project / "package.json").read_text(encoding="utf-8")))
    failures = config_failures(config)
    if "knip" in manifest:
        failures.append(f"{project / 'package.json'}: move Knip settings to {config.name}")
    for mode in ("default", "production"):
        failures.extend(scan(project, str(Path(binary).resolve()), sources, mode))
    return failures


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z"], check=True, capture_output=True)
    tracked = {Path(os.fsdecode(path)) for path in result.stdout.split(b"\0") if path}
    projects = {
        project: sources for project, sources in package_sources(tracked).items() if any(path.suffix in TYPESCRIPT for path in sources)
    }
    if not projects:
        print("FAIL: No tracked npm package with TypeScript sources")
        return 1
    failures: list[str] = []
    for project, sources in sorted(projects.items()):
        config = project / "knip.jsonc"
        if config in tracked and config.is_file():
            failures.extend(check_package(config, sources))
        else:
            failures.append(f"Track {config}")
    for failure in failures:
        print(f"FAIL: {failure}")
    return int(bool(failures))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(2) from error
    except Exception as error:
        print(f"ERROR: could not verify unused TypeScript code ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
