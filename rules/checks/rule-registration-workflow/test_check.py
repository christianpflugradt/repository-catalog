import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import final, override

CHECK = Path(__file__).with_name("check.py")
CATALOG = "christianpflugradt/repository-catalog"
COMMON_PATHS = """      - .please/config.toml
      - .github/workflows/register-rules.yml
"""
PATHS = (
    """    paths:
      - .please/checks/**/rule.toml
      - .please/checks/**/rule.yaml
"""
    + COMMON_PATHS
)
CALLER = (
    """on:
  push:
    branches: [main]
{paths}  pull_request:
{paths}  workflow_dispatch:
permissions:
  contents: read
  id-token: write
jobs:
  register:
    uses: {catalog}/.github/workflows/rule-registration.yml@{sha}
    secrets:
      GATEWAY_URL: ${{ secrets.GATEWAY_URL }}
""".replace("{paths}", PATHS)
    .replace("{catalog}", CATALOG)
    .replace("{sha}", "a" * 40)
)


@final
class RegistrationWorkflowTests(unittest.TestCase):
    root = Path()

    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.git("init", "-q")
        self.git("remote", "add", "origin", "git@github.com:example/owner.git")

    def git(self, *args: str) -> None:
        _ = subprocess.run(["git", *args], cwd=self.root, check=True)

    def write(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_text(text, encoding="utf-8")

    def run_check(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-B", CHECK], cwd=self.root, capture_output=True, text=True, check=False)

    def configure(self, caller: str = CALLER, publish: str = "") -> None:
        self.write(".please/config.toml", f"[publish]\n{publish}\n")
        self.write(".github/workflows/register-rules.yml", caller)
        self.write(".please/checks/sample/rule.toml", 'id = "sample"\nversion = "1.0"\n')
        self.write(".please/checks/sample/rule.yaml", "purpose: Test workflow coverage.\n")

    def test_allows_repositories_without_local_rules_and_documentation_examples(self) -> None:
        self.assertEqual(self.run_check().returncode, 0)
        self.git("remote", "set-url", "origin", "https://github.com/please-behave/docs")
        self.write("examples/project/rule.toml", "")
        self.assertEqual(self.run_check().returncode, 0)

    def test_accepts_versioned_rule_and_pinned_caller(self) -> None:
        self.configure()
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_requires_each_policy_path_on_both_triggers(self) -> None:
        self.configure()
        policies = ("policy.toml", "governance/team/policy.toml")
        for path in policies:
            self.write(path, 'version = "1.0"\nclasses = {}\nassignments = []\n')
        result = self.run_check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        for event in ("push", "pull_request"):
            for path in policies:
                self.assertIn(f"{event}.paths must include {path}", result.stdout)
        paths = PATHS + "".join(f"      - {path}\n" for path in policies)
        self.write(".github/workflows/register-rules.yml", CALLER.replace(PATHS, paths))
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_requires_the_assignment_files_of_a_policy_on_both_triggers(self) -> None:
        self.configure()
        policies = ("policy.toml", "governance/team/policy.toml")
        for path in policies:
            self.write(path, "classes = {}\nassignments = []\n")
        for directory in ("", "governance/team/", "unrelated/"):
            self.write(f"{directory}assignments/python/assignment.toml", "assignments = []\n")
        filters = ("assignments/**/assignment.toml", "governance/team/assignments/**/assignment.toml")
        paths = PATHS + "".join(f"      - {path}\n" for path in policies)
        self.write(".github/workflows/register-rules.yml", CALLER.replace(PATHS, paths))
        result = self.run_check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn("unrelated/", result.stdout)
        for event in ("push", "pull_request"):
            for path in filters:
                self.assertIn(f"{event}.paths must include {path}", result.stdout)
        paths += "".join(f"      - {path}\n" for path in filters)
        self.write(".github/workflows/register-rules.yml", CALLER.replace(PATHS, paths))
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_policy_only_repository_requires_register_only(self) -> None:
        self.write("policy.toml", 'version = "1.0"\nclasses = {}\nassignments = []\n')
        caller = CALLER.replace(PATHS, "    paths:\n      - policy.toml\n      - .github/workflows/register-rules.yml\n")
        self.write(".github/workflows/register-rules.yml", caller)
        result = self.run_check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("register must use register-only: true", result.stdout)
        self.write(
            ".github/workflows/register-rules.yml",
            caller.replace("    secrets:\n", "    with:\n      register-only: true\n    secrets:\n"),
        )
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_register_only_cannot_skip_checks_for_rule_owners(self) -> None:
        self.configure(CALLER.replace("    secrets:\n", "    with:\n      register-only: true\n    secrets:\n"))
        result = self.run_check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("register must use register-only: false", result.stdout)

    def test_catalog_shaped_layout_requires_only_its_paths_in_both_triggers(self) -> None:
        self.write(".please/config.toml", 'kind = "please-behave/project"\nformat = 2\n')
        self.write(".please/rules/checks/sample/rule.toml", 'kind = "please-behave/rule"\nformat = 2\nversion = "1.0"\n')
        self.write(".please/rules/checks/sample/rule.yaml", "purpose: Check.\n")
        self.write(".please/rules/reviews/sample/rule.toml", 'version = "1.0"\n[review]\nprompt = "prompt.md"\n')
        self.write(".please/rules/reviews/sample/rule.yaml", "purpose: Review.\n")
        self.write(".please/rules/reviews/sample/prompt.md", "Review.\n")
        self.write(".please/rulesets/sample/ruleset.toml", 'version = "1.0"\n')
        self.write(".please/rulesets/sample/ruleset.yaml", "purpose: Bundle.\n")
        filters = (
            ".please/rules/checks/**/rule.toml",
            ".please/rules/checks/**/rule.yaml",
            ".please/rules/reviews/**/rule.toml",
            ".please/rules/reviews/**/rule.yaml",
            ".please/rules/reviews/**/prompt.md",
            ".please/rulesets/**/ruleset.toml",
            ".please/rulesets/**/ruleset.yaml",
        )
        self.write(".github/workflows/register-rules.yml", CALLER)
        result = self.run_check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        for event in ("push", "pull_request"):
            for path in filters:
                self.assertIn(f"{event}.paths must include {path}", result.stdout)
            self.assertIn(f"{event}.paths includes an unrelated path: .please/checks/**/rule.toml", result.stdout)
        paths = "    paths:\n" + "".join(f"      - {path}\n" for path in filters) + COMMON_PATHS
        self.write(".github/workflows/register-rules.yml", CALLER.replace(PATHS, paths))
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_mixed_local_layouts_fail_even_with_matching_filters(self) -> None:
        self.configure(
            CALLER.replace(PATHS, PATHS + "      - .please/rulesets/**/ruleset.toml\n      - .please/rulesets/**/ruleset.yaml\n")
        )
        self.write(".please/rulesets/sample/ruleset.toml", 'version = "1.0"\n')
        self.write(".please/rulesets/sample/ruleset.yaml", "purpose: Bundle.\n")
        result = self.run_check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("mixed local layouts: .please/checks/sample/rule.toml and .please/rulesets/sample/ruleset.toml", result.stdout)

    def test_accepts_job_permissions(self) -> None:
        caller = CALLER.replace("  id-token: write\n", "").replace(
            "  register:\n", "  register:\n    permissions:\n      contents: read\n      id-token: write\n"
        )
        self.configure(caller)
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_job_permissions_override_workflow_permissions(self) -> None:
        self.configure(CALLER.replace("  register:\n", "  register:\n    permissions:\n      contents: read\n"))
        result = self.run_check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("contents: read and id-token: write", result.stdout)

    def test_requires_only_the_gateway_url(self) -> None:
        extra = "      GATEWAY_KEY: ${{ secrets.GATEWAY_KEY }}\n"
        for caller in (CALLER.replace("      GATEWAY_URL: ${{ secrets.GATEWAY_URL }}\n", ""), CALLER + extra):
            with self.subTest(caller=caller):
                self.configure(caller)
                result = self.run_check()
                self.assertEqual(result.returncode, 1)
                self.assertIn("must pass only GATEWAY_URL", result.stdout)

    def test_rejects_the_removed_publish_settings(self) -> None:
        for publish in ('auth = "github-oidc"', 'key_env = "PLEASE_GATEWAY_KEY"'):
            with self.subTest(publish=publish):
                self.configure(publish=publish)
                result = self.run_check()
                self.assertEqual(result.returncode, 1)
                self.assertIn("must not set publish.auth or publish.key_env", result.stdout)

    def test_reports_missing_metadata_and_broad_filters(self) -> None:
        self.configure(CALLER.replace(".please/checks/**/rule.yaml", ".please/**"))
        self.write(".please/checks/sample/rule.toml", 'id = "sample"\n')
        (self.root / ".please/checks/sample/rule.yaml").unlink()
        result = self.run_check()
        self.assertEqual(result.returncode, 1)
        for message in (
            "rule.toml must declare a version",
            "rule.yaml is missing",
            "push.paths includes an unrelated path",
            "pull_request.paths includes an unrelated path",
        ):
            self.assertIn(message, result.stdout)

    def test_accepts_three_part_versions(self) -> None:
        self.configure()
        self.write(".please/checks/sample/rule.toml", 'id = "sample"\nversion = "1.0.1"\n')
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_rejects_invalid_versions_with_their_path(self) -> None:
        self.configure()
        for version in ("1", "1.0.0.0", "01.0"):
            with self.subTest(version=version):
                self.write(".please/checks/sample/rule.toml", f'id = "sample"\nversion = "{version}"\n')
                result = self.run_check()
                self.assertEqual(result.returncode, 1)
                self.assertIn(".please/checks/sample/rule.toml must declare a version", result.stdout)

    def test_requires_declared_shared_paths_in_both_triggers(self) -> None:
        self.configure()
        self.write("shared/helper.py", "print(1)\n")
        self.write("lib/tool/code.py", "print(1)\n")
        self.write(
            ".please/checks/sample/rule.toml",
            'id = "sample"\nversion = "1.0"\nshared_paths = ["shared/helper.py", "lib/tool"]\n',
        )
        result = self.run_check()
        self.assertEqual(result.returncode, 1)
        for event in ("push", "pull_request"):
            for path in ("shared/helper.py", "lib/tool/**"):
                self.assertIn(f"{event}.paths must include {path}", result.stdout)

    def test_accepts_declared_shared_paths_in_both_triggers(self) -> None:
        self.write("shared/helper.py", "print(1)\n")
        self.write("lib/tool/code.py", "print(1)\n")
        extra = "      - shared/helper.py\n      - lib/tool/**\n"
        self.configure(CALLER.replace("{paths}", "").replace(PATHS, PATHS + extra))
        self.write(
            ".please/checks/sample/rule.toml",
            'id = "sample"\nversion = "1.0"\nshared_paths = ["shared/helper.py", "lib/tool"]\n',
        )
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_requires_the_pull_request_trigger(self) -> None:
        self.configure(CALLER.replace("  pull_request:\n" + PATHS, ""))
        result = self.run_check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("must run on push and pull_request", result.stdout)

    def test_requires_pull_request_paths_equal_to_push_paths(self) -> None:
        self.configure(
            CALLER.replace("  pull_request:\n" + PATHS, "  pull_request:\n" + PATHS.replace("      - .please/config.toml\n", ""))
        )
        result = self.run_check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("pull_request.paths must include .please/config.toml", result.stdout)

    def test_requires_rule_set_version_knowledge_and_trigger_paths(self) -> None:
        self.configure()
        self.write("rulesets/sample/ruleset.toml", 'id = "sample"\n')
        result = self.run_check()
        for message in (
            'rulesets/sample/ruleset.toml must declare a version such as "1.0"',
            "rulesets/sample/ruleset.yaml is missing",
            "push.paths must include rulesets/**/ruleset.toml",
        ):
            self.assertIn(message, result.stdout)

    def test_requires_review_prompt_in_the_push_filters(self) -> None:
        self.configure()
        self.write(".please/checks/sample/rule.toml", 'id = "sample"\nversion = "1.0"\n[review]\nprompt = "prompt.md"\n')
        result = self.run_check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("push.paths must include .please/checks/**/prompt.md", result.stdout)


if __name__ == "__main__":
    _ = unittest.main()
