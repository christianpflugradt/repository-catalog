"""Fail on inline lint suppressions in tracked Rust sources."""

import os
import re
import subprocess
import sys
from pathlib import Path

LITERAL = re.compile(r"""//[^\n]*|/\*|(?<!\w)b?r(?P<hashes>#*)"|b?"(?:\\.|[^"\\])*"|b?'(?:\\.[^']*|[^'\\])'""", re.DOTALL)
BLOCK_COMMENT_EDGE = re.compile(r"/\*|\*/")
NOT_NEWLINE = re.compile(r"[^\n]")
DIRECTIVE = re.compile(r"(?://|/\*)\s*ast-grep-ignore\b")
SUPPRESSION = re.compile(r"#\s*!?\s*\[\s*(?:allow|expect)\b|\bcfg_attr\s*\([^\]]*?\b(?:allow|expect)\s*\(")


def literal_end(source: str, match: re.Match[str]) -> int:
    if match[0] == "/*":
        depth = 1
        for edge in BLOCK_COMMENT_EDGE.finditer(source, match.end()):
            depth += 1 if edge[0] == "/*" else -1
            if depth == 0:
                return edge.end()
        return len(source)
    if match["hashes"] is not None:
        closing = source.find('"' + match["hashes"], match.end())
        return len(source) if closing < 0 else closing + 1 + len(match["hashes"])
    return match.end()


def code_only(source: str) -> str:
    """Blank out comments and literals while keeping line numbers."""
    parts: list[str] = []
    position = 0
    while match := LITERAL.search(source, position):
        end = literal_end(source, match)
        parts.extend((source[position : match.start()], NOT_NEWLINE.sub(" ", source[match.start() : end])))
        position = end
    parts.append(source[position:])
    return "".join(parts)


def inline_suppressions(path: Path) -> list[str]:
    source = path.read_text(encoding="utf-8")
    code = code_only(source)
    found = [f"{path}:{code.count(chr(10), 0, match.start()) + 1}: inline suppression" for match in SUPPRESSION.finditer(code)]
    found += [f"{path}:{source.count(chr(10), 0, match.start()) + 1}: ast-grep-ignore directive" for match in DIRECTIVE.finditer(source)]
    return found


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z", "--", "*.rs"], check=True, capture_output=True)
    sources = sorted({Path(os.fsdecode(path)) for path in result.stdout.split(b"\0") if path})
    failures = [failure for path in sources for failure in inline_suppressions(path)]
    if not sources:
        failures.append("No tracked Rust sources")
    for failure in failures:
        print(f"FAIL: {failure}")
    return int(bool(failures))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: could not scan Rust suppressions ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
