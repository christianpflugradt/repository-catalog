"""Offline tests for source-comment classification and suppression detection."""

import json
import unittest
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from . import check
else:
    import check


class SuppressionTests(unittest.TestCase):
    def test_comment_directives_are_found_even_past_the_cst_preview(self) -> None:
        for directive in (
            "@ts-ignore",
            "@ts-expect-error",
            "@ts-nocheck",
            "biome-ignore",
            "biome-ignore-all",
            "biome-ignore-start",
            "eslint-disable",
            "eslint-disable-next-line",
            "@public",
            "@internal",
            "@alias",
            "@beta",
            "@lintignore",
        ):
            with self.subTest(directive=directive):
                source = f"/* a long comment whose preview is abbreviated\n * {directive} */\n".encode()
                tree = f'  0: EOF@0..{len(source)} "" [Comments("/* a long comment who ..."), Newline("\\n")] []'
                self.assertEqual(check.suppressions(source, tree), [2])

    def test_string_template_regex_and_jsx_text_are_not_comments(self) -> None:
        for token in ('"@ts-ignore"', '"@public"', "`/* biome-ignore */`", r"/eslint-disable\//", "// @ts-nocheck"):
            with self.subTest(token=token):
                value = json.dumps(token)
                length = len(token)
                tree = f'  0: TOKEN@0..{length} {value} [] []\n  1: EOF@{length}..{length} "" [] []'
                self.assertEqual(check.suppressions(token.encode(), tree), [])

    def test_trailing_comment_after_a_unicode_string_uses_byte_offsets(self) -> None:
        source = '"é" /* eslint-disable */'.encode()
        tree = f'  0: JS_STRING_LITERAL@0..{len(source)} "\\"é\\"" [] [Whitespace(" "), Comments("/* eslint-disable */")]\n'
        tree += f'  1: EOF@{len(source)}..{len(source)} "" [] []'
        self.assertEqual(check.suppressions(source, tree), [1])

    def test_incomplete_cst_is_an_error(self) -> None:
        with self.assertRaises(RuntimeError):
            _ = check.suppressions(b"// @ts-ignore", "")


if __name__ == "__main__":
    _ = unittest.main()
