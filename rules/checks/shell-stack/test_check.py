"""Exercise the shell stack verdicts offline."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("check.py").resolve()


def run_check(files: dict[str, str]) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as temporary:
        repo = Path(temporary)
        _ = subprocess.run(["git", "init", "-q", str(repo)], check=True)
        for name, contents in files.items():
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            _ = path.write_text(contents, encoding="utf-8", errors="surrogateescape")
        _ = subprocess.run(["git", "add", "."], cwd=repo, check=True)
        return subprocess.run([sys.executable, str(SCRIPT)], cwd=repo, capture_output=True, text=True, check=False)


SH = "#!/bin/sh\necho ok\n"


class ShellStackTests(unittest.TestCase):
    def verdict(self, files: dict[str, str]) -> subprocess.CompletedProcess[str]:
        return run_check(files)

    def test_valid_repositories_pass(self) -> None:
        for files in (
            {"a.sh": SH},
            {"bin/tool": SH},
            {"a.sh": "#!/usr/bin/env sh\n"},
            {".github/scripts/a.sh": SH},
            {"a.sh": SH, "gradlew": "#!/usr/bin/env bash\n"},
            {"a.sh": SH, "run.bash": "echo\n", "notes.txt": "text\n"},
        ):
            with self.subTest(files=sorted(files)):
                result = self.verdict(files)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_only_a_first_line_shebang_marks_a_script_without_extension(self) -> None:
        others = {"notes": "text\n#!/bin/bash\n", "data.bin": "\0\udcff\n#!/bin/bash\n"}
        self.assertEqual(self.verdict({"tool": SH, **others}).returncode, 0)
        self.assertIn("no tracked shell scripts", self.verdict(others).stdout)

    def test_symlinked_scripts_without_extension_are_discovered(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            _ = subprocess.run(["git", "init", "-q", str(repo)], check=True)
            _ = (repo / "target").write_text("#!/bin/bash\n", encoding="utf-8")
            (repo / "link").symlink_to("target")
            _ = subprocess.run(["git", "add", "link"], cwd=repo, check=True)
            result = subprocess.run([sys.executable, str(SCRIPT)], cwd=repo, capture_output=True, text=True, check=False)
        self.assertIn("'link' needs the shebang", result.stdout)

    def test_missing_scripts_fail(self) -> None:
        for files in ({}, {"notes.txt": "text\n"}, {"gradlew": "#!/bin/sh\n"}):
            with self.subTest(files=sorted(files)):
                result = self.verdict(files)
                self.assertEqual(result.returncode, 1)
                self.assertIn("no tracked shell scripts", result.stdout)

    def test_other_shells_and_missing_shebangs_fail(self) -> None:
        for name, contents in (
            ("a.sh", "echo\n"),
            ("a.sh", "#!/bin/bash\n"),
            ("tool", "#!/usr/bin/env bash\n"),
            ("tool", "#!/usr/bin/env -S zsh -f\n"),
            ("tool", "#! /bin/dash\n"),
            ("a.zsh", "echo\n"),
        ):
            with self.subTest(name=name, contents=contents):
                result = self.verdict({"ok.sh": SH, name: contents} if name != "ok.sh" else {name: contents})
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"'{name}' needs the shebang", result.stdout)

    def test_listed_exceptions_are_skipped(self) -> None:
        files = {"ok.sh": SH, "a.zsh": "echo\n", "tool": "#!/bin/bash\n", ".please/shell-exceptions.txt": "# reason\n\na.zsh\ntool\n"}
        result = self.verdict(files)
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_wildcard_and_stale_exceptions_fail(self) -> None:
        for entry, reason in (("*.zsh", "wildcards"), ("missing.zsh", "not a tracked script"), ("ok.sh", "not a tracked script")):
            with self.subTest(entry=entry):
                result = self.verdict({"ok.sh": SH, "a.zsh": "echo\n", ".please/shell-exceptions.txt": f"a.zsh\n{entry}\n"})
                self.assertEqual(result.returncode, 1)
                self.assertIn(reason, result.stdout)


if __name__ == "__main__":
    _ = unittest.main()
