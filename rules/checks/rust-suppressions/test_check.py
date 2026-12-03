"""Offline tests for Rust suppression detection."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import cast

SCRIPT = Path(__file__).with_name("check.py").resolve()
LOCK = 'version = 4\n\n[[package]]\nname = "demo"\nversion = "0.1.0"\n'
LINTS = """
[lints.rust]
unsafe_code = "forbid"

[lints.clippy]
all = { level = "deny", priority = -1 }
pedantic = { level = "deny", priority = -1 }
unwrap_used = "deny"
expect_used = "deny"
panic = "deny"
todo = "deny"
unimplemented = "deny"
dbg_macro = "deny"
allow_attributes = "deny"
undocumented_unsafe_blocks = "deny"
"""
MANIFEST = '[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2024"\n' + LINTS
MAIN = "fn main() {}\n"
BASE = {"Cargo.toml": MANIFEST, "Cargo.lock": LOCK, "src/main.rs": MAIN}


def run_check(files: dict[str, str], *, with_tools: bool = True) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as temporary:
        repo = Path(temporary)
        _ = subprocess.run(["git", "init", "-q", str(repo)], check=True)
        for name, contents in files.items():
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            _ = path.write_text(contents, encoding="utf-8")
        _ = subprocess.run(["git", "add", "."], cwd=repo, check=True)
        env = os.environ.copy()
        if not with_tools:
            tools = repo / "bin"
            tools.mkdir()
            (tools / "git").symlink_to(cast("str", shutil.which("git")))
            env["PATH"] = str(tools)
        return subprocess.run([sys.executable, str(SCRIPT)], cwd=repo, env=env, capture_output=True, text=True, check=False)


class RustSuppressionsTests(unittest.TestCase):
    def lines(self, source: str) -> str:
        return run_check({"src/lib.rs": source}).stdout

    def test_every_inline_suppression_form_fails(self) -> None:
        for source in (
            "#[allow(dead_code)]\nfn a() {}\n",
            "#![allow(clippy::all)]\n",
            "#[expect(dead_code)]\nfn a() {}\n",
            "#![expect(unused)]\n",
            '#[cfg_attr(feature = "x", allow(dead_code))]\nfn a() {}\n',
            "#[cfg_attr(test, expect(dead_code))]\nfn a() {}\n",
            "#[ allow ( dead_code ) ]\nfn a() {}\n",
        ):
            with self.subTest(source=source):
                result = run_check({"src/lib.rs": source})
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn("src/lib.rs:", result.stdout)

    def test_ast_grep_ignore_directives_fail(self) -> None:
        for source in ("// ast-grep-ignore\nfn a() {}\n", "fn a() {} // ast-grep-ignore: rust-skipped-tests\n", "/* ast-grep-ignore */\n"):
            with self.subTest(source=source):
                result = run_check({"src/lib.rs": source})
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn("ast-grep-ignore directive", result.stdout)

    def test_comments_strings_and_other_attributes_pass(self) -> None:
        source = (
            "// #[allow(dead_code)]\n/* outer /* #[expect(x)] */ still a comment #[allow(y)] */\n"
            'const A: &str = "#[allow(dead_code)]";\nconst B: &str = r#"#[allow(x)] "quoted""#;\n'
            "const C: char = '\\'';\nfn lifetime<'a>(x: &'a str) -> &'a str { x }\n#[derive(Debug)]\nstruct S;\n#[cfg(test)]\n"
        )
        result = run_check({"src/lib.rs": source})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_reports_the_line_and_requires_rust_sources(self) -> None:
        self.assertIn("src/lib.rs:3:", self.lines("fn a() {}\n\n#[allow(dead_code)]\nfn b() {}\n"))
        self.assertEqual(run_check({"README.md": ""}).returncode, 1)


if __name__ == "__main__":
    _ = unittest.main()
