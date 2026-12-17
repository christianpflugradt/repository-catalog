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
POLICY = "governance/team/policy.toml"
EARLY_STAGE = '{date = 2026-01-01, minimum_version = "1.0"}'
LATE_STAGE = '{date = 2026-02-01, minimum_version = "1.1"}'
FIRST_ASSIGNMENT = f"""
[[assignments]]
rule_set = {{source = "github.com/example/catalog", path = "rulesets/one", id = "one"}}
classes = ["language", "selected"]
stages = [{EARLY_STAGE}, {LATE_STAGE}]
"""
SECOND_ASSIGNMENT = f"""
[[assignments]]
rule_set = {{source = "github.com/example/catalog", path = "rulesets/two", id = "two"}}
classes = ["selected"]
stages = [{EARLY_STAGE}]
"""
POLICY_CLASSES = """
[classes.language]
type = "attribute"
name = "language"
values = ["python", "rust"]

[classes.selected]
type = "repositories"
repositories = ["github.com/example/one", "github.com/example/two"]
"""
POLICY_DEFINITION = 'kind = "please-behave/policy"\nformat = 2\nversion = "1.0"\n' + POLICY_CLASSES + FIRST_ASSIGNMENT + SECOND_ASSIGNMENT


def rule_toml(version: str, shared: str = "") -> str:
    return f'id = "sample"\nversion = "{version}"\n{shared}'


