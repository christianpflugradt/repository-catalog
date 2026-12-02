import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import final, override

CHECK = Path(__file__).with_name("check.py")
CATALOG = "christianpflugradt/repository-catalog"
CALLER = """on:
  push:
    branches: [main]
    paths:
      - .please/checks/**/rule.toml
      - .please/checks/**/rule.yaml
      - .please/config.toml
      - .github/workflows/register-rules.yml
  workflow_dispatch:
permissions:
  contents: read
  id-token: write
jobs:
  register:
    uses: {catalog}/.github/workflows/rule-registration.yml@{sha}
    secrets:
      GATEWAY_URL: ${{ secrets.GATEWAY_URL }}
      GATEWAY_KEY: ${{ secrets.GATEWAY_KEY }}
""".replace("{catalog}", CATALOG).replace("{sha}", "a" * 40)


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

    def configure(self, caller: str = CALLER, publish: str = 'key_env = "PLEASE_GATEWAY_KEY"') -> None:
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

    def test_accepts_oidc_with_or_without_a_key_and_job_permissions(self) -> None:
        caller = CALLER.replace("  id-token: write\n", "").replace(
            "  register:\n", "  register:\n    permissions:\n      contents: read\n      id-token: write\n"
        )
        key = "      GATEWAY_KEY: ${{ secrets.GATEWAY_KEY }}\n"
        for workflow in (caller, caller.replace(key, "")):
            with self.subTest(workflow=workflow):
                self.configure(workflow, publish='auth = "github-oidc"')
                result = self.run_check()
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_job_permissions_override_workflow_permissions(self) -> None:
        self.configure(CALLER.replace("  register:\n", "  register:\n    permissions:\n      contents: read\n"))
        result = self.run_check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("contents: read and id-token: write", result.stdout)

    def test_oidc_requires_gateway_url(self) -> None:
        self.configure(CALLER.replace("      GATEWAY_URL: ${{ secrets.GATEWAY_URL }}\n", ""), publish='auth = "github-oidc"')
        result = self.run_check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("must pass GATEWAY_URL", result.stdout)

    def test_api_key_authentication_requires_gateway_key(self) -> None:
        self.configure(CALLER.replace("      GATEWAY_KEY: ${{ secrets.GATEWAY_KEY }}\n", ""))
        result = self.run_check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("pass GATEWAY_KEY for API-key authentication", result.stdout)

    def test_reports_missing_metadata_and_broad_filters(self) -> None:
        self.configure(CALLER.replace(".please/checks/**/rule.yaml", ".please/**"))
        self.write(".please/checks/sample/rule.toml", 'id = "sample"\n')
        (self.root / ".please/checks/sample/rule.yaml").unlink()
        result = self.run_check()
        self.assertEqual(result.returncode, 1)
        for message in ("rule.toml must declare a version", "rule.yaml is missing", "push.paths includes an unrelated path"):
            self.assertIn(message, result.stdout)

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
