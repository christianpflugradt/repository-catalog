"""Exact license matching and technical failures of the license check."""

import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Protocol, cast, override
from unittest.mock import patch


class CheckModule(Protocol):
    def main(self) -> int: ...


def write_context(directory: Path | str, point: str, **fields: object) -> str:
    path = Path(directory) / f"context-{point}.json"
    _ = path.write_text(json.dumps(dict(execution_point=point, **fields)))
    return str(path)


ROOT = Path(__file__).resolve().parents[3]
RULE = ROOT / "rules/checks/license"
SCRIPT = RULE / "check.py"
spec = importlib.util.spec_from_file_location("license_check", SCRIPT)
if spec is None or spec.loader is None:
    raise ImportError(SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
mod = cast("CheckModule", cast("object", module))


class LicenseTests(unittest.TestCase):
    base: Path = Path()
    repo: Path = Path()

    @override
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="license-tests-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.repo = self.base / "consumer"
        self.repo.mkdir()
        _ = self.git("init", "--quiet", "--initial-branch=main")
        _ = (self.repo / "README").write_text("Consumer\n")
        self.commit()

    def environment(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith("PLEASE_")}
        env.update(XDG_CACHE_HOME=str(self.base / "cache"), NO_COLOR="1")
        return env

    def git(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false", *args],
            cwd=self.repo,
            env=self.environment(),
            capture_output=True,
            text=True,
            check=True,
        )

    def commit(self) -> None:
        _ = self.git("add", ".")
        _ = self.git("commit", "--quiet", "-m", "test: record license")

    def rule(
        self,
        point: str = "check",
        expected: int = 0,
        target: str = "LICENSE",
        licenses: Path | None = None,
        **env: str,
    ) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                write_context(self.base, point),
                target,
                str(RULE / "licenses" if licenses is None else licenses),
            ],
            cwd=self.repo,
            env=dict(self.environment(), **env),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        self.assertIn({0: "PASS:", 1: "FAIL:", 2: "ERROR:"}[expected], result.stdout + result.stderr)
        return result

    def test_all_permitted_licenses_match_at_both_points(self) -> None:
        for name in ("Apache-2.0", "PolyForm-Noncommercial-1.0.0", "Unlicense"):
            with self.subTest(license=name):
                _ = shutil.copyfile(RULE / "licenses" / (name + ".txt"), self.repo / "LICENSE")
                self.commit()
                self.assertIn(name, self.rule().stdout)
                self.assertIn(name, self.rule("pre-push").stdout)

    def test_byte_differences_fail_at_both_points(self) -> None:
        content = (RULE / "licenses/Unlicense.txt").read_bytes()
        for altered in (b"invalid license\n", content + b"\n", content.replace(b"\n", b"\r\n")):
            with self.subTest(content=altered[:20]):
                _ = (self.repo / "LICENSE").write_bytes(altered)
                self.commit()
                _ = self.rule(expected=1)
                _ = self.rule("pre-push", 1)

    def test_missing_files_fail_at_both_points(self) -> None:
        _ = self.rule(expected=1)
        _ = self.rule("pre-push", 1)

    def test_pre_push_reads_head_instead_of_worktree_or_index(self) -> None:
        _ = shutil.copyfile(RULE / "licenses/Unlicense.txt", self.repo / "LICENSE")
        self.commit()
        _ = (self.repo / "LICENSE").write_text("invalid staged license")
        _ = self.git("add", "LICENSE")
        (self.repo / "LICENSE").unlink()
        _ = self.rule(expected=1)
        _ = self.rule("pre-push")

    def test_nonregular_consumer_files_fail(self) -> None:
        (self.repo / "LICENSE").symlink_to(RULE / "licenses/Unlicense.txt")
        self.commit()
        _ = self.rule(expected=1)
        _ = self.rule("pre-push", 1)

    def test_bad_context_and_missing_references_are_errors(self) -> None:
        _ = self.rule("unsupported", 2)
        _ = self.rule("release", 2)
        for extra in ("", "../LICENSE", "/LICENSE"):
            with self.subTest(extra=extra):
                _ = self.rule(expected=2, target=extra)
        (self.base / "licenses").mkdir()
        _ = (self.base / "licenses/.hidden").write_text("not a reference")
        (self.base / "licenses/link").symlink_to(RULE / "licenses/Unlicense.txt")
        _ = self.rule(expected=2, licenses=self.base / "licenses")

    def test_git_failures_are_errors(self) -> None:
        _ = self.rule("pre-push", 2, PATH=str(self.base))
        shutil.rmtree(self.repo / ".git")
        _ = self.rule("pre-push", 2)
        _ = self.git("init", "--quiet")
        _ = self.rule("pre-push", 2)

    def test_io_and_git_read_errors_are_errors(self) -> None:
        argv = ["check.py", write_context(self.base, "check"), "LICENSE", str(RULE / "licenses")]
        pushed = [argv[0], write_context(self.base, "pre-push"), *argv[2:]]
        with patch.object(sys, "argv", argv), patch("sys.stderr", new_callable=io.StringIO):
            with patch.object(Path, "iterdir", side_effect=PermissionError("unreadable references")):
                self.assertEqual(mod.main(), 2)
            with (
                patch.object(Path, "read_bytes", side_effect=PermissionError("unreadable license")),
                patch.object(Path, "lstat", return_value=SCRIPT.stat()),
            ):
                self.assertEqual(mod.main(), 2)
            with patch.object(sys, "argv", pushed):
                listing = subprocess.CompletedProcess([], 0, b"100644 blob abc\tLICENSE\0", b"")
                failure = subprocess.CompletedProcess([], 128, b"", b"cannot read blob")
                with patch.object(subprocess, "run", side_effect=[listing, failure]):
                    self.assertEqual(mod.main(), 2)


if __name__ == "__main__":
    _ = unittest.main()
