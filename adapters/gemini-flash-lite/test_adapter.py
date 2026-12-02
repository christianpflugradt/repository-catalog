"""Offline Gemini transport tests and fixtures for published-governor integration."""

import http.client
import importlib.util
import io
import json
import os
import sys
import unittest
from collections.abc import Callable
from copy import deepcopy
from email.message import Message
from pathlib import Path
from types import ModuleType, TracebackType
from typing import Final, Protocol, Self, cast, final, override
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request

type Json = dict[str, object]


class AdapterError(Exception):
    detail: str = ""


class Adapter(Protocol):
    LIMIT: int
    RETRYABLE: tuple[int, ...]
    ProviderError: type[AdapterError]
    NoRedirect: Callable[[], HTTPRedirectHandler]
    time: ModuleType

    def run(self, prompt: str, model: str, schema: Json) -> tuple[str, Json]: ...
    def review(self, request: object) -> tuple[int, Json]: ...
    def main(self) -> None: ...
    def mapping(self, value: object) -> Json: ...
    def with_verdict(self, schema: Json) -> Json: ...


def load_adapter() -> Adapter:
    path = Path(__file__).resolve().parent / "adapter.py"
    spec = importlib.util.spec_from_file_location("ruleset_gemini", path)
    if spec is None or spec.loader is None:
        raise ImportError(path.name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("Adapter", cast("object", module))


gemini = load_adapter()

KEY: Final = {"GEMINI_API_KEY": "synthetic-key"}
RETRIES: Final = 3
VERDICT: Final[Json] = {
    "verdict": "PASS",
    "reason": "Specific imperative summary",
    "findings": [{"path": None, "line": 1, "message": "The action and target are specific."}],
}


@final
class FakeResponse:
    status: int = 200

    def __init__(self, raw: bytes) -> None:
        self.raw = raw

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None) -> None:
        return None

    def read(self, size: int) -> bytes:
        return self.raw[:size]


@final
class FakeOpener:
    def __init__(self, *outcomes: bytes | Exception) -> None:
        self.pending = list(outcomes)
        self.requests: list[Request] = []
        self.timeouts: list[float] = []

    def open(self, request: Request, timeout: float) -> FakeResponse:
        self.requests.append(request)
        self.timeouts.append(timeout)
        outcome = self.pending.pop(0) if len(self.pending) > 1 else self.pending[0]
        if isinstance(outcome, Exception):
            raise outcome
        return FakeResponse(outcome)


def http_error(code: int, body: bytes = b"original-body") -> HTTPError:
    return HTTPError("https://example.invalid", code, "reason", Message(), io.BytesIO(body))


DEFAULT_PARAMETERS: Final = {"model": "gemini-3.5-flash-lite"}


def review_entry(parameters: object = DEFAULT_PARAMETERS) -> Json:
    return {"id": "quality", "parameters": parameters}


def loads(text: str | bytes) -> object:
    return cast("object", json.loads(text))


def make_request(**overrides: object) -> Json:
    request: Json = {
        "protocol_version": 1,
        "prompt": "Captured header only",
        "response_schema": {"type": "object"},
        "reviews": [review_entry()],
    }
    return {**request, **overrides}


def envelope(verdict: Json | None = None, *, finish: str = "STOP", parts: list[Json] | None = None, candidates: int = 1) -> Json:
    content = parts if parts is not None else [{"text": json.dumps(verdict or VERDICT)}]
    return {"candidates": [{"finishReason": finish, "content": {"parts": content}}] * candidates}


def encoded(value: Json) -> bytes:
    return json.dumps(value).encode()


def expected(code: int = 0, verdict: Json | None = None) -> tuple[int, Json]:
    document = dict(verdict or VERDICT)
    _ = document.pop("verdict")
    return code, {"protocol_version": 1, **document}


def review_with(opener: FakeOpener, request: Json | None = None) -> tuple[int, Json]:
    with patch.dict(os.environ, KEY), patch.object(gemini, "build_opener", return_value=opener):
        return gemini.review(request or make_request())


