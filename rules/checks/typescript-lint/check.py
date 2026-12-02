"""Require one Biome policy and lint every tracked JavaScript and TypeScript source."""

import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import cast

CONFIG = Path("biome.jsonc")
SOURCES = {".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"}
INDENT_WIDTH = 2
PROMISE_RULES = ("noFloatingPromises", "noMisusedPromises")
JSONC = re.compile(r'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*[\s\S]*?\*/|[,:{}\[\]]')


def unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate configuration key")
    return result


def read_config() -> tuple[dict[str, object], list[int]]:
    source = CONFIG.read_text(encoding="utf-8-sig")
    parts = list(source)
    tokens: list[re.Match[str]] = []
    reasons: set[int] = set()
    standalone: set[int] = set()
    for token in JSONC.finditer(source):
        text = token[0]
        if text.startswith(("//", "/*")):
            if text.removeprefix("//").removeprefix("/*").removesuffix("*/").strip():
                line = source.count("\n", 0, token.start()) + 1
                reasons.add(line)
                line_start = source.rfind("\n", 0, token.start()) + 1
                if not source[line_start : token.start()].strip():
                    standalone.add(line + text.count("\n"))
            parts[token.start() : token.end()] = ["\n" if char == "\n" else " " for char in text]
        else:
            tokens.append(token)
    disabled: list[int] = []
    for previous, current, following in zip(tokens, tokens[1:], tokens[2:], strict=False):
        if current[0] == "," and previous[0] not in {"{", "[", ","} and following[0] in {"}", "]"}:
            parts[current.start()] = " "
        if previous[0] == ":" and current[0].startswith('"') and json.loads(current[0]) == "off":
            disabled.append(source.count("\n", 0, current.start()) + 1)
    counts = Counter(disabled)
    undocumented = [line for line, count in counts.items() if count > 1 or (line not in reasons and line - 1 not in standalone)]
    return cast("dict[str, object]", json.loads("".join(parts), object_pairs_hook=unique_keys)), undocumented


def mapping(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise TypeError("Expected a configuration object")
    return cast("dict[str, object]", value)


def rule_violations(rules: dict[str, object]) -> list[str]:
    failures: list[str] = []
    for group, settings in rules.items():
        if isinstance(settings, dict):
            group_settings = cast("dict[str, object]", settings)
            if group_settings.get("preset") in {"recommended", "none"} or group_settings.get("recommended") is False:
                failures.append(f"Keep the full preset for {group} and disable individual rules with reasons")
        elif group not in {"preset", "recommended"} and settings == "off":
            failures.append(f"Disable individual rules in {group} with reasons")
    return failures


def config_violations(config: dict[str, object], undocumented: list[int]) -> list[str]:
    failures = [f"{CONFIG}:{line}: give this disabled rule a reason" for line in undocumented]
    if "$schema" in config or "extends" in config:
        failures.append(f"{CONFIG}: omit $schema and extends")
    rules = mapping(mapping(config.get("linter", {})).get("rules", {}))
    if rules.get("preset") != "all":
        failures.append(f'{CONFIG}: set linter.rules.preset to "all"')
    failures.extend(rule_violations(rules))
    nursery = mapping(rules.get("nursery", {}))
    failures.extend(
        f'{CONFIG}: enable nursery.{rule} at "error"'
        for rule in PROMISE_RULES
        if nursery.get(rule) != "error" and mapping(nursery[rule] if isinstance(nursery.get(rule), dict) else {}).get("level") != "error"
    )
    formatter = mapping(config.get("formatter", {}))
    javascript = mapping(mapping(config.get("javascript", {})).get("formatter", {}))
    if (
        javascript.get("indentStyle", formatter.get("indentStyle")) != "space"
        or javascript.get("indentWidth", formatter.get("indentWidth", INDENT_WIDTH)) != INDENT_WIDTH
        or javascript.get("quoteStyle") != "single"
        or javascript.get("semicolons") != "asNeeded"
        or javascript.get("jsxQuoteStyle", "double") != "double"
    ):
        failures.append(f"{CONFIG}: use the common formatting style in docs/typescript.md")
    for item in cast("list[object]", config.get("overrides", [])):
        override = mapping(item)
        linter = mapping(override.get("linter", {}))
        scoped = mapping(linter.get("rules", {}))
        if override.keys() - {"includes", "linter"} or linter.keys() - {"rules"} or scoped.keys() & {"preset", "recommended"}:
            failures.append(f"{CONFIG}: overrides may only configure individual lint rules")
        failures.extend(rule_violations(scoped))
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
    config, undocumented = read_config()
    failures = config_violations(config, undocumented)
    for failure in failures:
        print(f"FAIL: {failure}")
    return 1 if failures else lint(sorted(path for path in tracked if path.suffix in SOURCES))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(2) from error
    except Exception as error:
        print(f"ERROR: could not lint TypeScript ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
