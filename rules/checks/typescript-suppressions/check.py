"""Find inline suppressions in Biome's JavaScript and TypeScript comment trivia."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import cast

SOURCES = {".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"}
SUPPRESSION = re.compile(
    rb"(?<![\w-])(?:@(?:ts-(?:ignore|expect-error|nocheck)|public|internal|alias|beta|lintignore)|biome-ignore(?:-all|-start|-end)?|eslint-disable(?:-line|-next-line)?)(?![\w-])"
)
QUOTED = r'"(?:\\.|[^"\\])*"'
TRIVIA = rf"\w+\({QUOTED}\)"
TRIVIA_LIST = rf"\[(?:{TRIVIA}(?:, {TRIVIA})*)?\]"
CST_PREFIX = r"^ +\d+: (?P<kind>\w+)@(?P<start>\d+)\.\.(?P<end>\d+) "
TOKEN = re.compile(CST_PREFIX + rf"(?P<text>{QUOTED}) (?P<leading>{TRIVIA_LIST}) (?P<trailing>{TRIVIA_LIST})$", re.MULTILINE)
ESCAPE = re.compile(r"\\(?:u\{([\da-f]+)\}|.)")
COMMENT = rb"(?://(?:(?!\xe2\x80[\xa8\xa9])[^\r\n])*|/\*[\s\S]*?\*/)"
SPACE = rb"(?:[ \t\v\f]|\xc2\xa0|\xe1\x9a\x80|\xe2\x80[\x80-\x8a\xaf]|\xe2\x81\x9f|\xe3\x80\x80|\xef\xbb\xbf)+"
LINE_END = re.compile(rb"\r\n|[\r\n]|\xe2\x80[\xa8\xa9]")


def token_bytes(quoted: str) -> bytes:
    def unescape(match: re.Match[str]) -> str:
        if hexadecimal := match[1]:
            return chr(int(hexadecimal, 16))
        if match[0] == r"\0":
            return "\0"
        return cast("str", json.loads(f'"{match[0]}"'))

    return ESCAPE.sub(unescape, quoted[1:-1]).encode()


def trivia_pattern(trivia: str) -> bytes:
    # Biome abbreviates long trivia in the CST display. Match comments against the
    # original bytes, using the parser's token spans and trivia order as boundaries.
    patterns: list[bytes] = []
    for piece in re.finditer(rf"(\w+)\(({QUOTED})\)", trivia):
        kind, text = piece.groups()
        if kind == "Comments":
            patterns.append(COMMENT)
        elif kind == "Whitespace":
            patterns.append(SPACE)
        else:
            patterns.append(re.escape(token_bytes(text)))
    return b"".join(b"(" + pattern + b")" for pattern in patterns)


def suppressions(source: bytes, cst: str) -> list[int]:
    lines: set[int] = set()
    end_of_file = False
    previous_end = 0
    for token in TOKEN.finditer(cst):
        start, end = int(token["start"]), int(token["end"])
        if start != previous_end:
            raise RuntimeError("Biome syntax tree has a gap in its source spans")
        previous_end = end
        end_of_file |= token["kind"] == "EOF" and end == len(source)
        leading, trailing = token["leading"], token["trailing"]
        if "Comments(" not in leading and "Comments(" not in trailing:
            continue
        pattern = trivia_pattern(leading) + re.escape(token_bytes(token["text"])) + trivia_pattern(trailing)
        match = re.fullmatch(pattern, source[start:end])
        if match is None:
            raise RuntimeError("Biome token spans did not match the source")
        for group, trivia in enumerate(match.groups(), start=1):
            if trivia.startswith((b"//", b"/*")):
                for directive in SUPPRESSION.finditer(trivia):
                    offset = start + match.start(group) + directive.start()
                    lines.add(sum(1 for _ in LINE_END.finditer(source, 0, offset)) + 1)
    if not end_of_file:
        raise RuntimeError("Biome did not return a complete syntax tree")
    return sorted(lines)


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z"], check=True, capture_output=True)
    tracked = {Path(os.fsdecode(path)) for path in result.stdout.split(b"\0") if path}
    if not any(path.suffix in {".ts", ".tsx"} for path in tracked):
        print("FAIL: No tracked TypeScript sources")
        return 1
    failed = False
    for path in sorted(path for path in tracked if path.suffix in SOURCES):
        source = path.read_bytes()
        if not SUPPRESSION.search(source):
            continue
        result = subprocess.run(["biome", "inspect", "file", f"./{path}"], capture_output=True, text=True, check=False)
        if result.returncode or result.stderr:
            raise RuntimeError(f"{path}: Biome could not inspect source comments")
        for line in suppressions(source, result.stdout):
            print(f"FAIL: {path}:{line}: inline suppression")
            failed = True
    return int(failed)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(2) from error
    except Exception as error:
        print(f"ERROR: could not scan TypeScript suppressions ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
