"""Snapshot and outgoing-commit coverage of secret-scan."""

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
class SecretScanTests(unittest.TestCase):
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

    def commit(self) -> str:
        _ = self.git("add", ".")
        _ = self.git("commit", "--quiet", "-m", "test: record")
        return self.git("rev-parse", "HEAD").stdout.strip()

    def run_rule(self, expected: int, *updates: dict[str, object]) -> subprocess.CompletedProcess[str]:
        context = self.repo / ".git" / "context.json"
        data: dict[str, object] = {"execution_point": "pre-push"}
        if updates:
            data["push"] = {"remote": "origin", "updates": updates}
        _ = context.write_text(json.dumps(data))
        result = subprocess.run(
            [sys.executable, str(SCRIPT), str(context)], cwd=self.repo, env=ENVIRONMENT, capture_output=True, text=True, check=False
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        self.assertNotIn(SECRET, result.stdout + result.stderr)
        return result

    def clean_commit(self) -> str:
        _ = (self.repo / "README").write_text("Consumer\n")
        return self.commit()

    def add_and_remove_secret(self) -> tuple[str, str]:
        token = self.repo / "token.txt"
        _ = token.write_text(f"token = {SECRET}\n")
        leak = self.commit()
        token.unlink()
        return leak, self.commit()

    def test_removed_secret_in_pushed_update_fails(self) -> None:
        remote = self.clean_commit()
        _, tip = self.add_and_remove_secret()
        result = self.run_rule(
            1, {"kind": "update", "local_sha": tip, "remote_sha": remote, "range_available": True, "commits": [], "omitted_commits": 2}
        )
        self.assertIn("FAIL: 'token.txt': 'github-pat'", result.stdout)

    def test_secret_only_in_remote_history_passes(self) -> None:
        _ = self.clean_commit()
        leak, tip = self.add_and_remove_secret()
        _ = self.run_rule(0, {"kind": "update", "local_sha": tip, "remote_sha": leak, "range_available": True})
        _ = self.run_rule(0, {"kind": "create", "local_sha": tip, "range_available": True, "commits": [tip], "omitted_commits": 0})

    def test_pushed_branch_other_than_head_is_scanned(self) -> None:
        _ = self.clean_commit()
        _ = self.git("switch", "--quiet", "-c", "outgoing")
        leak, tip = self.add_and_remove_secret()
        _ = self.git("switch", "--quiet", "main")
        _ = self.run_rule(
            1,
            {"kind": "delete", "range_available": False},
            {"kind": "create", "local_sha": tip, "range_available": True, "commits": [tip, leak], "omitted_commits": 0},
        )

    def test_truncated_create_recovers_omitted_commits(self) -> None:
        remote = self.clean_commit()
        _ = self.git("update-ref", "refs/remotes/origin/main", remote)
        _, tip = self.add_and_remove_secret()
        _ = self.run_rule(1, {"kind": "create", "local_sha": tip, "range_available": True, "commits": [tip], "omitted_commits": 1})

    def test_push_uses_ignore_file_from_pushed_tip(self) -> None:
        remote = self.clean_commit()
        _, tip = self.add_and_remove_secret()
        ignore = self.repo / ".gitleaksignore"
        _ = ignore.write_text("token.txt:github-pat:1\n")
        update: dict[str, object] = {"kind": "update", "local_sha": tip, "remote_sha": remote, "range_available": True}
        _ = self.run_rule(1, update)
        update["local_sha"] = self.commit()
        ignore.unlink()
        _ = self.run_rule(0, update)

    def test_push_uses_configuration_from_pushed_tip(self) -> None:
        remote = self.clean_commit()
        _, tip = self.add_and_remove_secret()
        config = self.repo / ".gitleaks.toml"
        _ = config.write_text('[extend]\nuseDefault = true\n\n[[allowlists]]\npaths = ["token[.]txt"]\n')
        update: dict[str, object] = {"kind": "update", "local_sha": tip, "remote_sha": remote, "range_available": True}
        _ = self.run_rule(1, update)
        update["local_sha"] = self.commit()
        config.unlink()
        _ = self.run_rule(0, update)

    def test_unavailable_range_with_missing_remote_tip_advises_fetch(self) -> None:
        tip = self.clean_commit()
        remote = "1" * 40
        ref = "refs/heads/main"
        result = self.run_rule(2, {"kind": "update", "local_sha": tip, "remote_sha": remote, "remote_ref": ref, "range_available": False})
        self.assertIn(f"ERROR: pushed commit range is unavailable for {ref!a} (pushed {tip}, remote {remote})", result.stderr)
        self.assertIn("The remote tip is missing locally. Fetch the remote and retry the push.", result.stderr)

    def test_unavailable_range_with_pushed_tip_behind_remote_advises_integration(self) -> None:
        tip = self.clean_commit()
        _ = (self.repo / "README").write_text("Remote change\n")
        remote = self.commit()
        ref = "refs/heads/destination"
        result = self.run_rule(2, {"kind": "update", "local_sha": tip, "remote_sha": remote, "remote_ref": ref, "range_available": False})
        self.assertIn(f"ERROR: pushed commit range is unavailable for {ref!a} (pushed {tip}, remote {remote})", result.stderr)
        self.assertIn("Integrate the remote branch (for example with git pull --rebase), then retry the push.", result.stderr)

    def test_unavailable_range_with_remote_ancestor_still_errors(self) -> None:
        remote = self.clean_commit()
        _ = (self.repo / "README").write_text("Local change\n")
        tip = self.commit()
        ref = "refs/heads/main"
        result = self.run_rule(2, {"kind": "update", "local_sha": tip, "remote_sha": remote, "remote_ref": ref, "range_available": False})
        self.assertEqual(result.stderr, f"ERROR: pushed commit range is unavailable for {ref!a} (pushed {tip}, remote {remote})\n")

    def test_deletion_passes(self) -> None:
        _ = self.clean_commit()
        _ = self.run_rule(0, {"kind": "delete", "range_available": False})

    def test_clean_tree_passes(self) -> None:
        _ = (self.repo / "README").write_text("Consumer\n")
        (self.repo / "src").mkdir()
        _ = (self.repo / "src" / "run.sh").write_text("echo ok\n")
        (self.repo / "src" / "run.sh").chmod(0o755)
        _ = self.commit()
        self.assertIn("PASS", self.run_rule(0).stdout)

    def test_secret_in_regular_file_fails_with_file_and_detector(self) -> None:
        _ = (self.repo / "app.env.txt").write_text(f"token = {SECRET}\n")
        _ = self.commit()
        self.assertIn("FAIL: 'app.env.txt': 'github-pat'", self.run_rule(1).stdout)

    def test_secret_in_executable_file_fails(self) -> None:
        script = self.repo / "deploy.sh"
        _ = script.write_text(f"export TOKEN={SECRET}\n")
        script.chmod(0o755)
        _ = self.commit()
        self.assertIn("'deploy.sh'", self.run_rule(1).stdout)

    def test_uncommitted_secret_is_outside_head(self) -> None:
        _ = (self.repo / "README").write_text("Consumer\n")
        _ = self.commit()
        _ = (self.repo / "later.txt").write_text(SECRET)
        self.assertIn("PASS", self.run_rule(0).stdout)

    def test_symlink_is_skipped(self) -> None:
        _ = (self.repo / "README").write_text("Consumer\n")
        (self.repo / "link").symlink_to(SECRET)
        _ = self.commit()
        self.assertIn("PASS", self.run_rule(0).stdout)

    def test_unsupported_entry_is_an_error(self) -> None:
        _ = (self.repo / "README").write_text("Consumer\n")
        _ = self.commit()
        _ = self.git("update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},module")
        _ = self.git("commit", "--quiet", "-m", "test: add submodule entry")
        self.assertIn("unsupported commit entry 'module'", self.run_rule(2).stderr)

    def test_missing_head_is_an_error(self) -> None:
        _ = self.run_rule(2)


if __name__ == "__main__":
    _ = unittest.main()
