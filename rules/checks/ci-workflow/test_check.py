import importlib.util
import unittest
from pathlib import Path
from typing import Protocol, cast


class CiWorkflow(Protocol):
    def check_violations(self, job: dict[str, object]) -> list[str]: ...


def load_module(name: str, path: Path) -> object:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mod = cast("CiWorkflow", load_module("ci_workflow", Path(__file__).with_name("check.py")))


class CiWorkflowTests(unittest.TestCase):
    def test_gateway_url_accepts_an_optional_key(self) -> None:
        gemini = {"GEMINI_API_KEY": "${{ secrets.GEMINI_API_KEY }}"}
        url = {"GATEWAY_URL": "${{ secrets.GATEWAY_URL }}"}
        key = {"GATEWAY_KEY": "${{ secrets.GATEWAY_KEY }}"}
        job: dict[str, object] = {
            "uses": f"christianpflugradt/repository-catalog/.github/workflows/ci-check.yml@{'a' * 40}",
            "permissions": {"contents": "read", "id-token": "write"},
        }
        for secrets in ({}, url, url | key, gemini, gemini | url, gemini | url | key):
            with self.subTest(secrets=secrets):
                self.assertEqual(mod.check_violations(job | {"secrets": secrets}), [])
        for secrets in (key, gemini | key, {"GEMINI_API_KEY": "literal"}, {"OTHER": "${{ secrets.OTHER }}"}):
            with self.subTest(secrets=secrets):
                self.assertTrue(mod.check_violations(job | {"secrets": secrets}))


if __name__ == "__main__":
    _ = unittest.main()
