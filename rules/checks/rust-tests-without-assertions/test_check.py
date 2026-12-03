"""Offline tests for the Rust tests without assertions Rule."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import cast

SCRIPT = Path(__file__).with_name("check.py").resolve()
EXCEPTIONS = ".please/exceptions/rust-tests-without-assertions.txt"
BARE = "#[test]\nfn bare() { let _x = 1; }\n"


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


class RustTestsWithoutAssertionsTests(unittest.TestCase):
    def test_test_without_assertion_fails_with_name_and_line(self) -> None:
        for attribute in ("#[test]", "#[tokio::test]", "#[rstest]", '#[tokio::test(flavor = "multi_thread")]'):
            with self.subTest(attribute=attribute):
                result = run_check({"src/lib.rs": f"\n{attribute}\n// note\nasync fn bare() {{ let _x = 1; }}\n"})
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("src/lib.rs:4: test without an assertion: bare", result.stdout)

    def test_every_assertion_form_passes(self) -> None:
        for body in (
            "assert!(true);",
            "assert_eq!(1, 1);",
            "panic!();",
            "unreachable!();",
            "check_state();",
            "helper.verify_all();",
            "module::ensure_clean();",
            'run().expect("runs");',
            "run().unwrap();",
            "let _ = || assert!(true);",
        ):
            with self.subTest(body=body):
                result = run_check({"src/lib.rs": f"#[test]\nfn t() {{ {body} }}\n"})
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_should_panic_and_result_returns_pass(self) -> None:
        for source in ("#[test]\n#[should_panic]\nfn t() { run(); }\n", "#[test]\nfn t() -> Result<(), String> { run() }\n"):
            with self.subTest(source=source):
                result = run_check({"src/lib.rs": source})
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_other_functions_pass(self) -> None:
        result = run_check({"src/lib.rs": "fn helper() { let _x = 1; }\n#[derive(Debug)]\nstruct S;\n"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_listed_exception_passes(self) -> None:
        result = run_check({"src/lib.rs": BARE, EXCEPTIONS: "# header\nsrc/lib.rs::bare  # asserts in a helper\n"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_invalid_and_stale_entries_fail(self) -> None:
        for entry in ("src/lib.rs::bare", "src/*.rs::bare  # reason", "src/missing.rs::bare  # reason", "src/lib.rs::other  # reason"):
            with self.subTest(entry=entry):
                result = run_check({"src/lib.rs": BARE, EXCEPTIONS: entry + "\n"})
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn(EXCEPTIONS, result.stdout)

    def test_missing_tool_and_unparsable_source_are_errors(self) -> None:
        self.assertEqual(run_check({"src/lib.rs": BARE}, with_tools=False).returncode, 2)
        result = run_check({"src/lib.rs": "fn broken( { let = ;\n"})
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("cannot parse", result.stderr)

    def test_repository_without_rust_fails(self) -> None:
        self.assertEqual(run_check({"README.md": ""}).returncode, 1)


if __name__ == "__main__":
    _ = unittest.main()
