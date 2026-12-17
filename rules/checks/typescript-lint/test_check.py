"""Offline tests for the comparison with the shared definition and the Biome lint report."""

import json
import re
import subprocess
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, cast
from unittest.mock import patch

if TYPE_CHECKING:
    from . import check
else:
    import check

EXCEPTION = """
    {
      // The generator owns this code.
      "includes": ["src/generated/**"],
      "linter": {"rules": {"style": {"useNamingConvention": "off"}}},
    },
"""


def violations(source: str) -> list[str]:
    shared, _ = check.read_config(check.SHARED)
    with patch("check.Path.read_text", return_value=source):
        config, unexplained = check.read_config(check.CONFIG)
    return check.config_violations(config, shared, unexplained)


def with_overrides(extra: str) -> str:
    source = check.SHARED.read_text(encoding="utf-8")
    end = source.rindex("]")
    return f"{source[:end].rstrip()},{extra}{source[end:]}"


DOC = Path(__file__).resolve().parents[3] / "docs" / "typescript.md"


def documented_command(rule: str) -> str:
    """Return the fenced block directly under the Rule's lint task heading."""
    pattern = rf"^### Lint task: {rule}\n\n```sh\n(.*?)\n```$"
    match = re.search(pattern, DOC.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL)
    if match is None:
        raise AssertionError(f"{DOC} documents no lint task for {rule}")
    return match.group(1)


class LintTests(unittest.TestCase):
    def test_shared_definition_with_local_parts_passes(self) -> None:
        source = with_overrides(EXCEPTION).replace('"formatter": {', '"files": {"includes": ["**"]}, // Everything.\n"formatter": {', 1)
        self.assertEqual(violations(source), [])

    def test_changed_and_added_settings_fail(self) -> None:
        source = check.SHARED.read_text(encoding="utf-8").replace('"noVar": "error"', '"noVar": "off"')
        self.assertEqual(violations(source), ["biome.jsonc: linter.rules.suspicious.noVar differs from the shared definition"])
        self.assertEqual(len(violations(source.replace("{", '{"extends": ["./other.jsonc"],', 1))), 2)

    def test_changed_shared_override_fails(self) -> None:
        source = check.SHARED.read_text(encoding="utf-8").replace('"**/*.config.*"', '"**/*.config.*", "src/**"')
        self.assertEqual(len(violations(source)), 1)

    def test_local_overrides_are_limited_and_only_disable_rules(self) -> None:
        self.assertEqual(len(violations(with_overrides(EXCEPTION * 4))), 1)
        self.assertEqual(len(violations(with_overrides(EXCEPTION.replace('"off"', '"warn"')))), 1)
        self.assertEqual(len(violations(with_overrides(EXCEPTION.replace('"linter"', '"formatter": {}, "linter"')))), 1)
        patterns = '"includes": ["a.ts", "b.ts", "c.ts", "d.ts"]'
        self.assertEqual(len(violations(with_overrides(EXCEPTION.replace('"includes": ["src/generated/**"]', patterns)))), 1)

    def test_local_override_needs_a_reason(self) -> None:
        self.assertEqual(len(violations(with_overrides(EXCEPTION.replace("// The generator owns this code.", "//")))), 1)

    def test_invalid_jsonc_is_a_configuration_error(self) -> None:
        with patch("check.Path.read_text", return_value="{invalid"), self.assertRaises(ValueError):
            _ = check.read_config(check.CONFIG)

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

    def test_lint_task_documents_the_biome_command(self) -> None:
        command = documented_command("typescript-lint")
        self.assertIn(" ".join(check.BIOME), command)
        for suffix in check.SOURCES:
            self.assertIn(f"'*{suffix}'", command)


if __name__ == "__main__":
    _ = unittest.main()
