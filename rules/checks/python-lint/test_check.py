"""Exercise the Ruff configuration and lint run offline."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from . import check
else:
    import check

SCRIPT = Path(__file__).with_name("check.py").resolve()
CONFIG = '[lint]\nselect = ["ALL"]\nignore = ["CPY001"] # The repository license covers this fixture.\n'
SOURCE = '"""The text noqa belongs to a string."""\n'


DOC = Path(__file__).resolve().parents[3] / "docs" / "python.md"


def documented_command(rule: str) -> str:
    """Return the fenced block directly under the Rule's lint task heading."""
    pattern = rf"^### Lint task: {rule}\n\n```sh\n(.*?)\n```$"
    match = re.search(pattern, DOC.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL)
    if match is None:
        raise AssertionError(f"{DOC} documents no lint task for {rule}")
    return match.group(1)


class PythonLintTests(unittest.TestCase):
    def run_check(self, files: dict[str, str], *, with_tool: bool = True, source: str = SOURCE) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            _ = subprocess.run(["git", "init", "-q", str(repo)], check=True)
            for name, contents in {"script.py": source, **files}.items():
                path = repo / name
                path.parent.mkdir(parents=True, exist_ok=True)
                _ = path.write_text(contents, encoding="utf-8")
            _ = subprocess.run(["git", "add", "."], cwd=repo, check=True)
            env = os.environ.copy()
            if not with_tool:
                tools = repo / "bin"
                tools.mkdir()
                (tools / "git").symlink_to(cast("str", shutil.which("git")))
                env["PATH"] = str(tools)
            return subprocess.run([sys.executable, str(SCRIPT)], cwd=repo, env=env, capture_output=True, text=True, check=False)

    def test_documented_ignores_and_noqa_in_a_string_pass(self) -> None:
        variants = (
            CONFIG,
            CONFIG.replace(
                'ignore = ["CPY001"] # The repository license covers this fixture.', '# License covers this fixture.\nignore = ["CPY001"]'
            ),
            CONFIG + '\n[lint.per-file-ignores]\n# Generated file.\n"script.py" = ["D"]\n',
            CONFIG + 'per-file-ignores = { "script.py" = ["D"] } # Generated file.\n',
        )
        for config in variants:
            with self.subTest(config=config):
                result = self.run_check({".ruff.toml": config})
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_requires_single_config_with_all_rules(self) -> None:
        self.assertEqual(self.run_check({}).returncode, 1)
        self.assertEqual(self.run_check({".ruff.toml": '[lint]\nselect = ["E"]\n'}).returncode, 1)
        for name, contents in (
            ("ruff.toml", ""),
            ("src/.ruff.toml", ""),
            ("src/pyproject.toml", "[tool.ruff]\n"),
        ):
            with self.subTest(name=name):
                self.assertEqual(self.run_check({".ruff.toml": CONFIG, name: contents}).returncode, 1)

    def test_undocumented_ignores_and_excludes_fail(self) -> None:
        for config in (
            CONFIG.split(" #", maxsplit=1)[0],
            CONFIG + 'per-file-ignores = { "script.py" = ["D"] }\n',
            CONFIG + '[lint.per-file-ignores]\n"script.py" = ["D"]\n',
            CONFIG + 'exclude = ["script.py"]\n',
            'extend-exclude = ["script.py"]\n' + CONFIG,
            CONFIG + '[format]\nexclude = ["script.py"]\n',
        ):
            with self.subTest(config=config):
                result = self.run_check({".ruff.toml": config})
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_ruff_findings_fail(self) -> None:
        result = self.run_check({".ruff.toml": CONFIG}, source=f"{SOURCE}import os\n")
        self.assertIn("F401", result.stdout)
        self.assertEqual(result.returncode, 1)

    def test_invalid_configuration_and_missing_tool_are_errors(self) -> None:
        self.assertEqual(self.run_check({".ruff.toml": "[broken"}).returncode, 2)
        self.assertEqual(self.run_check({".ruff.toml": "unknown-setting = true\n" + CONFIG}).returncode, 2)
        self.assertEqual(self.run_check({".ruff.toml": CONFIG}, with_tool=False).returncode, 2)

    def test_lint_task_documents_the_ruff_command(self) -> None:
        command = documented_command("python-lint")
        self.assertIn(" ".join(check.RUFF), command)
        self.assertIn("'*.py'", command)


if __name__ == "__main__":
    _ = unittest.main()
