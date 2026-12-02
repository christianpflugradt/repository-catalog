"""Translate the Please Behave adapter protocol to Gemini structured JSON.

Built for the unstable free tier: up to five attempts that alternate between the
configured models after short, slowly growing waits. There is no overall deadline.
"""

import errno
import http.client
import json
import os
import secrets
import socket
import ssl
import sys
import time
from http import HTTPStatus
from typing import IO, NoReturn, TypeIs, cast, override
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, OpenerDirector, Request, build_opener

LIMIT = 65536
DELAYS = (10, 20, 30, 45)  # Waits between the five attempts.
RETRYABLE = (429, 500, 502, 503, 504)
VERDICTS = ("PASS", "FAIL")
REQUEST_TIMEOUT = 600
MAX_OUTPUT_TOKENS = 8192
CONNECTION_ERRNOS = (errno.ECONNRESET, errno.ECONNREFUSED, errno.ENETUNREACH, errno.EHOSTUNREACH)
PROTOCOL_VERSION = 1

type Json = dict[str, object]


class ProviderError(ValueError):
    """A technical failure; `detail` is the original error text, which Please retains unmasked."""

    detail: str

    def __init__(self, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.detail = detail


class NoRedirect(HTTPRedirectHandler):
    @override
    def redirect_request(
        self, req: Request, fp: IO[bytes], code: int, msg: str, headers: http.client.HTTPMessage, newurl: str
    ) -> Request | None:
        return None


def is_mapping(value: object) -> TypeIs[Json]:
    return isinstance(value, dict)


def is_sequence(value: object) -> TypeIs[list[object]]:
    return isinstance(value, list)


def mapping(value: object) -> Json:
    if not is_mapping(value):
        raise TypeError
    return value


def sequence(value: object) -> list[object]:
    if not is_sequence(value):
        raise TypeError
    return value


def parse_json(text: str | bytes) -> object:
    return cast("object", json.loads(text, object_pairs_hook=unique_object))


def unique_object(pairs: list[tuple[str, object]]) -> Json:
    result: Json = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def parse_response(raw: bytes) -> tuple[str, Json]:
    if len(raw) > LIMIT:
        raise ValueError
    envelope = mapping(parse_json(raw))
    if "error" in envelope or mapping(envelope.get("promptFeedback", {})).get("blockReason"):
        raise ValueError
    candidates = sequence(envelope["candidates"])
    if len(candidates) != 1:
        raise ValueError
    candidate = mapping(candidates[0])
    if candidate["finishReason"] != "STOP":
        raise ValueError
    parts = sequence(mapping(candidate["content"])["parts"])
    if not parts:
        raise ValueError
    text: list[str] = []
    for part in parts:
        fragment = mapping(part)
        content = fragment.get("text")
        if fragment.get("thought") or not isinstance(content, str):
            raise ValueError
        text.append(content)
    document = mapping(parse_json("".join(text)))
    verdict = document.pop("verdict", None)
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise ValueError
    return verdict, document


def unwrap(raw: bytes) -> tuple[str, Json]:
    try:
        return parse_response(raw)
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise ProviderError("Gemini returned an invalid or incomplete structured response.") from None


def transient(error: OSError | http.client.HTTPException) -> bool:
    reason = error.reason if isinstance(error, URLError) else error
    return not isinstance(reason, ssl.SSLError) and (
        isinstance(reason, (TimeoutError, ConnectionError, http.client.RemoteDisconnected))
        or (isinstance(reason, socket.gaierror) and reason.errno == socket.EAI_AGAIN)
        or (isinstance(reason, OSError) and reason.errno in CONNECTION_ERRNOS)
    )


def attempt(opener: OpenerDirector, key: str, model: str, prompt: str, schema: Json) -> tuple[str, Json]:
    payload = json.dumps(
        {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseJsonSchema": schema,
                "maxOutputTokens": MAX_OUTPUT_TOKENS,
            },
        }
    ).encode()
    request = Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{quote(model, safe='')}:generateContent",
        data=payload,
        headers={"Content-Type": "application/json", "x-goog-api-key": key},
        method="POST",
    )
    with cast("http.client.HTTPResponse", opener.open(request, timeout=REQUEST_TIMEOUT)) as response:
        if not HTTPStatus.OK <= response.status < HTTPStatus.MULTIPLE_CHOICES:
            raise ProviderError("Gemini returned an unsuccessful HTTP response.")
        return unwrap(response.read(LIMIT + 1))


