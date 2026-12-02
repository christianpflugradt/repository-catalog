"""Filename policy boundaries."""

import importlib.util
import unittest
from pathlib import Path
from typing import Protocol, cast

MODULE = Path(__file__).resolve().parents[3] / "rules/checks/sensitive-files/check.py"


class Check(Protocol):
    def prohibited(self, path: str) -> bool: ...


def load_check() -> Check:
    spec = importlib.util.spec_from_file_location("sensitive_files", MODULE)
    if spec is None or spec.loader is None:
        raise ImportError(MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("Check", cast("object", module))


mod = load_check()


class SensitiveFilesTests(unittest.TestCase):
    def test_blocked(self) -> None:
        for name in (
            ".env",
            ".env.test",
            "nested/.env.production",
            "main.tfstate",
            "main.tfstate.backup",
            "nested/a.tfstate.copy",
            ".env.example.local",
        ):
            with self.subTest(name=name):
                self.assertTrue(mod.prohibited(name))

    def test_allowed(self) -> None:
        for name in (
            ".env.example",
            "nested/.env.sample",
            ".env.template",
            ".environment.txt",
            "main.tfvars",
            ".npmrc",
            "server.pem",
            "server.key",
            "main.tfstateful",
        ):
            with self.subTest(name=name):
                self.assertFalse(mod.prohibited(name))


if __name__ == "__main__":
    _ = unittest.main()
