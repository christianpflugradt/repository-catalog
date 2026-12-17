"""Exercise the lint baseline and the Clippy run offline."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from . import check
else:
    import check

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


DOC = Path(__file__).resolve().parents[3] / "docs" / "rust.md"


def documented_command(rule: str) -> str:
    """Return the fenced block directly under the Rule's lint task heading."""
    pattern = rf"^### Lint task: {rule}\n\n```sh\n(.*?)\n```$"
    match = re.search(pattern, DOC.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL)
    if match is None:
        raise AssertionError(f"{DOC} documents no lint task for {rule}")
    return match.group(1)


class RustLintTests(unittest.TestCase):
    def test_valid_baseline_and_documented_allow_pass(self) -> None:
        self.assertEqual(run_check(BASE).returncode, 0)
        allowed = MANIFEST + 'missing_errors_doc = "allow" # Crates are not published.\n'
        self.assertEqual(run_check({**BASE, "Cargo.toml": allowed}).returncode, 0)
        above = MANIFEST + '# Crates are not published.\nmissing_errors_doc = { level = "allow" }\n'
        self.assertEqual(run_check({**BASE, "Cargo.toml": above}).returncode, 0)

    def test_missing_or_weakened_lints_fail(self) -> None:
        for manifest in (
            MANIFEST.replace('unwrap_used = "deny"\n', ""),
            MANIFEST.replace('unwrap_used = "deny"', 'unwrap_used = "warn"'),
            MANIFEST.replace('unsafe_code = "forbid"', 'unsafe_code = "deny"'),
            MANIFEST.replace('pedantic = { level = "deny", priority = -1 }', 'pedantic = "deny"'),
            MANIFEST.replace("[lints.rust]", "[lints.rust.ignored]"),
        ):
            with self.subTest(manifest=manifest):
                result = run_check({**BASE, "Cargo.toml": manifest})
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_allow_without_reason_fails(self) -> None:
        manifest = MANIFEST + 'missing_errors_doc = "allow"\n'
        self.assertEqual(run_check({**BASE, "Cargo.toml": manifest}).returncode, 1)

    def test_clippy_configuration_allows_only_thresholds_and_test_allowances(self) -> None:
        allowed = "too-many-lines-threshold = 150\nallow-unwrap-in-tests = true\n"
        self.assertEqual(run_check({**BASE, "clippy.toml": allowed}).returncode, 0)
        self.assertEqual(run_check({**BASE, "clippy.toml": 'msrv = "1.85"\n'}).returncode, 1)

    def test_workspace_members_inherit_the_baseline(self) -> None:
        workspace = {
            "Cargo.toml": '[workspace]\nmembers = ["a"]\n' + LINTS.replace("[lints.", "[workspace.lints."),
            "Cargo.lock": LOCK,
            "a/Cargo.toml": '[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2024"\n\n[lints]\nworkspace = true\n',
            "a/src/main.rs": MAIN,
        }
        self.assertEqual(run_check(workspace).returncode, 0)
        self.assertEqual(run_check({**workspace, "Cargo.toml": '[workspace]\nmembers = ["a"]\n'}).returncode, 1)

    def test_findings_fail_in_subdirectory_crates(self) -> None:
        source = "fn main() { let _ = Some(1).unwrap(); }\n"
        self.assertEqual(run_check({**BASE, "src/main.rs": source}).returncode, 1)
        files = {"app/Cargo.toml": MANIFEST, "app/Cargo.lock": LOCK, "app/src/main.rs": source}
        self.assertEqual(run_check(files).returncode, 1)

    def test_missing_tool_orphan_source_and_missing_sources_are_not_a_pass(self) -> None:
        self.assertEqual(run_check(BASE, with_tools=False).returncode, 2)
        self.assertEqual(
            run_check({"app/Cargo.toml": MANIFEST, "app/Cargo.lock": LOCK, "app/src/main.rs": MAIN, "tools/script.rs": MAIN}).returncode, 2
        )
        self.assertEqual(run_check({"README.md": ""}).returncode, 1)

    def test_lint_task_documents_the_clippy_command(self) -> None:
        self.assertIn(" ".join(check.clippy_command("Cargo.toml")), documented_command("rust-lint"))


if __name__ == "__main__":
    _ = unittest.main()