def set_toml(version: str, rules: str = '"rules/checks/sample"', extra: str = "") -> str:
    return f'id = "bundle"\nversion = "{version}"\nrules = [{rules}]\n{extra}'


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

    def run_check(self, point: str, push: dict[str, object] | None = None) -> subprocess.CompletedProcess[str]:
        context = self.root.parent / f"{self.root.name}.json"
        self.addCleanup(lambda: context.unlink(missing_ok=True))
        document: dict[str, object] = {"execution_point": point}
        if push:
            document["push"] = push
        _ = context.write_text(json.dumps(document), encoding="utf-8")
        return subprocess.run([sys.executable, "-B", CHECK, context], cwd=self.root, capture_output=True, text=True, check=False)

    def verdicts(self, point: str, push: dict[str, object] | None = None) -> tuple[int, str]:
        result = self.run_check(point, push)
        return result.returncode, result.stdout + result.stderr

    def push_of(self, kind: str, remote_ref: str = "refs/heads/main") -> dict[str, object]:
        """Mirror the run context of a managed pre-push for one pushed ref at HEAD."""
        update = {"local_ref": "refs/heads/main", "remote_ref": remote_ref, "kind": kind, "is_head": True}
        return {"remote": "origin", "updates": [update]}

    def remove_remote_refs(self, *, with_upstream: bool) -> None:
        if with_upstream:
            self.track_origin_main()
        self.git("update-ref", "-d", "refs/remotes/origin/main")

    def track_origin_main(self) -> None:
        self.git("config", "remote.origin.url", "https://example.invalid/repo.git")
        self.git("config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*")
        self.git("config", "branch.main.remote", "origin")
        self.git("config", "branch.main.merge", "refs/heads/main")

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

    def test_rule_failure_prints_rule_guidance_and_link(self) -> None:
        self.write(f"{RULE}/check.py", "print(2)\n")
        self.stage()
        code, output = self.verdicts("pre-commit")
        self.assertEqual(code, 1, output)
        self.assertEqual(output.count("- Rule: PATCH"), 1, output)
        self.assertNotIn("- Rule Set:", output)
        self.assertIn("MINOR also covers PATCH", output)
        self.assertIn("why/decisions/DEC-0039.yaml", output)

    def test_set_failure_prints_set_guidance_only(self) -> None:
        self.write(f"{SET}/ruleset.yaml", "purpose: two\n")
        self.stage()
        code, output = self.verdicts("pre-commit")
        self.assertEqual(code, 1, output)
        self.assertEqual(output.count("- Rule Set: PATCH"), 1, output)
        self.assertNotIn("- Rule: PATCH", output)
        self.assertIn("why/decisions/DEC-0039.yaml", output)

    def test_rule_and_set_failures_print_both_blocks_once(self) -> None:
        self.write(f"{RULE}/check.py", "print(2)\n")
        self.write(f"{SET}/ruleset.yaml", "purpose: two\n")
        self.stage()
        code, output = self.verdicts("pre-commit")
        self.assertEqual(code, 1, output)
        self.assertEqual(output.count("- Rule: PATCH"), 1, output)
        self.assertEqual(output.count("- Rule Set: PATCH"), 1, output)
        self.assertEqual(output.count("DEC-0039"), 1, output)

    def test_passing_run_and_invalid_version_print_no_guidance(self) -> None:
        self.write(f"{RULE}/check.py", "print(2)\n")
        self.write(f"{RULE}/rule.toml", rule_toml("1.1"))
        self.write(f"{SET}/ruleset.toml", set_toml("1.1"))
        self.stage()
        self.assertNotIn("DEC-0039", self.verdicts("pre-commit")[1])
        self.git("reset", "-q", "--hard", "origin/main")
        self.write(f"{RULE}/rule.toml", rule_toml("1"))
        self.stage()
        self.assertNotIn("DEC-0039", self.verdicts("pre-commit")[1])

    def test_rule_knowledge_change_without_version_change_fails(self) -> None:
        self.write(f"{RULE}/rule.yaml", "purpose: two\n")
        self.stage()
        self.assert_fails("pre-commit", f"{RULE} changed (rule.yaml)")

    def test_definition_headers_do_not_require_new_versions_at_any_point(self) -> None:
        for point in ("pre-commit", "pre-push", "check"):
            with self.subTest(point=point):
                self.git("reset", "-q", "--hard", "origin/main")
                self.write(f"{RULE}/rule.toml", 'kind = "please-behave/rule"\nformat = 2\n' + rule_toml("1.0"))
                self.write(f"{SET}/ruleset.toml", 'kind = "please-behave/rule-set"\nformat = 2\n' + set_toml("1.0"))
                self.prepare(point)
                self.assert_passes(point)

    def test_definition_changes_besides_headers_still_require_new_versions(self) -> None:
        self.write(f"{RULE}/rule.toml", "format = 2\n" + rule_toml("1.0", "enabled = false\n"))
        self.write(f"{SET}/ruleset.toml", "format = 2\n" + set_toml("1.0", extra='name = "New name"\n'))
        self.stage()
        self.assert_fails("pre-commit", f"{RULE} changed (rule.toml)")
        self.assert_fails("pre-commit", f"{SET} changed ({SET}/ruleset.toml)")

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

    def test_three_part_versions_are_accepted(self) -> None:
        self.write(f"{RULE}/check.py", "print(2)\n")
        self.write(f"{RULE}/rule.toml", rule_toml("1.0.1"))
        self.write(f"{SET}/ruleset.toml", set_toml("1.0.1"))
        self.stage()
        self.assert_passes("pre-commit")

    def test_two_and_three_part_forms_of_the_same_version_are_unchanged(self) -> None:
        self.write(f"{RULE}/check.py", "print(2)\n")
        self.write(f"{RULE}/rule.toml", rule_toml("1.0.0"))
        self.stage()
        self.assert_fails("pre-commit", f"{RULE} changed (check.py, rule.toml) but its version is still 1.0")

    def test_invalid_version_is_reported_with_its_path(self) -> None:
        for version in ("1", "1.2.3.4", "01.2", "v1.0"):
            with self.subTest(version=version):
                self.git("reset", "-q", "--hard", "origin/main")
                self.write(f"{RULE}/rule.toml", rule_toml(version))
                self.stage()
                self.assert_fails("pre-commit", f"{RULE}/rule.toml declares the invalid version '{version}'")

    def test_invalid_set_version_is_reported_with_its_path(self) -> None:
        self.write(f"{SET}/ruleset.toml", set_toml("one"))
        self.stage()
        self.assert_fails("pre-commit", f"{SET}/ruleset.toml declares the invalid version 'one'")

    def add_shared_path(self) -> None:
        self.write("shared/helper.py", "print(1)\n")
        self.write("shared/more/other.py", "print(1)\n")
        self.write(f"{RULE}/rule.toml", rule_toml("1.0", 'shared_paths = ["shared/helper.py", "shared/more"]\n'))
        self.commit("shared")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def test_change_in_a_declared_shared_file_or_directory_requires_a_new_version(self) -> None:
        self.add_shared_path()
        for name in ("shared/helper.py", "shared/more/other.py"):
            with self.subTest(name=name):
                self.git("reset", "-q", "--hard", "origin/main")
                self.write(name, "print(2)\n")
                self.stage()
                self.assert_fails("pre-commit", f"{RULE} changed (shared {name}) but its version is still 1.0")

    def test_shared_change_with_new_rule_and_set_version_passes(self) -> None:
        self.add_shared_path()
        self.write("shared/helper.py", "print(2)\n")
        self.write(f"{RULE}/rule.toml", rule_toml("1.0.1", 'shared_paths = ["shared/helper.py", "shared/more"]\n'))
        self.write(f"{SET}/ruleset.toml", set_toml("1.1"))
        self.stage()
        self.assert_passes("pre-commit")

    def test_change_outside_declared_shared_paths_passes(self) -> None:
        self.add_shared_path()
        self.write("shared/unrelated.py", "print(2)\n")
        self.stage()
        self.assert_passes("pre-commit")

    def test_set_display_name_change_without_set_version_change_fails(self) -> None:
        self.write(f"{SET}/ruleset.toml", set_toml("1.0", extra='name = "Renamed"\n'))
        self.stage()
        self.assert_fails("pre-commit", f"{SET} changed ({SET}/ruleset.toml)")

    def test_set_execution_points_change_without_set_version_change_fails(self) -> None:
        self.write(f"{SET}/ruleset.toml", set_toml("1.0", extra='run_at = ["pre-push"]\n'))
        self.stage()
        self.assert_fails("pre-commit", f"{SET} changed ({SET}/ruleset.toml)")

    def test_set_tool_pins_alone_pass(self) -> None:
        self.write(f"{SET}/mise.toml", '[tools]\nruff = "1"\n')
        self.commit("tools")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.write(f"{SET}/mise.toml", '[tools]\nruff = "2"\n')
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

    def test_catalog_shaped_local_rules_and_set_are_checked(self) -> None:
        check = ".please/rules/checks/local"
        review = ".please/rules/reviews/local"
        bundle = ".please/rulesets/local"
        self.write(f"{check}/rule.toml", rule_toml("1.0"))
        self.write(f"{review}/rule.toml", rule_toml("1.0"))
        self.write(f"{bundle}/ruleset.toml", set_toml("1.0", json.dumps(check)))
        self.commit("local definitions")
        self.write(f"{check}/rule.toml", rule_toml("1.1"))
        self.write(f"{review}/prompt.md", "Updated prompt\n")
        self.stage()
        self.assert_fails("pre-commit", f"{review} changed (prompt.md)")
        self.assert_fails("pre-commit", f"{bundle} changed ({check} version)")

    def test_local_rule_and_set_can_move_to_the_new_layout(self) -> None:
        legacy_rule = ".please/checks/local/rule.toml"
        legacy_set = ".please/rule-sets/local.toml"
        self.write(legacy_rule, rule_toml("1.0"))
        self.write(legacy_set, set_toml("1.0", '"local"'))
        self.commit("legacy definitions")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("rm", "-q", legacy_rule, legacy_set)
        self.write(".please/rules/checks/local/rule.toml", rule_toml("1.0"))
        self.write(".please/rulesets/local/ruleset.toml", set_toml("1.0", '".please/rules/checks/local"'))
        self.stage()
        self.assert_passes("pre-commit")
        self.assert_passes("check")
        self.commit_change()
        self.assert_passes("pre-push")

    def test_mixed_local_layouts_fail_at_every_point_even_without_a_versioned_edit(self) -> None:
        legacy = ".please/rule-sets/local.toml"
        current = ".please/rules/checks/local/rule.toml"
        self.write(legacy, set_toml("1.0"))
        self.write(current, rule_toml("1.0"))
        self.commit("mixed definitions")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        for point in ("pre-commit", "pre-push", "check"):
            with self.subTest(point=point):
                self.assert_fails(point, f"mixed local layouts: {legacy} and {current}")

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

    def add_policy(self) -> None:
        self.write(POLICY, POLICY_DEFINITION)
        self.commit("add policy")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def test_policy_change_without_new_version_fails_at_every_point(self) -> None:
        self.add_policy()
        for point in ("pre-commit", "pre-push", "check"):
            with self.subTest(point=point):
                self.git("reset", "-q", "--hard", "origin/main")
                edited = POLICY_DEFINITION.replace('minimum_version = "1.1"', 'minimum_version = "1.2"')
                self.write(POLICY, edited.replace('version = "1.0"\n', 'version = "1.0.0"\n', 1))
                self.prepare(point)
                self.assert_fails(point, f"{POLICY} changed but its version is still 1.0")

    def test_policy_change_with_new_version_passes(self) -> None:
        self.add_policy()
        self.write(POLICY, POLICY_DEFINITION.replace('version = "1.0"\n', 'version = "1.1"\n', 1).replace('"rust"', '"kotlin"'))
        self.assert_passes("check")

    def test_policy_order_and_header_do_not_require_new_version(self) -> None:
        self.add_policy()
        quoted_date = EARLY_STAGE.replace("2026-01-01", '"2026-01-01"')
        reordered = (
            'format = 3\nversion = "1.0"\n'
            + POLICY_CLASSES.replace('"python", "rust"', '"rust", "python"').replace(
                '"github.com/example/one", "github.com/example/two"', '"github.com/example/two", "github.com/example/one"'
            )
            + SECOND_ASSIGNMENT
            + FIRST_ASSIGNMENT.replace('"language", "selected"', '"selected", "language"').replace(
                f"{EARLY_STAGE}, {LATE_STAGE}", f"{LATE_STAGE}, {quoted_date}"
            )
        )
        self.write(POLICY, reordered)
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

    def test_first_push_of_main_compares_with_the_empty_tree(self) -> None:
        for with_upstream in (False, True):
            with self.subTest(upstream_configured=with_upstream):
                self.remove_remote_refs(with_upstream=with_upstream)
                self.write(f"{RULE}/check.py", f"print({with_upstream})\n")
                self.commit_change()
                code, output = self.verdicts("pre-push", self.push_of("create"))
                self.assertEqual(code, 0, output)

    def test_first_push_fails_for_a_definition_without_a_valid_version(self) -> None:
        for with_upstream in (False, True):
            with self.subTest(upstream_configured=with_upstream):
                self.remove_remote_refs(with_upstream=with_upstream)
                rule = f"rules/checks/fresh-{with_upstream}/rule.toml"
                self.write(rule, 'id = "fresh"\n')
                self.commit_change()
                code, output = self.verdicts("pre-push", self.push_of("create"))
                self.assertEqual(code, 1, output)
                self.assertIn(f"{rule} declares the invalid version None", output)

    def test_missing_base_without_a_first_push_of_main_names_the_refs_and_the_remedy(self) -> None:
        pushes = {
            "no push context": None,
            "remote main exists": self.push_of("update"),
            "other branch": self.push_of("create", "refs/heads/topic"),
        }
        for with_upstream in (False, True):
            for case, push in pushes.items():
                with self.subTest(upstream_configured=with_upstream, case=case):
                    self.remove_remote_refs(with_upstream=with_upstream)
                    code, output = self.verdicts("pre-push", push)
                    self.assertEqual(code, 2, output)
                    self.assertIn("@{upstream} and origin/main not found", output)
                    self.assertIn("push the initial commit to main first", output)

    def test_new_definition_without_a_valid_version_fails(self) -> None:
        self.write("rules/checks/fresh/rule.toml", 'id = "fresh"\nversion = "next"\n')
        self.write("rulesets/fresh/ruleset.toml", 'id = "fresh"\nrules = []\n')
        self.write("policy.toml", 'kind = "please-behave/policy"\nformat = 2\n')
        self.stage()
        code, output = self.verdicts("pre-commit")
        self.assertEqual(code, 1, output)
        for name in ("rules/checks/fresh/rule.toml", "rulesets/fresh/ruleset.toml", "policy.toml"):
            self.assertIn(f"{name} declares the invalid version", output)

    def test_unpushed_bump_covers_an_amend_at_pre_commit(self) -> None:
        self.track_origin_main()
        self.write(f"{RULE}/rule.toml", rule_toml("1.1"))
        self.write(f"{SET}/ruleset.toml", set_toml("1.1"))
        self.commit("bump")
        self.write(f"{RULE}/rule.yaml", "purpose: two\n")
        self.stage()
        self.assert_passes("pre-commit")

    def test_new_commit_without_bump_fails_at_pre_commit_with_an_upstream(self) -> None:
        self.track_origin_main()
        self.write(f"{RULE}/rule.yaml", "purpose: two\n")
        self.stage()
        self.assert_fails("pre-commit", f"{RULE} changed (rule.yaml)")

    def test_pushed_bump_does_not_cover_an_amend_at_pre_commit(self) -> None:
        self.track_origin_main()
        self.write(f"{RULE}/rule.toml", rule_toml("1.1"))
        self.write(f"{SET}/ruleset.toml", set_toml("1.1"))
        self.commit("bump")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.write(f"{RULE}/rule.yaml", "purpose: two\n")
        self.stage()
        self.assert_fails("pre-commit", f"{RULE} changed (rule.yaml) but its version is still 1.1")

    def test_first_commit_passes_at_pre_commit(self) -> None:
        self.track_origin_main()
        self.git("update-ref", "-d", "refs/heads/main")
        self.stage()
        self.assert_passes("pre-commit")

    def test_unsupported_execution_point_is_an_error(self) -> None:
        code, output = self.verdicts("commit-msg")
        self.assertEqual(code, 2, output)


if __name__ == "__main__":
    _ = unittest.main()
