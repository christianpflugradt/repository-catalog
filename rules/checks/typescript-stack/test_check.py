"""Offline tests for package and tooling discovery."""

import subprocess
import unittest
from typing import TYPE_CHECKING
from unittest.mock import patch

if TYPE_CHECKING:
    from . import check
else:
    import check


class StackTests(unittest.TestCase):
    def run_stack(self, *files: str) -> int:
        listing = "\0".join(files).encode() + b"\0"
        with patch("check.subprocess.run", return_value=subprocess.CompletedProcess([], 0, listing)):
            return check.main()

    def test_requires_typescript(self) -> None:
        self.assertEqual(self.run_stack("src/index.js"), 1)

    def test_checks_every_package_root_and_only_tracked_locks(self) -> None:
        files = ("src/index.ts", "package.json", "package-lock.json", "api/package.json")
        self.assertEqual(self.run_stack(*files), 1)
        self.assertEqual(self.run_stack(*files, "api/package-lock.json"), 0)

    def test_alternative_tool_configs_fail_in_nested_projects(self) -> None:
        for name in (
            "yarn.lock",
            ".yarnrc",
            ".yarnrc.yml",
            "pnpm-lock.yaml",
            "bun.lock",
            "bun.lockb",
            ".eslintrc.json",
            "eslint.config.mjs",
            ".prettierrc.yaml",
            "prettier.config.cjs",
        ):
            with self.subTest(name=name):
                self.assertEqual(self.run_stack("src/index.tsx", f"api/{name}"), 1)


if __name__ == "__main__":
    _ = unittest.main()
