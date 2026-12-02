"""Offline check that every shared action manifest is valid YAML with the keys GitHub requires."""

import subprocess
import unittest
from pathlib import Path
from typing import final

ROOT = Path(__file__).resolve().parents[2]


@final
class ActionManifestTests(unittest.TestCase):
    def test_manifests_parse_and_declare_a_composite_run(self) -> None:
        manifests = sorted((ROOT / "actions").rglob("action.yml"))
        self.assertTrue(manifests)
        for manifest in manifests:
            with self.subTest(manifest=str(manifest.relative_to(ROOT))):
                for expression in ('has("name")', 'has("description")', '.runs.using == "composite"'):
                    result = subprocess.run(
                        ["yq", "-e", expression, str(manifest)], capture_output=True, text=True, check=False, timeout=30
                    )
                    self.assertEqual(result.returncode, 0, result.stderr or expression)


if __name__ == "__main__":
    _ = unittest.main()
