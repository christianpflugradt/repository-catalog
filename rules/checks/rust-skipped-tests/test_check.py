"""Offline tests for the skipped Rust tests Rule."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import cast

SCRIPT = Path(__file__).with_name("check.py").resolve()
EXCEPTIONS = ".please/exceptions/rust-skipped-tests.txt"
SKIPPED = '#[test]\n#[ignore = "slow"]\nfn slow() {}\n'


def run_check(files: dict[str, str], *, with_tools: bool = True) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as temporary:
        repo = Path(temporary)
        _ = subprocess.run(["git", "init", "-q", str(repo)], check=True)
        for name, contents in files.items():
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            _ = path.write_text(contents, encoding="utf-8")
        _ = subprocess.run(["git", "add", "."], cwd=repo, check=True)
        env = None
        if not with_tools:
            tools = repo / "bin"
            tools.mkdir()
            (tools / "git").symlink_to(cast("str", shutil.which("git")))
            env = {"PATH": str(tools)}
        return subprocess.run([sys.executable, str(SCRIPT)], cwd=repo, env=env, capture_output=True, text=True, check=False)


class RustSkippedTestsTests(unittest.TestCase):
    def test_ignored_tests_fail_with_name_and_line(self) -> None:
        for attribute in ("#[ignore]", '#[ignore = "slow"]'):
            with self.subTest(attribute=attribute):
                result = run_check({"src/lib.rs": f"#[test]\n{attribute}\n// note\nfn slow() {{}}\n"})
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("src/lib.rs:4: ignored test: slow", result.stdout)

    def test_running_tests_and_other_attributes_pass(self) -> None:
        result = run_check({"src/lib.rs": "#[test]\n#[should_panic]\nfn a() { panic!(); }\n// #[ignore]\nfn helper() {}\n"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_listed_exception_passes(self) -> None:
        result = run_check({"src/lib.rs": SKIPPED, EXCEPTIONS: "# header\nsrc/lib.rs::slow  # needs a database\n"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_invalid_and_stale_entries_fail(self) -> None:
        for entry in ("src/lib.rs::slow", "src/*.rs::slow  # reason", "src/missing.rs::slow  # reason", "src/lib.rs::other  # reason"):
            with self.subTest(entry=entry):
                result = run_check({"src/lib.rs": SKIPPED, EXCEPTIONS: entry + "\n"})
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn(EXCEPTIONS, result.stdout)

    def test_missing_tool_and_unparsable_source_are_errors(self) -> None:
        self.assertEqual(run_check({"src/lib.rs": SKIPPED}, with_tools=False).returncode, 2)
        result = run_check({"src/lib.rs": "fn broken( { let = ;\n"})
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("cannot parse", result.stderr)

    def test_repository_without_rust_fails(self) -> None:
        self.assertEqual(run_check({"README.md": ""}).returncode, 1)


if __name__ == "__main__":
    _ = unittest.main()
