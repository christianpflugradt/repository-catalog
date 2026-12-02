"""Exercise the dependency policy in local Git repositories."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("check.py").resolve()


class PythonStackTests(unittest.TestCase):
    def run_check(self, files: dict[str, str], *, untracked_lock: bool = False) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            _ = subprocess.run(["git", "init", "-q", str(repo)], check=True)
            for name, contents in files.items():
                path = repo / name
                path.parent.mkdir(parents=True, exist_ok=True)
                _ = path.write_text(contents, encoding="utf-8")
            _ = subprocess.run(["git", "add", "."], cwd=repo, check=True)
            if untracked_lock:
                (repo / "uv.lock").touch()
            return subprocess.run([sys.executable, str(SCRIPT)], cwd=repo, capture_output=True, text=True, check=False)

    def test_requires_tracked_python_but_no_project_file(self) -> None:
        self.assertEqual(self.run_check({}).returncode, 1)
        self.assertEqual(self.run_check({"script.py": ""}).returncode, 0)
        metadata = '# /// script\n# requires-python = ">=3.11"\n# dependencies = []\n# ///\n'
        self.assertEqual(self.run_check({"script.py": metadata}).returncode, 0)

    def test_alternative_files(self) -> None:
        for name in (
            "requirements-dev.txt",
            "constraints-prod.txt",
            "requirements.in",
            "constraints.in",
            "Pipfile",
            "Pipfile.lock",
            "setup.py",
            "setup.cfg",
            "poetry.lock",
            "pdm.lock",
            "pdm-prod.lock",
            "pixi.toml",
            "pixi.lock",
            "flit.ini",
            "environment.yml",
            "environment.yaml",
            "conda-lock.yml",
            "conda-lock.yaml",
            "pylock.toml",
            "pylock.prod.toml",
        ):
            with self.subTest(name=name):
                self.assertEqual(self.run_check({"script.py": "", f"nested/{name}": ""}).returncode, 1)

    def test_alternative_dependency_declarations(self) -> None:
        for config in (
            "[tool.poetry]\n",
            "[tool.pdm]\n",
            "[tool.pipenv]\n",
            '[tool.pixi.dependencies]\npython = "*"\n',
            "[tool.flit.metadata]\n",
            '[tool.uv]\ndev-dependencies = ["example"]\n',
            '[project]\ndynamic = ["dependencies"]\n',
        ):
            with self.subTest(config=config):
                self.assertEqual(self.run_check({"script.py": "", "pyproject.toml": config}).returncode, 1)
        metadata = '# /// script\n# dependencies = ["example"]\n# ///\n'
        self.assertEqual(self.run_check({"script.py": metadata}).returncode, 1)
        self.assertEqual(self.run_check({"script.py": f'value = """\n{metadata}"""\n'}).returncode, 0)

    def test_dependencies_require_a_tracked_lock_next_to_project(self) -> None:
        for config in (
            '[project]\ndependencies = ["example"]\n',
            '[project.optional-dependencies]\ndev = ["example"]\n',
            '[dependency-groups]\ndev = ["example"]\n',
        ):
            with self.subTest(config=config):
                files = {"script.py": "", "pyproject.toml": config}
                self.assertEqual(self.run_check(files, untracked_lock=True).returncode, 1)
                self.assertEqual(self.run_check(files | {"uv.lock": ""}).returncode, 0)
        files = {"script.py": "", "nested/pyproject.toml": config, "uv.lock": ""}
        self.assertEqual(self.run_check(files).returncode, 1)

    def test_invalid_toml_is_an_error(self) -> None:
        self.assertEqual(self.run_check({"script.py": "", "pyproject.toml": "[invalid"}).returncode, 2)


if __name__ == "__main__":
    _ = unittest.main()
