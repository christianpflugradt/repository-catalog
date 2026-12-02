"""Workflow action pins: which references count as pinned."""

import importlib.util
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Callable

spec = importlib.util.spec_from_file_location("check", Path(__file__).with_name("check.py"))
if spec is None or spec.loader is None:
    raise ImportError("check.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
violations = cast("Callable[[str, dict[str, object]], list[str]]", vars(module)["violations"])

SHA = "0123456789abcdef0123456789abcdef01234567"


def workflow(*uses: str, reusable: str | None = None) -> dict[str, object]:
    job: dict[str, object] = {"steps": [{"uses": reference} for reference in uses]}
    if reusable:
        job = {"uses": reusable}
    return {"jobs": {"build": job}}


class PinTests(unittest.TestCase):
    def test_full_sha_and_local_references_pass(self) -> None:
        document = workflow(f"actions/checkout@{SHA}", "./.github/actions/local")
        self.assertEqual(violations("ci.yml", document), [])

    def test_tags_and_branches_fail(self) -> None:
        for reference in ["actions/checkout@v4", "actions/checkout@main", f"actions/checkout@{SHA[:39]}"]:
            self.assertEqual(len(violations("ci.yml", workflow(reference))), 1, reference)

    def test_reusable_workflows_are_checked(self) -> None:
        self.assertTrue(violations("ci.yml", workflow(reusable="org/repo/.github/workflows/w.yml@v1")))

    def test_workflows_without_jobs_pass(self) -> None:
        self.assertEqual(violations("ci.yml", {}), [])


if __name__ == "__main__":
    _ = unittest.main()
