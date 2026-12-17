import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import final, override

RULE_DIRECTORY = Path(__file__).parent
CHECK = RULE_DIRECTORY / "check.py"
RULE = "rules/checks/sample"
SET = "rulesets/bundle"
RULE_KNOWLEDGE = """purpose: Keep one thing.
problem: Without it, things break.
value: Things work.
conditions:
  - statement: One thing holds.
    rationale: It must.
placement: Shared.
"""
SET_KNOWLEDGE = """purpose: Bundle one rule.
audience: Every repository.
commonality: They share a thing.
rules:
  - rule: sample
    role: Keeps one thing.
admission:
  - It keeps one thing.
execution_points: It runs at pre-commit.
"""


@final
class RuleKnowledgeSchemaTests(unittest.TestCase):
    root = Path()

    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.git("init", "-q", "-b", "main")
        self.write(f"{RULE}/rule.toml", 'id = "sample"\n')
        self.write(f"{RULE}/rule.yaml", RULE_KNOWLEDGE)
        self.write(f"{SET}/ruleset.toml", 'id = "bundle"\n')
        self.write(f"{SET}/ruleset.yaml", SET_KNOWLEDGE)
        self.write("docs/rule.yaml", "not: a knowledge document\n")
        self.git("add", "-A")

    def git(self, *args: str) -> None:
        _ = subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

    def write(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_text(text, encoding="utf-8")

    def run_check(
        self, point: str = "pre-commit", check: Path = CHECK, env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        context = self.root / ".git" / "context.json"
        _ = context.write_text(json.dumps({"execution_point": point}), encoding="utf-8")
        command = [sys.executable, "-B", str(check), str(context)]
        return subprocess.run(command, cwd=self.root, capture_output=True, text=True, check=False, env=env)

    def stage_rule(self, text: str) -> None:
        self.write(f"{RULE}/rule.yaml", text)
        self.git("add", "-A")

    def test_valid_documents_pass_and_unpaired_files_are_ignored(self) -> None:
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("2 rule.yaml and ruleset.yaml documents", result.stdout)

    def test_unquoted_colon_in_a_scalar_fails_with_the_line(self) -> None:
        self.stage_rule(RULE_KNOWLEDGE.replace("value: Things work.", "value: Things work: always."))
        result = self.run_check()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(f"{RULE}/rule.yaml: YAML does not parse", result.stdout)
        self.assertIn("L3", result.stdout)

    def test_unquoted_colon_in_a_list_item_fails_with_the_field(self) -> None:
        self.stage_rule(RULE_KNOWLEDGE + "limitations:\n  - It sees: only files.\n")
        result = self.run_check()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(f"{RULE}/rule.yaml: limitations[0]: must be a string, found dict", result.stdout)

    def test_field_rejected_by_registration_fails_with_the_field(self) -> None:
        self.stage_rule(RULE_KNOWLEDGE + "out_of_scope:\n  - description: Other things.\n    rationale: Not ours.\n")
        result = self.run_check()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(f"{RULE}/rule.yaml: out_of_scope[0].rationale: field is not allowed", result.stdout)

    def test_rule_set_schema_violations_fail(self) -> None:
        self.write(
            f"{SET}/ruleset.yaml",
            SET_KNOWLEDGE.replace("  - rule: sample\n", "  - rule: two words\n").replace("audience: Every repository.\n", ""),
        )
        self.git("add", "-A")
        result = self.run_check()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(f"{SET}/ruleset.yaml: <root>: missing field audience", result.stdout)
        self.assertIn(f"{SET}/ruleset.yaml: rules[0].rule: must match", result.stdout)

    def test_duplicate_keys_and_several_documents_fail(self) -> None:
        for text, message in (
            (RULE_KNOWLEDGE + "value: Again.\n", "duplicate key value"),
            (RULE_KNOWLEDGE + "---\n" + RULE_KNOWLEDGE, "single YAML document"),
        ):
            with self.subTest(message=message):
                self.stage_rule(text)
                result = self.run_check()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(message, result.stdout)

    def test_each_point_reads_its_own_state(self) -> None:
        self.git("-c", "user.email=test@example.invalid", "-c", "user.name=Test", "commit", "-q", "-m", "initial")
        self.write(f"{RULE}/rule.yaml", "extra: field\n")
        self.assertEqual(self.run_check("pre-commit").returncode, 0)
        self.assertEqual(self.run_check("pre-push").returncode, 0)
        self.assertEqual(self.run_check("check").returncode, 1)
        self.git("add", "-A")
        self.assertEqual(self.run_check("pre-commit").returncode, 1)

    def test_missing_yq_is_an_error(self) -> None:
        bin_directory = self.root / ".git" / "bin"
        bin_directory.mkdir()
        (bin_directory / "git").symlink_to(shutil.which("git") or "git")
        result = self.run_check(env={"PATH": str(bin_directory)})
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("ERROR rule-knowledge-schema", result.stderr)

    def test_missing_schema_is_an_error(self) -> None:
        copy = self.root / ".git" / "rule" / "check.py"
        copy.parent.mkdir()
        _ = shutil.copy(CHECK, copy)
        _ = shutil.copy(RULE_DIRECTORY / "ruleset.schema.json", copy.parent)
        result = self.run_check(check=copy)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("rule.schema.json", result.stderr)

    def test_unsupported_schema_keyword_is_an_error(self) -> None:
        copy = self.root / ".git" / "rule" / "check.py"
        copy.parent.mkdir()
        _ = shutil.copy(CHECK, copy)
        schema = (RULE_DIRECTORY / "rule.schema.json").read_text(encoding="utf-8")
        unsupported = schema.replace('"purpose": {', '"purpose": {"format": "uri",', 1)
        _ = (copy.parent / "rule.schema.json").write_text(unsupported, encoding="utf-8")
        _ = shutil.copy(RULE_DIRECTORY / "ruleset.schema.json", copy.parent)
        result = self.run_check(check=copy)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("unsupported schema keyword: format", result.stderr)


if __name__ == "__main__":
    _ = unittest.main()
