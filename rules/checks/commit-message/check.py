"""Validate the Conventional Commits 1.0.0 header of the commit message.

Exit codes: 0 = PASS, 1 = FAIL, 2 = ERROR.
Invoked at commit-msg with the run context file and the scopes file as arguments.
Only the header is validated; body and footer are not inspected.
"""

import json
import sys
from pathlib import Path
from typing import cast

ARGUMENT_COUNT = 3


class FailError(Exception):
    """A verdict about the commit message, never a technical failure."""


def read_lines(path: str | Path) -> list[str]:
    return Path(path).read_text(encoding="utf-8").splitlines()


def split_scope(prefix: str) -> tuple[str, str]:
    kind, scope = prefix, ""
    if prefix.endswith(")") and "(" in prefix:
        kind, _, scope = prefix[:-1].partition("(")
        if not scope:
            raise FailError("Commit scope must not be empty")
    elif "(" in prefix or ")" in prefix:
        raise FailError("Invalid commit scope syntax")
    return kind, scope


def validate(header: str, types: list[str], scopes: list[str]) -> None:
    if ": " not in header:
        raise FailError("Expected '<type>[optional scope][!]: <description>'")
    prefix, description = header.split(": ", 1)
    if not description.strip():
        raise FailError("Commit description must not be blank")
    kind, scope = split_scope(prefix.removesuffix("!"))
    if not kind:
        raise FailError("Commit type must not be empty")
    if kind not in types:
        raise FailError(f"Commit type '{kind}' is not allowed")
    if scope:
        if "(" in scope or ")" in scope:
            raise FailError("Invalid commit scope syntax")
        if scope not in scopes:
            raise FailError(f"Commit scope '{scope}' is not allowed")


def validate_message(message: list[str], types: list[str], scopes: list[str]) -> None:
    if not message:
        raise FailError("Commit message is empty")
    validate(message[0], types, scopes)


def main() -> int:
    if len(sys.argv) != ARGUMENT_COUNT:
        raise ValueError("expected arguments: context file and scopes file")
    context = cast("dict[str, object]", json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))
    if context.get("execution_point") != "commit-msg":
        raise ValueError("Expected the commit-msg execution point")
    commit_message = cast("dict[str, str]", context["commit_message"])
    message = read_lines(commit_message["file"])
    types = read_lines(Path(__file__).with_name("commit-types.txt"))
    scopes = read_lines(sys.argv[2])
    try:
        validate_message(message, types, scopes)
    except FailError as verdict:
        print(f"FAIL commit-message: {verdict}")
        return 1
    print("PASS commit-message")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, KeyError, ValueError) as exc:
        print(f"ERROR commit-message: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(2)
    except Exception as exc:  # A crash is a technical failure, never a FAIL verdict.
        print(f"ERROR: unexpected {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(2) from exc