@final
class GeminiTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        _ = self.enterContext(patch.object(gemini.time, "sleep"))

    def test_protocol_one_preserves_the_request_version_without_extra_calls(self) -> None:
        for status, code in (("PASS", 0), ("FAIL", 1)):
            verdict: Json = {"reason": "Version preserved", "findings": []}
            with self.subTest(status=status), patch.object(gemini, "run", return_value=(status, verdict)) as run:
                self.assertEqual(gemini.review(make_request()), (code, {"protocol_version": 1, **verdict}))
                run.assert_called_once()

    def test_structured_schema_model_and_only_prepared_prompt_reach_gemini(self) -> None:
        opener = FakeOpener(encoded(envelope()))
        self.assertEqual(review_with(opener), expected())
        sent = opener.requests[0]
        self.assertEqual(sent.full_url, "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent")
        self.assertEqual(opener.timeouts, [20])
        data = sent.data
        self.assertIsInstance(data, bytes)
        payload = gemini.mapping(loads(data if isinstance(data, bytes) else b""))
        self.assertEqual(payload["contents"], [{"role": "user", "parts": [{"text": "Captured header only"}]}])
        config = gemini.mapping(payload["generationConfig"])
        schema = gemini.mapping(config["responseJsonSchema"])
        self.assertEqual(schema, gemini.with_verdict({"type": "object"}))
        self.assertEqual(gemini.mapping(gemini.mapping(schema["properties"])["verdict"])["enum"], ["PASS", "FAIL"])
        self.assertEqual(schema["required"], ["verdict"])
        self.assertEqual(config["responseMimeType"], "application/json")
        self.assertEqual(sent.get_header("X-goog-api-key"), "synthetic-key")
        self.assertNotIn("tools", payload)
        self.assertNotIn("synthetic-key", str(payload))

    def test_pass_and_fail_map_to_the_exit_status_and_anything_else_is_an_error(self) -> None:
        for status, code in (("PASS", 0), ("FAIL", 1)):
            verdict = deepcopy(VERDICT)
            verdict["verdict"] = status
            opener = FakeOpener(encoded(envelope(verdict)))
            self.assertEqual(review_with(opener), expected(code, verdict))
            stdout = io.StringIO()
            with (
                patch.dict(os.environ, KEY),
                patch.object(gemini, "build_opener", return_value=opener),
                patch.object(sys, "stdin", io.StringIO(json.dumps(make_request()))),
                patch.object(sys, "stdout", stdout),
                self.assertRaises(SystemExit) as exited,
            ):
                gemini.main()
            self.assertEqual(exited.exception.code, code)
            self.assertEqual(loads(stdout.getvalue()), expected(code, verdict)[1])
        for bad in ("ERROR", "pass", None):
            verdict = deepcopy(VERDICT)
            verdict["verdict"] = bad
            with self.subTest(verdict=bad), self.assertRaises(gemini.ProviderError):
                _ = review_with(FakeOpener(encoded(envelope(verdict))))

    def test_missing_credentials_http_errors_timeouts_and_redirects_never_pass(self) -> None:
        with patch.dict(os.environ, {}, clear=True), patch.object(gemini, "build_opener") as build:
            with self.assertRaisesRegex(gemini.ProviderError, "GEMINI_API_KEY"):
                _ = gemini.review(make_request())
            build.assert_not_called()
        for code in (302, 401, 429, 500):
            opener = FakeOpener(http_error(code))
            with self.assertRaises(gemini.ProviderError) as raised:
                _ = review_with(opener)
            if code not in gemini.RETRYABLE:
                self.assertEqual(raised.exception.detail, "original-body")
            self.assertEqual(len(opener.requests), RETRIES if code in gemini.RETRYABLE else 1)
        for error in (TimeoutError("original details"), URLError("original details")):
            with self.assertRaises(gemini.ProviderError) as raised:
                _ = review_with(FakeOpener(error))
            self.assertIn("original details", raised.exception.detail)
        redirect = gemini.NoRedirect().redirect_request(
            Request("https://example.invalid"), io.BytesIO(), 302, "", http.client.HTTPMessage(), "https://example.invalid"
        )
        self.assertIsNone(redirect)

    def test_malformed_blocked_truncated_duplicate_and_oversized_responses_are_errors(self) -> None:
        text = json.dumps(VERDICT)
        malformed = [
            b"not JSON",
            b"x" * (gemini.LIMIT + 1),
            b'{"candidates":[],"candidates":[]}',
            encoded({"promptFeedback": {"blockReason": "SAFETY"}}),
            encoded(envelope(finish="MAX_TOKENS")),
            encoded(envelope(candidates=2)),
            encoded(envelope(parts=[])),
            encoded(envelope(parts=[{"text": text, "thought": True}])),
            encoded(envelope(parts=[{"text": "```json\n{}\n```"}])),
            encoded(envelope(parts=[{"text": '{"reason":"x","findings":[]}'}])),
            encoded(envelope(parts=[{"text": '{"verdict":"PASS","verdict":"FAIL"}'}])),
        ]
        for raw in malformed:
            with self.subTest(raw=raw[:60]), self.assertRaises(gemini.ProviderError):
                _ = review_with(FakeOpener(raw))

    def test_rejected_api_key_is_named_without_retry(self) -> None:
        body = encoded({"error": {"code": 400, "status": "INVALID_ARGUMENT", "details": [{"reason": "API_KEY_INVALID"}]}})
        opener = FakeOpener(http_error(400, body))
        with self.assertRaises(gemini.ProviderError) as raised:
            _ = review_with(opener)
        self.assertEqual(str(raised.exception), "Gemini rejected GEMINI_API_KEY as invalid (API_KEY_INVALID).")
        self.assertEqual(raised.exception.detail, body.decode())
        self.assertEqual(len(opener.requests), 1)

    def test_a_technical_failure_exits_with_status_2_and_the_original_error_on_stderr(self) -> None:
        body = '{"error": {"code": 400, "message": "Original Google message", "status": "INVALID_ARGUMENT"}}'
        stderr = io.StringIO()
        with (
            patch.dict(os.environ, KEY),
            patch.object(gemini, "build_opener", return_value=FakeOpener(http_error(400, body.encode()))),
            patch.object(sys, "stdin", io.StringIO(json.dumps(make_request()))),
            patch.object(sys, "stderr", stderr),
            self.assertRaises(SystemExit) as exited,
        ):
            gemini.main()
        self.assertEqual(exited.exception.code, 2)
        self.assertEqual(stderr.getvalue(), f"Gemini returned HTTP 400.\n{body}\n")
        self.assertNotIn("synthetic-key", stderr.getvalue())

    def test_transient_failure_recovers_with_short_backoff_and_no_extra_calls(self) -> None:
        opener = FakeOpener(http_error(503, b""), TimeoutError(), encoded(envelope()))
        delays: list[float] = []
        with patch.object(gemini.time, "sleep", side_effect=delays.append):
            self.assertEqual(review_with(opener), expected())
        self.assertEqual(len(opener.requests), RETRIES)
        self.assertEqual(delays, [1, 3])

    def test_invalid_requests_and_mixed_models_never_call_provider(self) -> None:
        invalid = [make_request(protocol_version=version) for version in (True, False, -1, 0, 2, 3, 1.0, "0", None)]
        invalid += [make_request(reviews=[]), make_request(prompt=None), make_request(response_schema=None)]
        invalid += [make_request(reviews=[review_entry(parameters)]) for parameters in ({}, None, {"model": " "})]
        invalid.append(make_request(reviews=[review_entry(), {"id": "other", "parameters": {"model": "different-model"}}]))
        with patch.object(gemini, "run") as run:
            for request in invalid:
                with self.subTest(request=request), self.assertRaises(gemini.ProviderError):
                    _ = gemini.review(request)
            run.assert_not_called()


if __name__ == "__main__":
    _ = unittest.main()
