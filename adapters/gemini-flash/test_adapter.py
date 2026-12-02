"""Offline tests for the model-alternating, retrying Gemini Flash adapter."""

import importlib.util
import io
import json
import os
import sys
import unittest
from collections.abc import Callable
from email.message import Message
from pathlib import Path
from types import ModuleType, TracebackType
from typing import Final, Protocol, Self, cast, final, override
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request

type Json = dict[str, object]


class AdapterError(Exception):
    detail: str = ""


class Adapter(Protocol):
    ProviderError: type[AdapterError]
    NoRedirect: Callable[[], HTTPRedirectHandler]
    time: ModuleType
    secrets: ModuleType

    def run(self, prompt: str, models: list[str], schema: Json) -> tuple[str, Json]: ...
    def review(self, request: object) -> tuple[int, Json]: ...
    def main(self) -> None: ...
    def mapping(self, value: object) -> Json: ...
    def with_verdict(self, schema: Json) -> Json: ...


def load_adapter() -> Adapter:
    path = Path(__file__).resolve().parent / "adapter.py"
    spec = importlib.util.spec_from_file_location("gemini_flash", path)
    if spec is None or spec.loader is None:
        raise ImportError(path.name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("Adapter", cast("object", module))


gemini = load_adapter()


def loads(text: str | bytes) -> object:
    return cast("object", json.loads(text))


def encoded(value: Json) -> bytes:
    return json.dumps(value).encode()


VERDICT: Final[Json] = {"verdict": "PASS", "reason": "Clear guidance", "findings": []}
RESPONSE: Final[Json] = {"protocol_version": 1, "reason": "Clear guidance", "findings": []}
ATTEMPTS: Final = 5


def verdict_response(verdict: str) -> bytes:
    text = json.dumps({**VERDICT, "verdict": verdict})
    return encoded({"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": text}]}}]})


SUCCESS: Final = verdict_response("PASS")


def http_error(status: int, body: bytes = b"") -> HTTPError:
    return HTTPError("https://example.invalid", status, "error", Message(), io.BytesIO(body))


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

    @property
    def calls(self) -> list[str]:
        return [request.full_url.split("/models/")[1].split(":")[0] for request in self.requests]

    def open(self, request: Request, timeout: float) -> FakeResponse:
        self.requests.append(request)
        self.timeouts.append(timeout)
        outcome = self.pending.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return FakeResponse(outcome)


def make_request(**overrides: object) -> Json:
    request: Json = {
        "protocol_version": 1,
        "prompt": "AGENTS.md text",
        "response_schema": {"type": "object"},
        "reviews": [{"id": "quality", "parameters": {"models": "model-a, model-b"}}],
    }
    return {**request, **overrides}


def review_with(opener: FakeOpener, request: Json | None = None) -> tuple[int, Json]:
    with patch.object(gemini, "build_opener", return_value=opener):
        return gemini.review(request or make_request())


