"""Offline tests for Cargo stack discovery."""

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


class RustStackTests(unittest.TestCase):
    def assert_verdict(self, expected: int, files: dict[str, str], message: str = "") -> None:
        result = run_check(files)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        self.assertIn(message, result.stdout)

    def test_valid_repository_passes(self) -> None:
        self.assert_verdict(0, BASE)

    def test_requires_rust_sources_lock_and_edition(self) -> None:
        self.assert_verdict(1, {"Cargo.toml": MANIFEST, "Cargo.lock": LOCK}, "No tracked Rust sources")
        self.assert_verdict(1, {k: v for k, v in BASE.items() if k != "Cargo.lock"}, "Cargo.lock")
        self.assert_verdict(1, {**BASE, "Cargo.toml": MANIFEST.replace("2024", "2021")}, "edition 2024")

    def test_subdirectory_crates_are_discovered_and_workspace_members_are_not_roots(self) -> None:
        nested = {"app/Cargo.toml": MANIFEST, "app/src/main.rs": MAIN}
        self.assert_verdict(1, {**BASE, **nested}, "app/Cargo.toml: track a Cargo.lock")
        workspace = {
            "Cargo.toml": '[workspace]\nmembers = ["crates/*"]\n[workspace.package]\nedition = "2024"\n',
            "Cargo.lock": LOCK,
            "crates/a/Cargo.toml": MANIFEST.replace('edition = "2024"', "edition.workspace = true"),
            "crates/a/src/lib.rs": "",
        }
        self.assert_verdict(0, workspace)

    def test_sources_outside_every_crate_fail(self) -> None:
        self.assert_verdict(
            1, {"app/Cargo.toml": MANIFEST, "app/Cargo.lock": LOCK, "app/src/main.rs": MAIN, "tools/script.rs": MAIN}, "tools/script.rs"
        )

    def test_toolchain_files_fail(self) -> None:
        for name in ("rust-toolchain", "rust-toolchain.toml"):
            with self.subTest(name=name):
                self.assert_verdict(1, {**BASE, name: "stable\n"}, "mise.toml")

    def test_weakening_flags_fail_in_cargo_and_mise_configuration(self) -> None:
        for name, contents in (
            (".cargo/config.toml", '[build]\nrustflags = ["-A", "warnings"]\n'),
            (".cargo/config.toml", '[target.x86_64-unknown-linux-gnu]\nrustflags = ["--cap-lints=allow"]\n'),
            (".cargo/config.toml", '[env]\nRUSTFLAGS = { value = "-Aclippy::all", force = true }\n'),
            ("mise.toml", '[env]\nRUSTFLAGS = "-C opt-level=3 --warn unused"\n'),
        ):
            with self.subTest(name=name, contents=contents):
                self.assert_verdict(1, {**BASE, name: contents}, "lint-weakening flag")
        self.assert_verdict(0, {**BASE, "mise.toml": '[env]\nRUSTFLAGS = "-D warnings -C target-cpu=native"\n'})


if __name__ == "__main__":
    _ = unittest.main()
