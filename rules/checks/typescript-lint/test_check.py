"""Offline tests for the root configuration and Biome lint report."""

import json
import subprocess
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, cast
from unittest.mock import patch

if TYPE_CHECKING:
    from . import check
else:
    import check

CONFIG = """
{
  "formatter": {"indentStyle": "space"},
  "javascript": {"formatter": {"quoteStyle": "single", "semicolons": "asNeeded"}},
  "linter": {
    "rules": {
      "preset": "all",
      "nursery": {"noFloatingPromises": "error", "noMisusedPromises": "error"},
      "style": {
        // Test literals carry context.
        "noMagicNumbers": "off",
        "noTernary": {"level": "off"}, // Keep simple expressions readable.
      }
    }
  }
}
"""


class LintTests(unittest.TestCase):
    def test_reasons_and_trailing_comma(self) -> None:
        with patch("check.Path.read_text", return_value=CONFIG):
            config, undocumented = check.read_config()
        self.assertEqual(check.config_violations(config, undocumented), [])

    def test_previous_rule_comment_and_empty_comment_do_not_count(self) -> None:
        source = (
            CONFIG.replace("// Test literals carry context.", "//")
            .replace('"noMagicNumbers": "off",', '"noMagicNumbers": "warn", // Explain the first rule only.')
            .replace('{"level": "off"}, // Keep simple expressions readable.', '{"level": "off"},')
        )
        with patch("check.Path.read_text", return_value=source):
            config, undocumented = check.read_config()
        self.assertEqual(len(check.config_violations(config, undocumented)), 1)

    def test_weak_preset_fails(self) -> None:
        with patch("check.Path.read_text", return_value=CONFIG.replace('"all"', '"recommended"')):
            config, undocumented = check.read_config()
        self.assertEqual(len(check.config_violations(config, undocumented)), 1)

    def test_invalid_jsonc_is_a_configuration_error(self) -> None:
        with patch("check.Path.read_text", return_value="{invalid"), self.assertRaises(ValueError):
            _ = check.read_config()

    def test_config_must_be_only_at_the_root(self) -> None:
        for files in (b"app.ts\0", b"app.ts\0web/biome.jsonc\0", b"app.ts\0biome.jsonc\0web/biome.json\0"):
            with (
                self.subTest(files=files),
                patch("check.subprocess.run", return_value=subprocess.CompletedProcess([], 0, files)),
                patch("check.Path.is_file", return_value=True),
            ):
                self.assertEqual(check.main(), 1)

    def test_info_finding_in_tracked_hidden_script_fails(self) -> None:
        diagnostics = [{"category": "lint/style/useConsistentTestIt", "location": {"path": ".github/test.mjs", "start": {"line": 1}}}]
        output: dict[str, object] = {"summary": {"changed": 0, "skipped": 0, "unchanged": 2}, "diagnostics": diagnostics}
        with patch("check.subprocess.run", return_value=subprocess.CompletedProcess([], 0, json.dumps(output))) as run:
            self.assertEqual(check.lint([Path("app.ts"), Path(".github/test.mjs")]), 1)
        self.assertIn("./.github/test.mjs", cast("list[str]", run.call_args.args[0]))

    def test_partial_lint_report_is_an_error(self) -> None:
        output: dict[str, object] = {"summary": {"changed": 0, "skipped": 0, "unchanged": 1}, "diagnostics": []}
        with (
            patch("check.subprocess.run", return_value=subprocess.CompletedProcess([], 0, json.dumps(output))),
            self.assertRaises(RuntimeError),
        ):
            _ = check.lint([Path("app.ts"), Path(".github/test.mjs")])


if __name__ == "__main__":
    _ = unittest.main()