@final
class FlashTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        _ = self.enterContext(patch.object(gemini.secrets, "randbelow", return_value=0))
        self.enterContext(patch.dict(os.environ, GEMINI_API_KEY="synthetic-key"))

    def test_protocol_one_preserves_the_request_version_without_extra_calls(self) -> None:
        for status, code in (("PASS", 0), ("FAIL", 1)):
            verdict: Json = {"reason": "Version preserved", "findings": []}
            with self.subTest(status=status), patch.object(gemini, "run", return_value=(status, verdict)) as run:
                self.assertEqual(gemini.review(make_request()), (code, {"protocol_version": 1, **verdict}))
                run.assert_called_once()

    def test_unsupported_protocol_versions_never_call_provider(self) -> None:
        with patch.object(gemini, "run") as run:
            for version in (True, False, -1, 0, 2, 1.0, "0", None):
                with self.subTest(version=version), self.assertRaises(gemini.ProviderError):
                    _ = gemini.review(make_request(protocol_version=version))
            run.assert_not_called()

    def test_success_returns_the_response_and_exit_status_without_waiting(self) -> None:
        opener = FakeOpener(SUCCESS)
        with patch.object(gemini.time, "sleep") as sleep:
            self.assertEqual(review_with(opener), (0, RESPONSE))
            sleep.assert_not_called()
        self.assertEqual(opener.calls, ["model-a"])

    def test_retries_alternate_models_with_growing_waits(self) -> None:
        opener = FakeOpener(http_error(503), http_error(429), SUCCESS)
        delays: list[float] = []
        with patch.object(gemini.time, "sleep", side_effect=delays.append):
            self.assertEqual(review_with(opener), (0, RESPONSE))
        self.assertEqual(opener.calls, ["model-a", "model-b", "model-a"])
        self.assertEqual(delays, [10, 20])

    def test_stops_after_five_attempts_with_an_error_result(self) -> None:
        opener = FakeOpener(*[http_error(503)] * ATTEMPTS)
        delays: list[float] = []
        with (
            patch.object(gemini.time, "sleep", side_effect=delays.append),
            self.assertRaisesRegex(gemini.ProviderError, "exhausted 5 attempts"),
        ):
            _ = review_with(opener)
        self.assertEqual(len(opener.calls), ATTEMPTS)
        self.assertEqual(delays, [10, 20, 30, 45])

    def test_nonretryable_status_fails_without_retry(self) -> None:
        opener = FakeOpener(http_error(400, b"original-body"))
        with patch.object(gemini.time, "sleep") as sleep, self.assertRaises(gemini.ProviderError) as raised:
            _ = review_with(opener)
        self.assertEqual((str(raised.exception), raised.exception.detail), ("Gemini returned HTTP 400.", "original-body"))
        self.assertEqual(len(opener.calls), 1)
        sleep.assert_not_called()

    def test_rejected_api_key_is_named_without_retry(self) -> None:
        body = encoded({"error": {"code": 400, "status": "INVALID_ARGUMENT", "details": [{"reason": "API_KEY_INVALID"}]}})
        opener = FakeOpener(http_error(400, body))
        with self.assertRaises(gemini.ProviderError) as raised:
            _ = review_with(opener)
        self.assertEqual(str(raised.exception), "Gemini rejected GEMINI_API_KEY as invalid (API_KEY_INVALID).")
        self.assertEqual(raised.exception.detail, body.decode())
        self.assertEqual(len(opener.calls), 1)

    def test_a_technical_failure_exits_with_status_2_and_the_original_error_on_stderr(self) -> None:
        body = '{"error": {"code": 400, "message": "Original Google message", "status": "INVALID_ARGUMENT"}}'
        stderr = io.StringIO()
        with (
            patch.object(gemini, "build_opener", return_value=FakeOpener(http_error(400, body.encode()))),
            patch.object(sys, "stdin", io.StringIO(json.dumps(make_request()))),
            patch.object(sys, "stderr", stderr),
            self.assertRaises(SystemExit) as exited,
        ):
            gemini.main()
        self.assertEqual(exited.exception.code, 2)
        self.assertEqual(stderr.getvalue(), f"Gemini returned HTTP 400.\n{body}\n")

    def test_fail_exits_with_status_1_and_an_unknown_verdict_is_an_error(self) -> None:
        fail = verdict_response("FAIL")
        self.assertEqual(review_with(FakeOpener(fail))[0], 1)
        stdout = io.StringIO()
        with (
            patch.object(gemini, "build_opener", return_value=FakeOpener(fail)),
            patch.object(sys, "stdin", io.StringIO(json.dumps(make_request()))),
            patch.object(sys, "stdout", stdout),
            self.assertRaises(SystemExit) as exited,
        ):
            gemini.main()
        self.assertEqual((exited.exception.code, loads(stdout.getvalue())), (1, RESPONSE))
        with self.assertRaises(gemini.ProviderError):
            _ = review_with(FakeOpener(verdict_response("ERROR")))

    def test_the_verdict_is_requested_from_gemini_through_the_schema(self) -> None:
        opener = FakeOpener(SUCCESS)
        _ = review_with(opener)
        data = opener.requests[0].data
        payload = gemini.mapping(loads(data if isinstance(data, bytes) else b""))
        sent = gemini.mapping(gemini.mapping(payload["generationConfig"])["responseJsonSchema"])
        self.assertEqual(sent, gemini.with_verdict({"type": "object"}))
        self.assertEqual(sent["required"], ["verdict"])
        self.assertEqual(gemini.mapping(gemini.mapping(sent["properties"])["verdict"])["enum"], ["PASS", "FAIL"])

    def test_malformed_response_is_an_error_not_a_retry(self) -> None:
        opener = FakeOpener(b"{}")
        with self.assertRaises(gemini.ProviderError):
            _ = review_with(opener)
        self.assertEqual(len(opener.calls), 1)

    def test_missing_key_and_bad_model_settings_are_errors(self) -> None:
        with patch.dict(os.environ, clear=True), self.assertRaisesRegex(gemini.ProviderError, "GEMINI_API_KEY"):
            _ = review_with(FakeOpener())
        for models in ("", "model-a,", None):
            parameters: Json = {} if models is None else {"models": models}
            request = make_request(reviews=[{"id": "quality", "parameters": parameters}])
            with self.subTest(models=models), self.assertRaises(gemini.ProviderError):
                _ = gemini.review(request)


if __name__ == "__main__":
    _ = unittest.main()
