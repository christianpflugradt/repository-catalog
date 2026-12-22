"""Exercise ShellCheck verdicts and the configuration policy offline."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from . import check
else:
    import check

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


SH = "#!/bin/sh\necho ok\n"
RC = "shell=sh\nenable=all\n"


DOC = Path(__file__).resolve().parents[3] / "docs" / "shell.md"


def documented_command(rule: str) -> str:
    """Return the fenced block directly under the Rule's lint task heading."""
    pattern = rf"^### Lint task: {rule}\n\n```sh\n(.*?)\n```$"
    match = re.search(pattern, DOC.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL)
    if match is None:
        raise AssertionError(f"{DOC} documents no lint task for {rule}")
    return match.group(1)


class ShellLintTests(unittest.TestCase):
    def test_valid_repository_passes(self) -> None:
        for files in (
            {"a.sh": SH, ".shellcheckrc": RC},
            {"tool": SH, ".github/scripts/a.sh": SH, ".shellcheckrc": RC},
            {"a.sh": SH, "gradlew": "#!/bin/sh\necho $1\n", ".shellcheckrc": RC},
            {"a.sh": SH, ".shellcheckrc": f"{RC}# Quoting is intended.\ndisable=SC2086\n"},
            {"a.sh": SH, ".shellcheckrc": f"{RC}disable=SC2086 # Quoting is intended.\n"},
        ):
            with self.subTest(files=sorted(files)):
                result = run_check(files)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_only_a_first_line_shebang_marks_a_script_without_extension(self) -> None:
        others = {"notes": "text\n#!/bin/sh\necho $1\n", "data.bin": "\0\udcff\n#!/bin/sh\necho $1\n", ".shellcheckrc": RC}
        self.assertEqual(run_check({"tool": SH, **others}).returncode, 0)
        self.assertIn("no tracked shell scripts", run_check(others).stdout)

    def test_findings_fail_in_any_script(self) -> None:
        for name in ("a.sh", "tool", ".github/scripts/b.sh"):
            with self.subTest(name=name):
                result = run_check({"ok.sh": SH, name: "#!/bin/sh\necho $1\n", ".shellcheckrc": RC})
                self.assertEqual(result.returncode, 1)
                self.assertIn("SC2086", result.stdout)

    def test_optional_checks_and_shell_dialect_are_applied(self) -> None:
        result = run_check({"a.sh": '#!/bin/sh\nvalue=1\necho "$value"\n', ".shellcheckrc": RC})
        self.assertEqual(result.returncode, 1)
        self.assertIn("SC2250", result.stdout)
        result = run_check({"a.sh": "#!/bin/sh\ntest -a x\n[[ -n x ]]\n", ".shellcheckrc": RC})
        self.assertIn("SC3010", result.stdout)

    def test_configuration_violations_fail(self) -> None:
        for rc, message in (
            (None, "missing .shellcheckrc"),
            ("enable=all\n", "set shell=sh"),
            ("shell=sh\n", "set enable=all"),
            ("shell=bash\nenable=all\n", "set shell=sh"),
            (f"{RC}disable=SC2086\n", ".shellcheckrc:3: each disable needs a reason in a comment"),
            (f"{RC}#\ndisable=SC2086\n", ".shellcheckrc:4: each disable needs a reason in a comment"),
            (f"{RC}# Reason\n\ndisable=SC2086\n", ".shellcheckrc:5: each disable needs a reason in a comment"),
        ):
            with self.subTest(rc=rc):
                files = {"a.sh": SH, **({".shellcheckrc": rc} if rc is not None else {})}
                result = run_check(files)
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stdout)

    def test_nested_configuration_fails(self) -> None:
        result = run_check({"a.sh": SH, ".shellcheckrc": RC, "sub/.shellcheckrc": RC})
        self.assertEqual(result.returncode, 1)
        self.assertIn("sub/.shellcheckrc: use only the root", result.stdout)

    def test_listed_exceptions_are_not_analysed(self) -> None:
        files = {"ok.sh": SH, "a.zsh": "print $1\n", ".shellcheckrc": RC, ".please/shell-exceptions.txt": "a.zsh\n"}
        self.assertEqual(run_check(files).returncode, 0)

    def test_missing_scripts_fail(self) -> None:
        self.assertEqual(run_check({".shellcheckrc": RC}).returncode, 1)

    def test_invalid_configuration_and_missing_tool_are_errors(self) -> None:
        self.assertEqual(run_check({"a.sh": SH, ".shellcheckrc": f"{RC}source-path\n"}).returncode, 2)
        self.assertEqual(run_check({"a.sh": SH, ".shellcheckrc": RC}, with_tools=False).returncode, 2)

    def test_lint_task_documents_the_shellcheck_command(self) -> None:
        command = documented_command("shell-lint")
        self.assertIn(f"env -u SHELLCHECK_OPTS xargs -0 -r {' '.join(check.SHELLCHECK)}", command)
        self.assertIn(str(check.EXCEPTIONS_FILE), command)


if __name__ == "__main__":
    _ = unittest.main()
