"""Metadata limits, request headers and technical failures with mocked HTTP."""

import importlib.util
import io
import json
import unittest
import urllib.error
import urllib.request
from contextlib import AbstractContextManager
from email.message import Message
from pathlib import Path
from typing import Protocol, cast
from unittest import mock


class GithubMetadata(Protocol):
    MIN_DESCRIPTION: int

    def violations(self, document: dict[str, object]) -> list[str]: ...

    def fetch(self, repository: str, token: str | None) -> dict[str, object]: ...

    def main(self) -> int: ...


def load_module(name: str, path: Path) -> object:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ROOT = Path(__file__).resolve().parents[3]
mod = cast("GithubMetadata", load_module("github_metadata", ROOT / "rules/checks/github-metadata/check.py"))

GOOD: dict[str, object] = {"description": "x" * mod.MIN_DESCRIPTION, "topics": ["a", "b", "c"]}


def respond(document: object) -> AbstractContextManager[mock.MagicMock]:
    return mock.patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(document).encode()))


def request_of(opened: mock.MagicMock) -> urllib.request.Request:
    return cast("urllib.request.Request", cast("tuple[object, ...]", opened.call_args[0])[0])


class ViolationTests(unittest.TestCase):
    def test_limits(self) -> None:
        cases: dict[str, tuple[dict[str, object], int]] = {
            "good": (GOOD, 0),
            "description one short": ({**GOOD, "description": "x" * (mod.MIN_DESCRIPTION - 1)}, 1),
            "description padded with spaces": ({**GOOD, "description": " " * 40}, 1),
            "description null": ({**GOOD, "description": None}, 1),
            "too few topics": ({**GOOD, "topics": ["a", "b"]}, 1),
            "most topics": ({**GOOD, "topics": list("abcdefghij")}, 0),
            "too many topics": ({**GOOD, "topics": list("abcdefghijk")}, 1),
            "nothing": ({}, 2),
        }
        for name, (document, count) in cases.items():
            with self.subTest(name):
                self.assertEqual(len(mod.violations(document)), count)


class MainTests(unittest.TestCase):
    def run_main(self, env: dict[str, str], document: object = GOOD) -> tuple[int, mock.MagicMock]:
        with mock.patch.dict("os.environ", env, clear=True), respond(document) as opened:
            return mod.main(), opened

    def test_pass_without_token(self) -> None:
        code, opened = self.run_main({"GITHUB_REPOSITORY": "owner/name"})
        self.assertEqual(code, 0)
        request = request_of(opened)
        self.assertEqual(request.full_url, "https://api.github.com/repos/owner/name")
        self.assertFalse(request.has_header("Authorization"))

    def test_token_is_sent_when_set(self) -> None:
        _, opened = self.run_main({"GITHUB_REPOSITORY": "owner/name", "GITHUB_TOKEN": "synthetic"})
        self.assertEqual(request_of(opened).get_header("Authorization"), "Bearer synthetic")

    def test_fail_returns_one(self) -> None:
        code, _ = self.run_main({"GITHUB_REPOSITORY": "owner/name"}, {"description": "short", "topics": []})
        self.assertEqual(code, 1)

    def test_missing_or_malformed_repository_is_an_error(self) -> None:
        for env in ({}, {"GITHUB_REPOSITORY": "owner"}, {"GITHUB_REPOSITORY": "../x/y z"}):
            with self.subTest(env), mock.patch.dict("os.environ", env, clear=True), self.assertRaises(RuntimeError):
                _ = mod.main()

    def test_http_and_network_failures_are_errors(self) -> None:
        failures = [urllib.error.HTTPError("u", 404, "nf", Message(), None), urllib.error.URLError("down"), TimeoutError()]
        for failure in failures:
            with (
                self.subTest(type(failure).__name__),
                mock.patch("urllib.request.urlopen", side_effect=failure),
                self.assertRaises(RuntimeError),
            ):
                _ = mod.fetch("owner/name", None)

    def test_unexpected_document_is_an_error(self) -> None:
        with respond([]), self.assertRaises(RuntimeError):
            _ = mod.fetch("owner/name", None)


if __name__ == "__main__":
    _ = unittest.main()
