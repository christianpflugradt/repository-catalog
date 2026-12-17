"""Require the shared Biome definition and lint every tracked JavaScript and TypeScript source."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import cast

CONFIG = Path("biome.jsonc")
SHARED = Path(__file__).with_name("biome.jsonc")
SOURCES = {".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"}
LOCAL_KEYS = {"files", "overrides"}
MAX_EXCEPTIONS = 3
MAX_PATTERNS = 3
MAX_REPORTED = 10
JSONC = re.compile(r'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*[\s\S]*?\*/|[,:{}\[\]]')


def unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate configuration key")
    return result


def read_config(path: Path) -> tuple[dict[str, object], list[int]]:
    """Return the parsed JSONC and the lines of `includes` keys without a reason above or beside them."""
    source = path.read_text(encoding="utf-8-sig")
    parts = list(source)
    tokens: list[re.Match[str]] = []
    reasons: set[int] = set()
    for token in JSONC.finditer(source):
        text = token[0]
        if text.startswith(("//", "/*")):
            if text.removeprefix("//").removeprefix("/*").removesuffix("*/").strip():
                line = source.count("\n", 0, token.start()) + 1
                line_start = source.rfind("\n", 0, token.start()) + 1
                standalone = not source[line_start : token.start()].strip()
                reasons.add(line + text.count("\n") + 1 if standalone else line)
            parts[token.start() : token.end()] = ["\n" if char == "\n" else " " for char in text]
        else:
            tokens.append(token)
    unexplained: list[int] = []
    for previous, current, following in zip(tokens, tokens[1:], tokens[2:], strict=False):
        if current[0] == "," and previous[0] not in {"{", "[", ","} and following[0] in {"}", "]"}:
            parts[current.start()] = " "
        if current[0] == '"includes"' and following[0] == ":":
            line = source.count("\n", 0, current.start()) + 1
            if line not in reasons:
                unexplained.append(line)
    return cast("dict[str, object]", json.loads("".join(parts), object_pairs_hook=unique_keys)), unexplained


def mapping(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise TypeError("Expected a configuration object")
    return cast("dict[str, object]", value)


def differences(local: object, shared: object, path: str) -> list[str]:
    if isinstance(local, dict) and isinstance(shared, dict):
        ours, theirs = cast("dict[str, object]", local), cast("dict[str, object]", shared)
        return [
            found for key in sorted(ours.keys() | theirs.keys()) for found in differences(ours.get(key), theirs.get(key), f"{path}.{key}")
        ]
    return [] if local == shared else [path.removeprefix(".")]


def exception_violations(index: int, item: object) -> list[str]:
    name = f"{CONFIG}: local override {index}"
    override = cast("dict[str, object]", item) if isinstance(item, dict) else {}
    linter = override.get("linter")
    rules = cast("dict[str, object]", linter).get("rules") if isinstance(linter, dict) else None
    patterns = override.get("includes")
    if (
        override.keys() != {"includes", "linter"}
        or not isinstance(linter, dict)
        or linter.keys() != {"rules"}
        or not isinstance(rules, dict)
    ):
        return [f"{name} may only hold includes and linter.rules"]
    failures: list[str] = []
    if not isinstance(patterns, list) or not 0 < len(cast("list[object]", patterns)) <= MAX_PATTERNS:
        failures.append(f"{name} needs one to {MAX_PATTERNS} patterns in includes")
    groups = cast("dict[str, object]", rules).values()
    if not all(isinstance(group, dict) and set(cast("dict[str, object]", group).values()) == {"off"} for group in groups):
        failures.append(f'{name} may only set individual rules to "off"')
    return failures


def config_violations(config: dict[str, object], shared: dict[str, object], unexplained: list[int]) -> list[str]:
    common = {key: value for key, value in config.items() if key not in LOCAL_KEYS}
    expected = {key: value for key, value in shared.items() if key not in LOCAL_KEYS}
    drift = differences(common, expected, "")
    failures = [f"{CONFIG}: {path} differs from the shared definition" for path in drift[:MAX_REPORTED]]
    if len(drift) > MAX_REPORTED:
        failures.append(f"{CONFIG}: {len(drift) - MAX_REPORTED} more settings differ from the shared definition")
    overrides = config.get("overrides", [])
    roles = cast("list[object]", shared["overrides"])
    if not isinstance(overrides, list) or overrides[: len(roles)] != roles:
        return [*failures, f"{CONFIG}: overrides must start with the unchanged overrides of the shared definition"]
    local = cast("list[object]", overrides)[len(roles) :]
    if len(local) > MAX_EXCEPTIONS:
        failures.append(f"{CONFIG}: {len(local)} local overrides exceed the limit of {MAX_EXCEPTIONS}")
    for index, item in enumerate(local, start=1):
        failures.extend(exception_violations(index, item))
    failures.extend(f"{CONFIG}:{line}: give these includes a reason in a comment above or beside them" for line in unexplained)
    return failures


def lint(sources: list[Path]) -> int:
    result = subprocess.run(
        [
            "biome",
            "lint",
            f"--config-path={CONFIG}",
            "--vcs-enabled=false",
            "--reporter=json",
            "--max-diagnostics=none",
            *(f"./{path}" for path in sources),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode not in {0, 1} or not result.stdout:
        raise RuntimeError("Biome could not lint with the root configuration")
    report = mapping(cast("object", json.loads(result.stdout)))
    summary = mapping(report["summary"])
    if summary["changed"] != 0 or summary["skipped"] != 0 or summary["unchanged"] != len(sources):
        raise RuntimeError(f"Biome lint processed {summary['unchanged']} of {len(sources)} tracked sources")
    diagnostics = [mapping(entry) for entry in cast("list[object]", report["diagnostics"])]
    if any(not str(entry["category"]).startswith(("lint/", "parse", "suppressions/")) for entry in diagnostics):
        raise RuntimeError("Biome reported a tooling or configuration diagnostic")
    if result.returncode and not diagnostics:
        raise RuntimeError("Biome lint exited without a verdict")
    for entry in diagnostics:
        location = mapping(entry["location"])
        print(f"FAIL: {location['path']}:{mapping(location['start'])['line']}: {entry['category']}")
    return int(bool(diagnostics))


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z"], check=True, capture_output=True)
    tracked = {Path(os.fsdecode(path)) for path in result.stdout.split(b"\0") if path}
    failures = [] if any(path.suffix in {".ts", ".tsx"} for path in tracked) else ["No tracked TypeScript sources"]
    failures.extend(
        f"{path}: use only the root {CONFIG}" for path in sorted(tracked) if path != CONFIG and path.name in {"biome.json", CONFIG.name}
    )
    if CONFIG not in tracked or not CONFIG.is_file():
        failures.append(f"Track {CONFIG} in the repository root")
    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        return 1
    config, unexplained = read_config(CONFIG)
    failures = config_violations(config, read_config(SHARED)[0], unexplained)
    for failure in failures:
        print(f"FAIL: {failure}")
    if failures:
        print(f"FAIL: Copy {SHARED} to {CONFIG} and append only local overrides; see docs/typescript.md")
        return 1
    return lint(sorted(path for path in tracked if path.suffix in SOURCES))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(2) from error
    except Exception as error:
        print(f"ERROR: could not lint TypeScript ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
