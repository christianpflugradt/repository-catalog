"""HEAD snapshot contents, findings and technical failures of secret-scan."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import final, override

ENVIRONMENT = {
    **{k: v for k, v in os.environ.items() if not k.startswith(("PLEASE_", "GITLEAKS_"))},
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "PYTHONDONTWRITEBYTECODE": "1",
}
ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "rules/checks/secret-scan/check.py"
# Assembled at runtime so that this file does not contain a detectable credential.
SECRET = "ghp_" + "1a2B3c4D5e6F7g8H9i0J1k2L3m4N5o6P7q8R"


@final
class HeadSnapshotTests(unittest.TestCase):
    repo: Path = Path()

    @override
    def setUp(self) -> None:
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="secret-scan-tests-")))
        _ = self.git("init", "--quiet", "--initial-branch=main")

    def git(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false", *args],
            cwd=self.repo,
            env=ENVIRONMENT,
            capture_output=True,
            text=True,
            check=True,
        )

    def commit(self) -> None:
        _ = self.git("add", ".")
        _ = self.git("commit", "--quiet", "-m", "test: record")

    def run_rule(self, expected: int) -> subprocess.CompletedProcess[str]:
        context = self.repo / ".git" / "context.json"
        _ = context.write_text(json.dumps({"execution_point": "pre-push"}))
        result = subprocess.run(
            [sys.executable, str(SCRIPT), str(context)], cwd=self.repo, env=ENVIRONMENT, capture_output=True, text=True, check=False
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        self.assertNotIn(SECRET, result.stdout + result.stderr)
        return result

    def test_clean_tree_passes(self) -> None:
        _ = (self.repo / "README").write_text("Consumer\n")
        (self.repo / "src").mkdir()
        _ = (self.repo / "src" / "run.sh").write_text("echo ok\n")
        (self.repo / "src" / "run.sh").chmod(0o755)
        self.commit()
        self.assertIn("PASS", self.run_rule(0).stdout)

    def test_secret_in_regular_file_fails_with_file_and_detector(self) -> None:
        _ = (self.repo / "app.env.txt").write_text(f"token = {SECRET}\n")
        self.commit()
        self.assertIn("FAIL: 'app.env.txt': 'github-pat'", self.run_rule(1).stdout)

    def test_secret_in_executable_file_fails(self) -> None:
        script = self.repo / "deploy.sh"
        _ = script.write_text(f"export TOKEN={SECRET}\n")
        script.chmod(0o755)
        self.commit()
        self.assertIn("'deploy.sh'", self.run_rule(1).stdout)

    def test_uncommitted_secret_is_outside_head(self) -> None:
        _ = (self.repo / "README").write_text("Consumer\n")
        self.commit()
        _ = (self.repo / "later.txt").write_text(SECRET)
        self.assertIn("PASS", self.run_rule(0).stdout)

    def test_symlink_is_skipped(self) -> None:
        _ = (self.repo / "README").write_text("Consumer\n")
        (self.repo / "link").symlink_to(SECRET)
        self.commit()
        self.assertIn("PASS", self.run_rule(0).stdout)

    def test_unsupported_entry_is_an_error(self) -> None:
        _ = (self.repo / "README").write_text("Consumer\n")
        self.commit()
        _ = self.git("update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},module")
        _ = self.git("commit", "--quiet", "-m", "test: add submodule entry")
        self.assertIn("unsupported commit entry 'module'", self.run_rule(2).stderr)

    def test_missing_head_is_an_error(self) -> None:
        _ = self.run_rule(2)


if __name__ == "__main__":
    _ = unittest.main()
