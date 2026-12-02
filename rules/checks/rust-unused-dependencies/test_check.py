"""Exercise the cargo-machete run offline."""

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


class RustUnusedDependenciesTests(unittest.TestCase):
    def test_used_and_unused_dependencies(self) -> None:
        dependency = {"dep/Cargo.toml": '[package]\nname = "dep"\nversion = "0.1.0"\nedition = "2024"\n', "dep/src/lib.rs": ""}
        manifest = MANIFEST.replace("\n[lints.rust]", '\n[dependencies]\ndep = { path = "dep" }\n\n[lints.rust]', 1)
        lock = LOCK + '\n[[package]]\nname = "dep"\nversion = "0.1.0"\n'
        files = {**BASE, **dependency, "Cargo.toml": manifest, "Cargo.lock": lock}
        result = run_check(files)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(run_check({**files, "src/main.rs": "fn main() { dep::f(); }\n"}).returncode, 0)
        reason = manifest + '\n[package.metadata.cargo-machete]\nignored = ["dep"] # Used through a build script.\n'
        self.assertEqual(run_check({**files, "Cargo.toml": reason}).returncode, 0)

    def test_missing_tool_and_missing_sources_are_not_a_pass(self) -> None:
        self.assertEqual(run_check(BASE, with_tools=False).returncode, 2)
        self.assertEqual(run_check({"README.md": ""}).returncode, 1)


if __name__ == "__main__":
    _ = unittest.main()