def original(error: HTTPError) -> str:
    """The error body Google sent, bounded; it is the evidence for diagnosing a rejected request."""
    try:
        return error.read(LIMIT).decode("utf-8", "replace").strip()
    except (OSError, ValueError):
        return ""


def key_invalid(body: str) -> bool:
    try:
        details = sequence(mapping(mapping(parse_json(body))["error"])["details"])
        return any(is_mapping(item) and item.get("reason") == "API_KEY_INVALID" for item in details)
    except (ValueError, KeyError, TypeError):
        return False


def retryable_failure(error: Exception) -> tuple[str, str]:
    """The diagnostic and detail of a failure worth another attempt; any other failure ends the run."""
    if isinstance(error, HTTPError):
        status = error.code
        detail = original(error)
        error.close()
        if status == HTTPStatus.BAD_REQUEST and key_invalid(detail):
            raise ProviderError("Gemini rejected GEMINI_API_KEY as invalid (API_KEY_INVALID).", detail) from None
        if status not in RETRYABLE:
            raise ProviderError(f"Gemini returned HTTP {status}.", detail) from None
        return f"Gemini returned HTTP {status}", detail
    if isinstance(error, (OSError, http.client.HTTPException)):
        if not transient(error):
            raise ProviderError("Gemini connection failed; no retry.", repr(error)) from None
        return "Gemini connection failed", repr(error)
    raise ProviderError("Gemini request was invalid; no retry.", repr(error)) from None


def run(prompt: str, models: list[str], schema: Json) -> tuple[str, Json]:
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise ProviderError("Gemini requires GEMINI_API_KEY.")
    opener = build_opener(NoRedirect())
    first = secrets.randbelow(len(models))
    number = 0
    while True:
        model = models[(first + number) % len(models)]
        try:
            return attempt(opener, key, model, prompt, schema)
        except ProviderError:
            raise
        except (OSError, http.client.HTTPException, ValueError) as error:
            diagnostic, detail = retryable_failure(error)
        if number == len(DELAYS):
            raise ProviderError(f"{diagnostic}; exhausted {len(DELAYS) + 1} attempts.", detail)
        time.sleep(DELAYS[number])
        number += 1


def with_verdict(schema: Json) -> Json:
    """The request's response schema plus the verdict, which the adapter turns into the exit status."""
    verdict: Json = {
        "type": "string",
        "enum": list(VERDICTS),
        "description": "PASS when the criteria are met; FAIL when they are not or PASS cannot be established",
    }
    return {
        **schema,
        "properties": {**mapping(schema.get("properties", {})), "verdict": verdict},
        "required": [*sequence(schema.get("required", [])), "verdict"],
    }


def review(request: object) -> tuple[int, Json]:
    if not is_mapping(request) or type(request.get("protocol_version")) is not int or request["protocol_version"] != PROTOCOL_VERSION:
        raise ProviderError("Unsupported adapter protocol; expected version 0 or 1.")
    reviews = request.get("reviews")
    if not is_sequence(reviews) or len(reviews) != 1 or not is_mapping(reviews[0]):
        raise ProviderError("Invalid adapter review list; expected exactly one review.")
    item = reviews[0]
    prompt = request.get("prompt")
    schema = request.get("response_schema")
    if not isinstance(prompt, str) or not is_mapping(schema):
        raise ProviderError("Missing prepared prompt or response schema.")
    parameters = item.get("parameters")
    if not is_mapping(parameters):
        raise ProviderError("Missing review parameters.")
    setting = parameters.get("models")
    if not isinstance(setting, str):
        raise ProviderError("Every review in a Gemini batch must select the same models.")
    models = [name.strip() for name in setting.split(",")]
    if not all(models):
        raise ProviderError("The models setting must list nonblank comma-separated model names.")
    identity = item.get("id")
    if not isinstance(identity, str) or not identity:
        raise ProviderError("Invalid adapter review identity.")
    status, document = run(prompt, models, with_verdict(schema))
    return (0 if status == "PASS" else 1), {"protocol_version": request["protocol_version"], **document}


def fail(message: str, detail: str = "") -> NoReturn:
    """A technical failure is exit status 2 with the original error on stderr; Please reports ERROR."""
    _ = sys.stderr.write(f"{message}\n{detail}".strip() + "\n")
    sys.exit(2)


def main() -> None:
    try:
        request = parse_json(sys.stdin.read())
        code, response = review(request)
        _ = sys.stdout.write(json.dumps(response))
        sys.exit(code)
    except ProviderError as error:
        fail(str(error), error.detail)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        fail("Gemini adapter failed on invalid input.", repr(error))


if __name__ == "__main__":
    main()
