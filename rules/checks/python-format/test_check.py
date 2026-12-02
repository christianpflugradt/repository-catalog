"""Exercise Ruff formatting verdicts offline."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import cast

SCRIPT = Path(__file__).with_name("check.py").resolve()


class PythonFormatTests(unittest.TestCase):
    def run_check(self, source: str, *, config: str = "", with_tool: bool = True) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            _ = subprocess.run(["git", "init", "-q", str(repo)], check=True)
            script = repo / "-script with spaces.py"
            _ = script.write_text(source, encoding="utf-8")
            _ = (repo / ".ruff.toml").write_text(config, encoding="utf-8")
            _ = (repo / "untracked.py").write_text("value=1\n", encoding="utf-8")
            _ = subprocess.run(["git", "add", "--", script.name], cwd=repo, check=True)
            env = os.environ.copy()
            if not with_tool:
                tools = repo / "bin"
                tools.mkdir()
                (tools / "git").symlink_to(cast("str", shutil.which("git")))
                env["PATH"] = str(tools)
            result = subprocess.run([sys.executable, str(SCRIPT)], cwd=repo, env=env, capture_output=True, text=True, check=False)
            self.assertEqual(script.read_text(encoding="utf-8"), source)
            return result

    def test_only_tracked_sources_are_checked(self) -> None:
        result = self.run_check("value = 1\n")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result = self.run_check("value=1\n")
        self.assertIn("-script with spaces.py", result.stdout)
        self.assertEqual(result.returncode, 1)

    def test_invalid_config_and_missing_tool_are_errors(self) -> None:
        self.assertEqual(self.run_check("value = 1\n", config="[broken").returncode, 2)
        self.assertEqual(self.run_check("value = 1\n", with_tool=False).returncode, 2)


if __name__ == "__main__":
    _ = unittest.main()
