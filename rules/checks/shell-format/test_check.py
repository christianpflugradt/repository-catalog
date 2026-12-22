"""Exercise shfmt verdicts and the EditorConfig policy offline."""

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


EDITORCONFIG = "root = true\n[*]\nindent_style = space\nindent_size = 2\nshell_variant = posix\nsimplify = true\n"
FORMATTED = "#!/bin/sh\nif true; then\n  echo ok\nfi\n"
UNFORMATTED = "#!/bin/sh\nif true; then\necho ok\n      fi\n"


class ShellFormatTests(unittest.TestCase):
    def test_formatted_scripts_pass_in_any_location(self) -> None:
        files = {"a.sh": FORMATTED, "tool": FORMATTED, ".github/scripts/b.sh": FORMATTED, ".editorconfig": EDITORCONFIG}
        result = run_check(files)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_only_a_first_line_shebang_marks_a_script_without_extension(self) -> None:
        others = {"notes": "text\n#!/bin/sh\n      echo\n", "data.bin": "\0\udcff\n#!/bin/sh\n      echo\n", ".editorconfig": EDITORCONFIG}
        self.assertEqual(run_check({"tool": FORMATTED, **others}).returncode, 0)
        self.assertIn("no tracked shell scripts", run_check(others).stdout)

    def test_differences_fail_and_are_shown(self) -> None:
        for name in ("a.sh", "tool", ".github/scripts/b.sh"):
            with self.subTest(name=name):
                result = run_check({"ok.sh": FORMATTED, name: UNFORMATTED, ".editorconfig": EDITORCONFIG})
                self.assertEqual(result.returncode, 1)
                self.assertIn("+  echo ok", result.stdout)

    def test_posix_dialect_and_simplification_apply_to_every_script(self) -> None:
        for name in ("a.sh", "tool"):
            with self.subTest(name=name):
                result = run_check({name: "#!/bin/sh\necho $(($x))\n", ".editorconfig": EDITORCONFIG})
                self.assertEqual(result.returncode, 1)
                self.assertIn("+echo $((x))", result.stdout)
        self.assertEqual(run_check({"a.sh": "#!/bin/sh\necho $((x))\n", ".editorconfig": EDITORCONFIG}).returncode, 0)

    def test_editorconfig_violations_fail(self) -> None:
        for config, message in (
            (None, "missing .editorconfig"),
            ("root = true\n[*]\nsimplify = true\n", "set shell_variant = posix"),
            ("root = true\n[*]\nshell_variant = posix\n", "set simplify = true"),
            ("root = true\n[*]\nshell_variant = bash\nsimplify = true\n", "set shell_variant = posix"),
            ("root = true\n[*.sh]\nshell_variant = posix\nsimplify = true\n", "set shell_variant = posix"),
        ):
            with self.subTest(config=config):
                files = {"a.sh": FORMATTED, **({".editorconfig": config} if config is not None else {})}
                result = run_check(files)
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stdout)

    def test_listed_exceptions_are_not_checked(self) -> None:
        files = {"ok.sh": FORMATTED, "a.zsh": "print  $1\n", ".editorconfig": EDITORCONFIG, ".please/shell-exceptions.txt": "a.zsh\n"}
        self.assertEqual(run_check(files).returncode, 0)

    def test_missing_scripts_fail(self) -> None:
        self.assertEqual(run_check({".editorconfig": EDITORCONFIG}).returncode, 1)

    def test_syntax_errors_and_missing_tool_are_errors(self) -> None:
        self.assertEqual(run_check({"a.sh": "#!/bin/sh\nif [\n", ".editorconfig": EDITORCONFIG}).returncode, 2)
        self.assertEqual(run_check({"a.sh": FORMATTED, ".editorconfig": EDITORCONFIG}, with_tools=False).returncode, 2)


if __name__ == "__main__":
    _ = unittest.main()
