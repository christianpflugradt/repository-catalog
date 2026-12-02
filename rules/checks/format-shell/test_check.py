"""Offline tests for the shell formatting rule: verdicts and exit codes in temporary Git repositories."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("check.py")
FORMATTED = "#!/bin/sh\nif true; then\n  echo ok\nfi\n"
UNFORMATTED = "#!/bin/sh\nif true; then\necho ok\n      fi\n"


class FormatShellTests(unittest.TestCase):
    def run_check(self, files: dict[str, str], path: str | None = None) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory(prefix="format-shell-") as temporary:
            repo = Path(temporary)
            _ = subprocess.run(["git", "init", "--quiet"], cwd=repo, check=True)
            _ = (repo / ".editorconfig").write_text("root = true\n[*]\nindent_style = space\nindent_size = 2\n")
            for name, text in files.items():
                _ = (repo / name).write_text(text)
            _ = subprocess.run(["git", "add", "."], cwd=repo, check=True)
            env = {**os.environ, "PATH": path} if path else None
            return subprocess.run(["python3", "-B", str(SCRIPT)], cwd=repo, env=env, capture_output=True, text=True, check=False)

    def test_verdicts(self) -> None:
        self.assertEqual(self.run_check({}).returncode, 0)
        self.assertEqual(self.run_check({"a.sh": FORMATTED}).returncode, 0)
        self.assertEqual(self.run_check({"a.sh": UNFORMATTED}).returncode, 1)

    def test_syntax_errors_and_missing_tool_are_errors(self) -> None:
        self.assertEqual(self.run_check({"a.sh": "#!/bin/sh\nif [\n"}).returncode, 2)
        with tempfile.TemporaryDirectory(prefix="format-shell-bin-") as bin_dir:
            for tool in ("python3", "git"):
                found = subprocess.run(["which", tool], capture_output=True, text=True, check=False).stdout.strip()
                (Path(bin_dir) / tool).symlink_to(found)
            self.assertEqual(self.run_check({"a.sh": FORMATTED}, path=bin_dir).returncode, 2)


if __name__ == "__main__":
    _ = unittest.main()
