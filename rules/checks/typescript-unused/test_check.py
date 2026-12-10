"""Exercise the pinned Knip analysis with offline package fixtures."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("check.py").resolve()
CONFIG = '{"entry":["index.ts!","spec.test.ts"],"project":["**/*.ts!","!**/*.test.ts!","**/*.test.ts"]}'
BASE = {
    "package.json": '{"name":"example","private":true,"type":"module"}',
    "knip.jsonc": CONFIG,
    "index.ts": "import { used } from './values.js'; console.log(used);\n",
    "values.ts": "export const used = 1;\n",
}


def run_check(files: dict[str, str], *, installed: bool = True) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as temporary:
        repo = Path(temporary)
        _ = subprocess.run(["git", "init", "-q", str(repo)], check=True)
        for name, contents in files.items():
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            _ = path.write_text(contents, encoding="utf-8")
        _ = subprocess.run(["git", "add", "."], cwd=repo, check=True)
        if installed:
            for package in repo.rglob("package.json"):
                (package.parent / "node_modules").mkdir()
        return subprocess.run([sys.executable, str(SCRIPT)], cwd=repo, capture_output=True, text=True, check=False)


class TypeScriptUnusedTests(unittest.TestCase):
    def assert_verdict(self, files: dict[str, str], code: int, *messages: str, installed: bool = True) -> None:
        result = run_check(files, installed=installed)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, code, output)
        for message in messages:
            self.assertIn(message, output)

    def test_passes_and_checks_nested_packages(self) -> None:
        self.assert_verdict(BASE, 0)
        files = {f"app/{name}": contents for name, contents in BASE.items()}
        files["package.json"] = '{"name":"javascript-only"}'
        self.assert_verdict(files, 0)
        files["app/values.ts"] += "export const dead = 2;\n"
        self.assert_verdict(files, 1, "app (default): values.ts:2: Unused export (dead)")

    def test_missing_and_invalid_configuration(self) -> None:
        self.assert_verdict({key: value for key, value in BASE.items() if key != "knip.jsonc"}, 1, "Track knip.jsonc")
        for invalid in ("{", '{"entry":42}'):
            with self.subTest(invalid=invalid):
                self.assert_verdict({**BASE, "knip.jsonc": invalid}, 2, "ERROR:")
        self.assert_verdict(BASE, 2, "node_modules is missing", installed=False)

    def test_ignores_need_individual_reasons(self) -> None:
        self.assert_verdict({**BASE, "knip.jsonc": '{"ignoreDependencies":["runtime"]}'}, 1, "its own reason")
        config = CONFIG[:-1] + ',\n"ignoreFiles":[\n// Generated at deployment.\n"orphan.ts",\n],\n}'
        self.assert_verdict({**BASE, "knip.jsonc": config, "orphan.ts": "export const generated = 1;"}, 0)
        config = CONFIG[:-1] + ',\n"ignoreIssues":{\n"values.ts":["exports"], // Runtime consumer.\n"index.ts":["exports"]\n}\n}'
        self.assert_verdict({**BASE, "knip.jsonc": config}, 1, "knip.jsonc:4:")

    def test_reports_cross_file_and_dependency_findings(self) -> None:
        self.assert_verdict(
            {
                **BASE,
                "package.json": '{"name":"example","dependencies":{"unused-package":"1.0.0"}}',
                "index.ts": BASE["index.ts"] + "import 'undeclared-package';\n",
                "values.ts": BASE["values.ts"] + "export const dead = 2;\n",
                "orphan.ts": "export const orphan = 1;\n",
            },
            1,
            "Unused export (dead)",
            "Unused file",
            "Unused dependency (unused-package)",
            "Unlisted dependency (undeclared-package)",
        )

    def test_production_reports_exports_only_used_by_tests(self) -> None:
        result = run_check(
            {
                **BASE,
                "values.ts": BASE["values.ts"] + "export const testOnly = 2;\n",
                "spec.test.ts": "import { testOnly } from './values.js'; console.log(testOnly);\n",
            }
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("(production): values.ts:2: Unused export (testOnly)", result.stdout)
        self.assertNotIn("(default)", result.stdout)

    def test_tracked_source_list_larger_than_pipe_buffer(self) -> None:
        files = {f"generated/{'x' * 40}{number}.ts": "export {};\n" for number in range(1500)}
        self.assert_verdict({**BASE, **files}, 1, "Unused file")

    def test_missing_analysis_is_an_error(self) -> None:
        self.assert_verdict(
            {
                "package.json": BASE["package.json"],
                "knip.jsonc": '{"entry":["missing.ts!"]}',
                "values.ts": BASE["values.ts"],
            },
            2,
            "did not analyze an entry point",
        )
        self.assert_verdict(
            {
                **{f"app/{name}": contents for name, contents in BASE.items()},
                "package.json": BASE["package.json"],
                "knip.jsonc": '{"entry":["app/index.ts!"],"project":["app/**/*.ts!"]}',
                "unreachable.ts": BASE["values.ts"],
            },
            2,
            "did not analyze an entry point and tracked package source",
        )


if __name__ == "__main__":
    _ = unittest.main()
