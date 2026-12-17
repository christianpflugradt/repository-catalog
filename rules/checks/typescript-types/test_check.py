"""Offline tests for resolved compiler flags, verdicts and file coverage."""

import re
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from subprocess import CompletedProcess
from typing import TYPE_CHECKING
from unittest.mock import call, patch

if TYPE_CHECKING:
    from . import check
else:
    import check

PROJECT = Path("web/tsconfig.json")
TSC = Path("/repo/node_modules/.bin/tsc")
BUILD_INFO = Path("/temp/tsconfig.tsbuildinfo")


DOC = Path(__file__).resolve().parents[3] / "docs" / "typescript.md"


def documented_command(rule: str) -> str:
    """Return the fenced block directly under the Rule's lint task heading."""
    pattern = rf"^### Lint task: {rule}\n\n```sh\n(.*?)\n```$"
    match = re.search(pattern, DOC.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL)
    if match is None:
        raise AssertionError(f"{DOC} documents no lint task for {rule}")
    return match.group(1)


class TypeTests(unittest.TestCase):
    def test_resolved_flags_are_checked_at_every_config(self) -> None:
        listing = CompletedProcess([], 0, b"web/tsconfig.json\0api/tsconfig.json\0web/app.ts\0api/service.ts\0")
        options: dict[str, object] = dict.fromkeys(check.REQUIRED_OPTIONS, True)
        with (
            patch("check.subprocess.run", return_value=listing),
            patch("check.compiler", return_value=TSC) as find_compiler,
            patch("check.compiler_options", side_effect=[options, {**options, "noImplicitReturns": False}]),
            patch("check.check_project", return_value=({Path("web/app.ts").resolve(), Path("api/service.ts").resolve()}, False)),
        ):
            self.assertEqual(check.main(), 1)
        self.assertEqual(find_compiler.call_args_list, [call(Path("api/tsconfig.json")), call(PROJECT)])

    def test_hidden_source_must_appear_in_compiler_output(self) -> None:
        listing = CompletedProcess([], 0, b"web/tsconfig.json\0web/app.ts\0.github/script.ts\0")
        options: dict[str, object] = dict.fromkeys(check.REQUIRED_OPTIONS, True)
        covered = {Path("web/app.ts").resolve(), Path(".github/script.ts").resolve()}
        with (
            patch("check.subprocess.run", return_value=listing),
            patch("check.compiler", return_value=TSC),
            patch("check.compiler_options", return_value=options),
            patch("check.check_project", side_effect=[({Path("web/app.ts").resolve()}, False), (covered, False)]),
        ):
            self.assertEqual(check.main(), 2)
            self.assertEqual(check.main(), 0)

    def test_type_error_is_distinct_from_configuration_error(self) -> None:
        output = "app.ts(1,7): error TS2322: Type mismatch.\n/repo/web/app.ts\n"
        with patch("check.run", return_value=CompletedProcess([], 2, output, "")):
            paths, failed = check.check_project(PROJECT, TSC, {}, BUILD_INFO)
        self.assertEqual(paths, {Path("/repo/web/app.ts")})
        self.assertTrue(failed)
        with (
            patch("check.run", return_value=CompletedProcess([], 1, "tsconfig.json(2,2): error TS5023: Unknown option.", "")),
            self.assertRaises(RuntimeError),
        ):
            _ = check.compiler_options(PROJECT, TSC)

    def test_missing_local_installation_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, chdir(temporary), self.assertRaises(RuntimeError):
            _ = check.compiler(PROJECT)

    def test_lint_task_documents_the_tsc_command(self) -> None:
        command = documented_command("typescript-types")
        self.assertIn(" ".join(check.tsc_command("tsc", "tsconfig.json", *check.CHECK)), command)


if __name__ == "__main__":
    _ = unittest.main()
