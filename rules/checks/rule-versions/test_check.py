import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import final, override

CHECK = Path(__file__).with_name("check.py")
RULE = "rules/checks/sample"
SET = "rulesets/bundle"


def rule_toml(version: str) -> str:
    return f'id = "sample"\nversion = "{version}"\n'


def set_toml(version: str, rules: str = '"rules/checks/sample"') -> str:
    return f'id = "bundle"\nversion = "{version}"\nrules = [{rules}]\n'


@final
class RuleVersionTests(unittest.TestCase):
    root = Path()

    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Test")
        self.write(f"{RULE}/rule.toml", rule_toml("1.0"))
        self.write(f"{RULE}/rule.yaml", "purpose: one\n")
        self.write(f"{RULE}/check.py", "print(1)\n")
        self.write(f"{SET}/ruleset.toml", set_toml("1.0"))
        self.write(f"{SET}/ruleset.yaml", "purpose: one\n")
        self.write("README.md", "one\n")
        self.commit("initial")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def git(self, *args: str) -> None:
        _ = subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

    def write(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_text(text, encoding="utf-8")

    def commit(self, message: str) -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def run_check(self, point: str) -> subprocess.CompletedProcess[str]:
        context = self.root.parent / f"{self.root.name}.json"
        self.addCleanup(lambda: context.unlink(missing_ok=True))
        _ = context.write_text(json.dumps({"execution_point": point}), encoding="utf-8")
        return subprocess.run([sys.executable, "-B", CHECK, context], cwd=self.root, capture_output=True, text=True, check=False)

    def verdicts(self, point: str) -> tuple[int, str]:
        result = self.run_check(point)
        return result.returncode, result.stdout + result.stderr

    def stage(self) -> None:
        self.git("add", "-A")

    def commit_change(self) -> None:
        self.commit("change")

    def assert_fails(self, point: str, fragment: str) -> None:
        code, output = self.verdicts(point)
        self.assertEqual(code, 1, output)
        self.assertIn(fragment, output)

    def assert_passes(self, point: str) -> None:
        code, output = self.verdicts(point)
        self.assertEqual(code, 0, output)

    def prepare(self, point: str) -> None:
        match point:
            case "pre-commit":
                self.stage()
            case "pre-push":
                self.commit_change()
            case _:
                pass

    def test_script_change_without_version_change_fails_at_every_point(self) -> None:
        for point in ("pre-commit", "pre-push", "check"):
            with self.subTest(point=point):
                self.git("reset", "-q", "--hard", "origin/main")
                self.write(f"{RULE}/check.py", "print(2)\n")
                self.prepare(point)
                self.assert_fails(point, f"{RULE} changed (check.py)")

    def test_rule_knowledge_change_without_version_change_fails(self) -> None:
        self.write(f"{RULE}/rule.yaml", "purpose: two\n")
        self.stage()
        self.assert_fails("pre-commit", f"{RULE} changed (rule.yaml)")

    def test_content_and_version_changed_together_pass_at_every_point(self) -> None:
        for point in ("pre-commit", "pre-push", "check"):
            with self.subTest(point=point):
                self.git("reset", "-q", "--hard", "origin/main")
                self.write(f"{RULE}/check.py", "print(2)\n")
                self.write(f"{RULE}/rule.toml", rule_toml("1.1"))
                self.write(f"{SET}/ruleset.toml", set_toml("1.1"))
                self.prepare(point)
                self.assert_passes(point)

    def test_set_definition_change_without_set_version_change_fails(self) -> None:
        self.write(f"{SET}/ruleset.toml", set_toml("1.0", '"rules/checks/sample", "rules/checks/other"'))
        self.stage()
        self.assert_fails("pre-commit", f"{SET} changed ({SET}/ruleset.toml)")

    def test_set_knowledge_change_without_set_version_change_fails(self) -> None:
        self.write(f"{SET}/ruleset.yaml", "purpose: two\n")
        self.stage()
        self.assert_fails("pre-commit", f"{SET} changed ({SET}/ruleset.yaml)")

    def test_member_version_raised_without_set_version_change_fails(self) -> None:
        self.write(f"{RULE}/rule.toml", rule_toml("1.1"))
        self.stage()
        self.assert_fails("pre-commit", f"{SET} changed ({RULE} version)")

    def test_member_version_raised_with_set_version_raised_passes(self) -> None:
        self.write(f"{RULE}/rule.toml", rule_toml("1.1"))
        self.write(f"{SET}/ruleset.toml", set_toml("1.1"))
        self.stage()
        self.assert_passes("pre-commit")

    def test_new_rule_and_new_set_pass(self) -> None:
        self.write("rules/checks/fresh/rule.toml", 'id = "fresh"\nversion = "1.0"\n')
        self.write("rulesets/fresh/ruleset.toml", set_toml("1.0", '"rules/checks/fresh"'))
        self.stage()
        self.assert_passes("pre-commit")

    def test_consumer_rule_directory_is_checked(self) -> None:
        self.write(".please/checks/local/rule.toml", rule_toml("1.0"))
        self.commit("local rule")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.write(".please/checks/local/check.sh", "true\n")
        self.stage()
        self.assert_fails("pre-commit", ".please/checks/local changed (check.sh)")

    def test_change_outside_rule_directories_passes(self) -> None:
        self.write("README.md", "two\n")
        self.write("rules/notes.md", "two\n")
        self.stage()
        self.assert_passes("pre-commit")

    def test_repository_without_rules_passes(self) -> None:
        self.git("rm", "-rq", "rules", "rulesets")
        self.commit("remove")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.write("README.md", "two\n")
        self.stage()
        self.assert_passes("pre-commit")
        self.assert_passes("pre-push")
        self.assert_passes("check")

    def test_pre_push_prefers_the_upstream_over_origin_main(self) -> None:
        self.git("update-ref", "refs/remotes/origin/feature", "HEAD")
        self.git("config", "remote.origin.url", "https://example.invalid/repo.git")
        self.git("config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*")
        self.git("config", "branch.main.remote", "origin")
        self.git("config", "branch.main.merge", "refs/heads/feature")
        self.write(f"{RULE}/check.py", "print(2)\n")
        self.commit_change()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.assert_fails("pre-push", f"{RULE} changed (check.py)")

    def test_check_includes_untracked_files(self) -> None:
        self.write(f"{RULE}/extra.py", "print(3)\n")
        self.assert_fails("check", f"{RULE} changed (extra.py)")

    def test_missing_base_reference_is_an_error(self) -> None:
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        for point in ("pre-push", "check"):
            with self.subTest(point=point):
                code, output = self.verdicts(point)
                self.assertEqual(code, 2, output)
                self.assertIn("origin/main not found", output)

    def test_first_commit_passes_at_pre_commit(self) -> None:
        self.git("update-ref", "-d", "refs/heads/main")
        self.stage()
        self.assert_passes("pre-commit")

    def test_unsupported_execution_point_is_an_error(self) -> None:
        code, output = self.verdicts("commit-msg")
        self.assertEqual(code, 2, output)


if __name__ == "__main__":
    _ = unittest.main()
