"""Offline tests for the Why citations rule."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CHECK = Path(__file__).resolve().with_name("check.py")
REQUIREMENT = "id: REQ-0001\nname: Name\ndescription: A condition.\nrationale: A reason.\n"


class WhyCitationsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.env = os.environ.copy()
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_COMMON_DIR"):
            self.env.pop(name, None)
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        subprocess.run(["git", "init", "--quiet", "--template="], cwd=self.root, env=self.env, check=True)

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def requirement(self, number=1, extra=""):
        self.write(f"why/requirements/REQ-{number:04d}.yaml", REQUIREMENT.replace("0001", f"{number:04d}") + extra)

    def verdict(self, code, *messages):
        result = subprocess.run([sys.executable, str(CHECK)], cwd=self.root, env=self.env, capture_output=True, text=True, check=False)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, code, output)
        for message in messages:
            self.assertIn(message, output)

    def test_cited_requirement_passes_in_any_comment_syntax(self):
        self.requirement()
        self.requirement(2)
        self.write("tests/a_test.rs", "// @verifies REQ-0001\n")
        self.write("tests/test_b.py", "# @verifies REQ-0002\n")
        self.verdict(0, "PASS")

    def test_several_ids_in_one_marker(self):
        self.requirement()
        self.requirement(2)
        self.write("tests/a_test.rs", "/* @verifies REQ-0001, REQ-0002 */\n")
        self.verdict(0, "PASS")

    def test_plain_mention_is_no_citation(self):
        self.requirement()
        self.write("tests/a_test.rs", "// REQ-0001\n")
        self.verdict(1, "REQ-0001: neither cited")

    def test_exempted_requirement_passes_and_both_fail(self):
        self.requirement(1, "test_exemption: Checked elsewhere.\n")
        self.verdict(0)
        self.write("tests/a_test.rs", "// @verifies REQ-0001\n")
        self.verdict(1, "also exempted")

    def test_unknown_citation_fails(self):
        self.requirement(1, "test_exemption: Checked elsewhere.\n")
        self.write("tests/a_test.rs", "// @verifies REQ-0009\n")
        self.verdict(1, "unknown requirement REQ-0009")

    def test_obsolete_requirement_is_excluded(self):
        self.requirement(1, "obsolete: true\n")
        self.verdict(0)

    def test_declared_patterns_are_authoritative(self):
        self.requirement()
        self.write(
            "why/repository.yaml", "repository: {alias: current, source: github:example-org/current}\nlinked: []\ntests: [examples/**]\n"
        )
        self.write("tests/a_test.rs", "// @verifies REQ-0001\n")
        self.verdict(1, "neither cited")
        self.write("examples/case.yaml", "# @verifies REQ-0001\n")
        self.verdict(0, "PASS")

    def test_convention_is_a_fallback_and_says_so(self):
        self.requirement()
        self.write("src/tests/test_x.py", "# @verifies REQ-0001\n")
        self.verdict(0, "NOTE", "by convention")

    def test_without_requirements_passes(self):
        self.verdict(0, "PASS")


if __name__ == "__main__":
    unittest.main()
