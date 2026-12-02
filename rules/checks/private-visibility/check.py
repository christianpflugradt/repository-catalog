"""Require the GitHub repository to be private, the premise of the private-repositories limits."""

import json
import os
import re
import sys
import urllib.error
import urllib.request
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from http.client import HTTPResponse

REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
TIMEOUT_SECONDS = 20


def fetch(repository: str, token: str | None) -> dict[str, object]:
    """Return the repository document; a private repository needs the token."""
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "private-visibility-check"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"https://api.github.com/repos/{repository}", headers=headers)
    try:
        opener = urllib.request.build_opener(urllib.request.HTTPSHandler)
        with cast("HTTPResponse", opener.open(request, timeout=TIMEOUT_SECONDS)) as response:
            document = cast("object", json.load(response))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"GitHub API returned HTTP {exc.code} for {repository}") from None
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise RuntimeError(f"GitHub API request for {repository} failed: {type(exc).__name__}") from None
    if isinstance(document, dict):
        return cast("dict[str, object]", document)
    raise RuntimeError("GitHub API returned an unexpected document")


def violations(document: dict[str, object]) -> list[str]:
    return [] if document.get("private") is True else ["repository is not private; use the open-source ruleset for public repositories"]


def main() -> int:
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    if not REPOSITORY.fullmatch(repository):
        raise RuntimeError("GITHUB_REPOSITORY is not set to owner/name; this check runs in GitHub Actions")
    found = violations(fetch(repository, os.environ.get("GITHUB_TOKEN")))
    for line in found:
        print(f"FAIL: {line}")
    if not found:
        print(f"PASS: {repository} is private")
    return 1 if found else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(2)
    except Exception as exc:
        print(f"ERROR: unexpected {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(2) from exc
