"""Exercise the inline directive scan offline."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import cast

SCRIPT = Path(__file__).with_name("check.py").resolve()


def run_check(files: dict[str, str], *, with_tools: bool = True) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as temporary:
        repo = Path(temporary)
        _ = subprocess.run(["git", "init", "-q", str(repo)], check=True)
        for name, contents in files.items():
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            _ = path.write_text(contents, encoding="utf-8", errors="surrogateescape")
        _ = subprocess.run(["git", "add", "."], cwd=repo, check=True)
        env = os.environ.copy()
        if not with_tools:
            tools = repo / ".bin"
            tools.mkdir()
            (tools / "git").symlink_to(cast("str", shutil.which("git")))
            env["PATH"] = str(tools)
        return subprocess.run([sys.executable, str(SCRIPT)], cwd=repo, env=env, capture_output=True, text=True, check=False)


SH = "#!/bin/sh\n"


class ShellSuppressionsTests(unittest.TestCase):
    def test_clean_scripts_and_real_source_hints_pass(self) -> None:
        for body in (
            "echo ok\n",
            "# shellcheck is great\n",
            "# shellcheck source=lib/common.sh\n. lib/common.sh\n",
            'echo "no # directive"\n',
        ):
            with self.subTest(body=body):
                result = run_check({"a.sh": SH + body})
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_inline_directives_fail(self) -> None:
        for directive in (
            "# shellcheck disable=SC2086",
            "#shellcheck disable=SC2086",
            "# shellcheck shell=bash",
            "# shellcheck source=/dev/null",
            "# shellcheck enable=all",
            "echo hi # shellcheck disable=SC2086",
            "# ShellCheck disable=SC2086",
        ):
            with self.subTest(directive=directive):
                result = run_check({"a.sh": f"{SH}{directive}\n"})
                self.assertEqual(result.returncode, 1)
                self.assertIn("a.sh:2: inline ShellCheck directive", result.stdout)

    def test_scripts_without_extension_and_in_hidden_directories_are_scanned(self) -> None:
        for name in ("tool", ".github/scripts/a.sh"):
            with self.subTest(name=name):
                result = run_check({name: f"{SH}# shellcheck disable=SC2086\n"})
                self.assertEqual(result.returncode, 1)
                self.assertIn(name, result.stdout)

    def test_only_a_first_line_shebang_marks_a_script_without_extension(self) -> None:
        directive = "#!/bin/sh\n# shellcheck disable=SC2086\n"
        others = {"notes": f"text\n{directive}", "data.bin": f"\0\udcff\n{directive}"}
        self.assertEqual(run_check({"tool": SH, **others}).returncode, 0)
        self.assertIn("no tracked shell scripts", run_check(others).stdout)

    def test_scan_is_line_based_so_here_documents_also_fail(self) -> None:
        result = run_check({"a.sh": f"{SH}cat <<'EOF'\n# shellcheck disable=SC2086\nEOF\n"})
        self.assertEqual(result.returncode, 1)

    def test_listed_exceptions_are_not_scanned(self) -> None:
        files = {"ok.sh": SH, "a.zsh": "# shellcheck disable=SC2086\n", ".please/shell-exceptions.txt": "a.zsh\n"}
        self.assertEqual(run_check(files).returncode, 0)

    def test_missing_scripts_fail(self) -> None:
        self.assertEqual(run_check({"notes.txt": "# shellcheck disable=SC2086\n"}).returncode, 1)

    def test_unreadable_script_is_an_error(self) -> None:
        self.assertEqual(run_check({"a.sh": "\udcff"}).returncode, 2)


if __name__ == "__main__":
    _ = unittest.main()
