"""Validate every rule.yaml and ruleset.yaml against the schema that registration enforces."""

import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from itertools import repeat
from pathlib import Path
from typing import cast

# Imported rule resources must remain immutable.
sys.dont_write_bytecode = True

ARGUMENT_COUNT = 2
SOURCES = {"pre-commit": "index", "pre-push": "HEAD", "check": "worktree"}
DEFINITIONS = {"rule.yaml": "rule.toml", "ruleset.yaml": "ruleset.toml"}
SCHEMAS = {"rule.yaml": "rule.schema.json", "ruleset.yaml": "ruleset.schema.json"}
ANNOTATIONS = {"$schema", "$id", "title", "description"}
TYPES: dict[str, type] = {"object": dict, "array": list, "string": str}

type Schema = dict[str, object]


class DuplicateKeyError(Exception):
    pass


def unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    keys = [key for key, _ in pairs]
    if duplicates := sorted({key for key in keys if keys.count(key) > 1}):
        raise DuplicateKeyError(", ".join(duplicates))
    return dict(pairs)


def execution_point(context_file: str) -> str:
    context = cast("object", json.loads(Path(context_file).read_text(encoding="utf-8")))
    point = cast("dict[str, object]", context).get("execution_point") if isinstance(context, dict) else None
    if point not in SOURCES:
        raise ValueError(f"unsupported execution point: {point}")
    return cast("str", point)


def git(*args: str) -> bytes:
    result = subprocess.run(["git", *args], capture_output=True, check=False)
    if result.returncode:
        raise RuntimeError(f"git {args[0]} failed: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout


def tracked(source: str) -> set[str]:
    if source == "index":
        output = git("ls-files", "-z", "--cached")
    elif source == "HEAD":
        output = git("ls-tree", "-r", "-z", "--name-only", "HEAD")
    else:
        output = git("ls-files", "-z", "--cached", "--others", "--exclude-standard")
    paths = set(output.decode().split("\0")) - {""}
    return paths if source != "worktree" else {path for path in paths if Path(path).is_file()}


def documents(paths: set[str]) -> list[str]:
    """Knowledge documents beside the definition they explain, as registration pairs them."""
    found = (path for path in paths if Path(path).name in DEFINITIONS)
    return sorted(path for path in found if str(Path(path).with_name(DEFINITIONS[Path(path).name])) in paths)


def content(source: str, path: str) -> bytes:
    if source == "worktree":
        return Path(path).read_bytes()
    return git("show", f"{':' if source == 'index' else 'HEAD:'}{path}")


def parse(data: bytes) -> tuple[object, str | None]:
    """Return the document and None, or None and the parse error that yq reports."""
    result = subprocess.run(["yq", "--output-format=json", "."], input=data, capture_output=True, check=False)
    if result.returncode:
        return None, result.stderr.decode(errors="replace").strip().removeprefix("Error: ")
    try:
        return cast("object", json.loads(result.stdout, object_pairs_hook=unique_keys)), None
    except json.JSONDecodeError:
        return None, "expected a single YAML document"
    except DuplicateKeyError as duplicates:
        return None, f"duplicate key {duplicates}"


def location(path: str, key: str | int) -> str:
    return f"{path}[{key}]" if isinstance(key, int) else f"{path}.{key}" if path else key


KEYWORDS = {
    "type",
    "required",
    "properties",
    "additionalProperties",
    "items",
    "minItems",
    "uniqueItems",
    "minLength",
    "maxLength",
    "pattern",
}
SUPPORTED = ANNOTATIONS | KEYWORDS


def violations(schema: Schema, value: object, path: str = "") -> list[str]:
    """Check the JSON Schema keywords the registration schemas use; any other keyword is unsupported."""
    if unsupported := set(schema) - SUPPORTED:
        raise ValueError(f"unsupported schema keyword: {', '.join(sorted(unsupported))}")
    expected = cast("str", schema.get("type"))
    if expected and not isinstance(value, TYPES[expected]):
        article = "an" if expected[0] in "aeiou" else "a"
        return [f"{path or '<root>'}: must be {article} {expected}, found {type(value).__name__}"]
    if isinstance(value, dict):
        return object_violations(schema, cast("dict[str, object]", value), path)
    if isinstance(value, list):
        return array_violations(schema, cast("list[object]", value), path)
    if isinstance(value, str):
        return string_violations(schema, value, path)
    return []


def array_violations(schema: Schema, items: list[object], path: str) -> list[str]:
    found: list[str] = []
    if len(items) < cast("int", schema.get("minItems", 0)):
        found.append(f"{path}: needs at least {schema['minItems']} item(s)")
    if schema.get("uniqueItems") and len({json.dumps(item, sort_keys=True) for item in items}) < len(items):
        found.append(f"{path}: items must be unique")
    for index, item in enumerate(items):
        found += violations(cast("Schema", schema.get("items", {})), item, location(path, index))
    return found


def string_violations(schema: Schema, value: str, path: str) -> list[str]:
    found: list[str] = []
    if len(value) < cast("int", schema.get("minLength", 0)):
        found.append(f"{path}: must not be empty")
    if "maxLength" in schema and len(value) > cast("int", schema["maxLength"]):
        found.append(f"{path}: must be at most {schema['maxLength']} characters")
    if "pattern" in schema and not re.search(cast("str", schema["pattern"]), value):
        found.append(f"{path}: must match {schema['pattern']}")
    return found


def object_violations(schema: Schema, value: dict[str, object], path: str) -> list[str]:
    properties = cast("dict[str, Schema]", schema.get("properties", {}))
    extra = schema.get("additionalProperties", True)
    found = [f"{path or '<root>'}: missing field {key}" for key in cast("list[str]", schema.get("required", [])) if key not in value]
    for key, item in value.items():
        if key in properties:
            found += violations(properties[key], item, location(path, key))
        elif extra is False:
            found.append(f"{location(path, key)}: field is not allowed")
        elif isinstance(extra, dict):
            found += violations(cast("Schema", extra), item, location(path, key))
    return found


def validate(source: str, path: str, schemas: dict[str, Schema]) -> list[str]:
    document, error = parse(content(source, path))
    if error:
        return [f"{path}: YAML does not parse: {error}"]
    return [f"{path}: {message}" for message in violations(schemas[Path(path).name], document)]


def main() -> int:
    if len(sys.argv) != ARGUMENT_COUNT:
        raise ValueError("expected 1 argument: context file")
    source = SOURCES[execution_point(sys.argv[1])]
    schemas = {
        name: cast("Schema", json.loads(Path(__file__).with_name(file).read_text(encoding="utf-8"))) for name, file in SCHEMAS.items()
    }
    paths = documents(tracked(source))
    with ThreadPoolExecutor() as pool:
        failures = [failure for found in pool.map(validate, repeat(source), paths, repeat(schemas)) for failure in found]
    for failure in failures:
        print(f"FAIL rule-knowledge-schema: {failure}")
    if not failures:
        print(f"PASS rule-knowledge-schema: {len(paths)} rule.yaml and ruleset.yaml documents match the registration schema ({source})")
    return int(bool(failures))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        print(f"ERROR rule-knowledge-schema: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(2)
    except Exception as exc:  # A crash is a technical failure, never a FAIL verdict.
        print(f"ERROR: unexpected {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(2) from exc
