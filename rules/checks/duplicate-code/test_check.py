"""Offline behavior checks for source selection, exceptions and PMD reports."""

import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast

SCRIPT = Path(__file__).with_name("check.py").resolve()
EXCEPTIONS = ".please/duplication-exceptions.txt"
TWO_SOURCES = ["0.py", "1.py"]
CODE = "value = 1\n" * 10


def run_check(
    files: dict[str, str], classified: list[str] | None = None, locations: tuple[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    with TemporaryDirectory() as work:
        repo = Path(work)
        _ = subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        for name, contents in files.items():
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            _ = path.write_text(contents, encoding="utf-8")
        _ = subprocess.run(["git", "add", "--force", "."], cwd=repo, check=True)
        tools = repo / "bin"
        tools.mkdir()
        (tools / "git").symlink_to(cast("str", shutil.which("git")))
        if classified is not None:
            reported = "".join(f"<file path='$root/{name}' totalNumberOfTokens='3'/>" for name in classified)
            clone = ""
            if locations:
                first, second = locations
                clone = (
                    f"<duplication lines='5' tokens='75'><file path='$root/{first}' line='1'/>"
                    f"<file path='$root/{second}' line='9'/></duplication>"
                )
            pmd = tools / "pmd"
            _ = pmd.write_text(
                f"""#!/bin/sh
[ "$*" = "cpd --language python --minimum-tokens 75 --format xml --file-list sources.txt" ] || exit 5
list=$(while IFS= read -r line || [ -n "$line" ]; do printf '%s ' "$line"; done < sources.txt)
[ "$list" = "0.py 1.py " ] || exit 5
root=$(pwd -P)
printf '%s\\n' "<pmd-cpd xmlns='https://pmd-code.org/schema/cpd-report'>{reported}{clone}</pmd-cpd>"
exit {4 if locations else 0}
""",
                encoding="utf-8",
            )
            pmd.chmod(0o755)
        return subprocess.run(
            [sys.executable, str(SCRIPT)], cwd=repo, env={"PATH": str(tools)}, capture_output=True, text=True, check=False
        )


class DuplicateCodeTest(unittest.TestCase):
    def test_duplicates_between_files_include_hidden_paths(self) -> None:
        result = run_check({".github/scripts/with, comma.py": CODE, "visible.py": CODE}, TWO_SOURCES, ("0.py", "1.py"))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("'.github/scripts/with, comma.py':1", result.stdout)
        self.assertIn("'visible.py':9", result.stdout)

    def test_duplicate_within_one_file(self) -> None:
        result = run_check({"a.py": CODE, "b.py": CODE}, TWO_SOURCES, ("0.py", "0.py"))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("'a.py':1, 'a.py':9", result.stdout)

    def test_below_threshold_sources_pass(self) -> None:
        result = run_check({"a.py": "a = 1\n", "b.py": "b = 2\n"}, TWO_SOURCES)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_empty_and_incomplete_reports_are_errors(self) -> None:
        for files in ([], ["0.py"], ["0.py", "0.py"]):
            with self.subTest(files=files):
                result = run_check({"a.py": CODE, "b.py": CODE}, files)
                self.assertEqual(result.returncode, 2)
                self.assertIn("did not account for every input", result.stderr)

    def test_repositories_without_supported_source_pass(self) -> None:
        self.assertEqual(run_check({}).returncode, 0)
        self.assertEqual(run_check({"one.md": CODE, "two.md": CODE}).returncode, 0)

    def test_excepted_sources_pass(self) -> None:
        files = {
            "fixtures/one.py": CODE,
            "fixtures/two.py": CODE,
            "example.py": CODE,
            EXCEPTIONS: "# Independent fixtures\nfixtures/\n# Deliberate example\nexample.py\n",
        }
        self.assertEqual(run_check(files).returncode, 0)

    def test_stale_exception_fails(self) -> None:
        result = run_check({EXCEPTIONS: "# Old fixture\ndeleted.py\n"})
        self.assertEqual(result.returncode, 1)
        self.assertIn("matches no tracked source", result.stdout)

    def test_invalid_exceptions_are_errors(self) -> None:
        for entry in ("fixtures", "fixtures/*.py", "../example.py"):
            with self.subTest(entry=entry):
                result = run_check({"fixtures/example.py": CODE, EXCEPTIONS: f"# A fixture\n{entry}\n"})
                self.assertEqual(result.returncode, 2)
                self.assertIn(EXCEPTIONS, result.stderr)

    def test_missing_pmd_exits_with_error(self) -> None:
        result = run_check({"a.py": CODE})
        self.assertEqual(result.returncode, 2)
        self.assertIn("PMD CPD is missing", result.stderr)


if __name__ == "__main__":
    _ = unittest.main()
