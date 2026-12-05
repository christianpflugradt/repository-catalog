"""Marker and issue link boundaries."""

import importlib.util
import unittest
from pathlib import Path
from typing import Protocol, cast

MODULE = Path(__file__).resolve().parents[3] / "rules/checks/todo-tracking/check.py"


class Check(Protocol):
    def untracked_markers(self, text: str) -> list[int]: ...
    def scanned(self, files: list[str]) -> list[str]: ...


def load_check() -> Check:
    spec = importlib.util.spec_from_file_location("todo_tracking", MODULE)
    if spec is None or spec.loader is None:
        raise ImportError(MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("Check", cast("object", module))


mod = load_check()


class TodoTrackingTests(unittest.TestCase):
    def test_reported(self) -> None:
        for text in (
            "# TODO",
            "// TODO: add tests",
            "x = 1  # FIXME later",
            "{{! TODO(someone): fix}}",
            "// TODO(#): missing number",
        ):
            with self.subTest(text=text):
                self.assertEqual(mod.untracked_markers(text), [1])

    def test_linked_or_unrelated(self) -> None:
        for text in (
            "// TODO(#12): add tests",
            "# FIXME owner/repo#7",
            "TODO https://github.com/owner/repo/issues/3",
            "todo list",
            "TODOS and FIXMEs",
            "XXX HACK",
        ):
            with self.subTest(text=text):
                self.assertEqual(mod.untracked_markers(text), [])

    def test_line_numbers(self) -> None:
        self.assertEqual(mod.untracked_markers("a\nTODO x\nb\nFIXME y #4\nFIXME z"), [2, 5])

    def test_exceptions_file_is_not_scanned(self) -> None:
        files = ["a.py", ".please/exceptions/todo-tracking.txt", ".please/exceptions/other.txt"]
        self.assertEqual(mod.scanned(files), ["a.py", ".please/exceptions/other.txt"])


if __name__ == "__main__":
    _ = unittest.main()
