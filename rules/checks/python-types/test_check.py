"""Exercise basedpyright invocation and diagnostic handling offline."""

import json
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
CONFIG = '{"typeCheckingMode": "all"}\n'


DOC = Path(__file__).resolve().parents[3] / "docs" / "python.md"


def documented_command(rule: str) -> str:
    """Return the fenced block directly under the Rule's lint task heading."""
    pattern = rf"^### Lint task: {rule}\n\n```sh\n(.*?)\n```$"
    match = re.search(pattern, DOC.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL)
    if match is None:
        raise AssertionError(f"{DOC} documents no lint task for {rule}")
    return match.group(1)


class PythonTypesTests(unittest.TestCase):
    def run_check(
        self,
        config: str | None = CONFIG,
        *,
        tool_exit: int | None = 0,
        extra_files: dict[str, str] | None = None,
        files_analyzed: int | None = None,
    ) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary).resolve()
            _ = subprocess.run(["git", "init", "-q", str(repo)], check=True)
            script = repo / "with spaces.py"
            _ = script.write_text("answer: int = 'wrong'\n", encoding="utf-8")
            if config is not None:
                _ = (repo / "pyrightconfig.json").write_text(config, encoding="utf-8")
            for name, contents in (extra_files or {}).items():
                path = repo / name
                path.parent.mkdir(parents=True, exist_ok=True)
                _ = path.write_text(contents, encoding="utf-8")
            _ = subprocess.run(["git", "add", "."], cwd=repo, check=True)
            tools = repo / "bin"
            tools.mkdir()
            (tools / "git").symlink_to(cast("str", shutil.which("git")))
            if tool_exit is not None:
                scripts = sorted(["with spaces.py", *(name for name in extra_files or {} if name.endswith(".py"))])
                hidden = any(name.startswith(".") for name in scripts)
                diagnostics: list[dict[str, object]] = []
                if tool_exit == 1:
                    diagnostics.append(
                        {"file": str(repo / scripts[0]), "range": {"start": {"line": 0}}, "message": "Type str is not assignable to int"}
                    )
                executable = tools / "basedpyright"
                report: dict[str, object] = {
                    "generalDiagnostics": diagnostics,
                    "summary": {"filesAnalyzed": len(scripts) if files_analyzed is None else files_analyzed},
                }
                lines = [
                    f"#!{sys.executable}",
                    "import json",
                    "import sys",
                    "from pathlib import Path",
                    "assert sys.argv[1] == '--project'",
                    "project = Path(sys.argv[2])",
                    f"if {hidden!r}:",
                    "    assert not project.is_relative_to(Path.cwd())",
                    "    overlay = json.loads(project.read_text())",
                    "    assert overlay['extends'] == str(Path.cwd() / 'pyrightconfig.json')",
                    "    assert overlay['executionEnvironments'][-1] == {'root': str(Path.cwd())}",
                    "else:",
                    "    assert project == Path('pyrightconfig.json')",
                    "assert '--warnings' in sys.argv and '--outputjson' in sys.argv",
                    f"assert sys.argv[sys.argv.index('--outputjson') + 1:] == {['./' + name for name in scripts]!r}",
                    f"print({json.dumps(report)!r})",
                    f"sys.exit({tool_exit})",
                ]
                _ = executable.write_text("\n".join(lines) + "\n", encoding="utf-8")
                executable.chmod(0o755)
            return subprocess.run(
                [sys.executable, str(SCRIPT)], cwd=repo, env=dict(os.environ, PATH=str(tools)), capture_output=True, text=True, check=False
            )

    def test_type_findings_and_pass(self) -> None:
        self.assertEqual(self.run_check().returncode, 0)
        result = self.run_check(tool_exit=1)
        self.assertEqual(result.returncode, 1)
        self.assertIn("with spaces.py:1: Type str is not assignable to int", result.stdout)

    def test_requires_one_all_mode_configuration(self) -> None:
        self.assertEqual(self.run_check(None).returncode, 1)
        self.assertEqual(self.run_check('{"typeCheckingMode": "strict"}').returncode, 1)
        self.assertEqual(self.run_check(extra_files={"pyproject.toml": "[tool.basedpyright]\n"}).returncode, 1)
        self.assertEqual(self.run_check(extra_files={"src/pyrightconfig.json": CONFIG}).returncode, 1)

    def test_configuration_or_tool_failure_returns_error(self) -> None:
        self.assertEqual(self.run_check("{broken").returncode, 2)
        self.assertEqual(self.run_check(tool_exit=3).returncode, 2)
        self.assertEqual(self.run_check(tool_exit=None).returncode, 2)

    def test_hidden_sources_use_an_external_project(self) -> None:
        result = self.run_check(extra_files={".github/scripts/check.py": "answer: int = 'wrong'\n"}, tool_exit=1)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(".github/scripts/check.py:1: Type str is not assignable to int", result.stdout)

    def test_incomplete_analysis_returns_error(self) -> None:
        result = self.run_check(extra_files={".please/checks/check.py": "answer: int = 1\n"}, files_analyzed=1)
        self.assertEqual(result.returncode, 2)
        self.assertIn("did not analyze every tracked Python file", result.stderr)

    def test_lint_task_documents_the_basedpyright_command(self) -> None:
        command = documented_command("python-types")
        self.assertIn(" ".join(check.basedpyright_command('"$project"', '"$python"')), command)
        self.assertIn("'*.py'", command)


if __name__ == "__main__":
    _ = unittest.main()
