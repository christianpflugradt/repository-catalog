"""Baseline detection, snapshots and technical failures of the renovate-baseline check."""

import copy
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Protocol, cast

type Json = dict[str, object]

WEEKLY = ":maintainLockFilesWeekly"
MONTHLY = ":maintainLockFilesMonthly"
DAILY_PRESET = ":maintainLockFilesDaily"
MAJOR = "major"
CLI_EXCLUSION = "!please-behave/cli"
ACTION_EXCLUSION = "!please-behave/action"


class Check(Protocol):
    def violations(self, config: object) -> list[str]: ...


def write_context(directory: str, point: str) -> str:
    path = Path(directory) / f"context-{point}.json"
    _ = path.write_text(json.dumps({"execution_point": point}), encoding="utf-8")
    return str(path)


ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "rules/checks/renovate-baseline/check.py"


def load_check() -> Check:
    spec = importlib.util.spec_from_file_location("renovate_baseline", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("Check", cast("object", module))


mod = load_check()

BASELINE = cast("Json", json.loads((ROOT / "renovate.json").read_text(encoding="utf-8")))


def changed(mutate: Callable[[Json], object]) -> Json:
    config = copy.deepcopy(BASELINE)
    _ = mutate(config)
    return config


def strings(config: Json, key: str) -> list[str]:
    return cast("list[str]", config[key])


def rule(config: Json, key: str, value: str) -> Json:
    rules = cast("list[Json]", config["packageRules"])
    return next(r for r in rules if value in cast("list[str]", r.get(key, [])))


class BaselineTests(unittest.TestCase):
    def test_repository_file_and_extensions_pass(self) -> None:
        self.assertEqual(mod.violations(BASELINE), [])
        extended = changed(lambda c: c.update(automerge=False, rebaseWhen="behind-base-branch"))
        cast("list[Json]", extended["packageRules"]).append({"matchPackageNames": ["eclipse-temurin"], "allowedVersions": "/^21/"})
        self.assertEqual(mod.violations(extended), [])

    def test_lock_file_maintenance_requires_weekly_preset_or_frequent_schedule(self) -> None:
        def replace_preset(config: Json, preset: str) -> None:
            strings(config, "extends")[strings(config, "extends").index(WEEKLY)] = preset

        def own_maintenance(config: Json, settings: Json) -> None:
            strings(config, "extends").remove(WEEKLY)
            config["lockFileMaintenance"] = settings

        without = changed(lambda c: strings(c, "extends").remove(WEEKLY))
        self.assertTrue(any("lock file maintenance" in message for message in mod.violations(without)))
        monthly = changed(lambda c: replace_preset(c, MONTHLY))
        self.assertTrue(any("lock file maintenance" in message for message in mod.violations(monthly)))
        daily_preset = changed(lambda c: replace_preset(c, DAILY_PRESET))
        self.assertTrue(any("does not exist in Renovate" in message for message in mod.violations(daily_preset)))
        for schedule in ("schedule:daily", "schedule:weekly"):
            settings: Json = {"enabled": True, "extends": [schedule], "automerge": True}
            accepted = changed(lambda c, v=settings: own_maintenance(c, v))
            self.assertEqual(mod.violations(accepted), [])
        rejected: tuple[Json, ...] = (
            {"enabled": True, "automerge": True},
            {"enabled": True, "extends": ["schedule:monthly"], "automerge": True},
            {"enabled": False, "extends": ["schedule:daily"], "automerge": True},
            {"enabled": True, "extends": ["schedule:daily"], "schedule": ["* * 1 * *"], "automerge": True},
        )
        for settings in rejected:
            with self.subTest(settings=settings):
                self.assertTrue(mod.violations(changed(lambda c, v=settings: own_maintenance(c, v))))

    def test_lock_file_maintenance_requires_explicit_automerge(self) -> None:
        for settings in ({}, {"automerge": False}, {"automerge": "true"}, True):
            with self.subTest(settings=settings):
                config = changed(lambda c, value=settings: c.update(lockFileMaintenance=value))
                self.assertEqual(mod.violations(config), ["requires lockFileMaintenance.automerge = true"])

    def test_equivalent_forms_pass(self) -> None:
        def mutate(config: Json) -> None:
            config["minimumReleaseAge"] = "1 week"
            rule(config, "matchUpdateTypes", MAJOR)["minimumReleaseAge"] = "2 weeks"
            strings(rule(config, "matchManagers", "github-actions"), "matchPackageNames").insert(0, CLI_EXCLUSION)

        self.assertEqual(mod.violations(changed(mutate)), [])

    def test_rules_that_spare_governance_imports_pass(self) -> None:
        spared: tuple[Json, ...] = (
            {"matchManagers": ["github-actions"], "groupName": "github-actions"},
            {"matchManagers": ["!custom.regex"], "groupName": "third party"},
            {"matchDatasources": ["npm"], "minimumReleaseAge": "21 days"},
            {"matchDatasources": ["!git-refs"], "groupName": "third party"},
            {"matchUpdateTypes": ["patch", "minor"], "groupName": "non-major"},
            {"matchPackageNames": ["@semantic-release/**"], "groupName": "release tooling"},
            {"matchDepNames": ["python"], "minimumReleaseAge": "14 days"},
            {"matchFileNames": ["frontend/**"], "groupName": "frontend"},
            {"matchFileNames": [".github/**"], "rangeStrategy": "pin"},
        )
        for entry in spared:
            with self.subTest(entry=entry):
                config = changed(lambda c, e=entry: cast("list[Json]", c["packageRules"]).append(e))
                self.assertEqual(mod.violations(config), [])

    def test_rules_that_can_match_governance_imports_are_reported(self) -> None:
        reaching: tuple[Json, ...] = (
            {"matchFileNames": [".github/**"], "matchPackageNames": [ACTION_EXCLUSION], "groupName": "github-actions"},
            {"matchFileNames": [".please/config.toml"], "minimumReleaseAge": "14 days"},
            {"matchFileNames": ["**/*.yml"], "groupName": "yaml"},
            {"matchManagers": ["custom.regex"], "groupName": "custom"},
            {"matchDatasources": ["git-refs"], "minimumReleaseAge": "14 days"},
            {"matchUpdateTypes": ["digest"], "groupName": "digests"},
            {"matchDepNames": ["repository-catalog/**"], "groupName": "catalog"},
            {"matchPackageNames": ["*"], "groupName": "everything"},
            {"groupName": "everything"},
        )
        for entry in reaching:
            with self.subTest(entry=entry):
                config = changed(lambda c, e=entry: cast("list[Json]", c["packageRules"]).append(e))
                found = mod.violations(config)
                self.assertEqual(len(found), 1)
                self.assertIn("can match the governance imports", found[0])

    def test_deviations_are_reported(self) -> None:
        def drop_rule(key: str, value: str) -> Callable[[Json], object]:
            return lambda c: cast("list[Json]", c["packageRules"]).remove(rule(c, key, value))

        cases: dict[str, tuple[object, int]] = {
            "empty": ({}, 8),
            "no governor": (changed(lambda c: c.update(extends=["config:best-practices", WEEKLY])), 1),
            "platform automerge": (changed(lambda c: c.update(platformAutomerge=True)), 1),
            "short default age": (changed(lambda c: c.update(minimumReleaseAge="6 days")), 1),
            "unsupported age": (changed(lambda c: c.update(minimumReleaseAge="a week")), 1),
            "no major rule": (changed(drop_rule("matchUpdateTypes", MAJOR)), 1),
            "short major age": (changed(lambda c: rule(c, "matchUpdateTypes", MAJOR).update(minimumReleaseAge="13 days")), 1),
            "major delays cli": (
                changed(lambda c: strings(rule(c, "matchUpdateTypes", MAJOR), "matchPackageNames").remove(CLI_EXCLUSION)),
                1,
            ),
            "major delays action": (
                changed(lambda c: strings(rule(c, "matchUpdateTypes", MAJOR), "matchPackageNames").remove(ACTION_EXCLUSION)),
                1,
            ),
            "no actions rule": (changed(drop_rule("matchManagers", "github-actions")), 1),
            "actions delay action": (
                changed(lambda c: strings(rule(c, "matchManagers", "github-actions"), "matchPackageNames").remove(ACTION_EXCLUSION)),
                1,
            ),
            "actions only by file": (
                changed(lambda c: rule(c, "matchManagers", "github-actions").update(matchManagers=None, matchFileNames=[".github/**"])),
                2,
            ),
            "actions without exclusions": (changed(lambda c: rule(c, "matchManagers", "github-actions").pop("matchPackageNames")), 1),
            "no automerge": (changed(lambda c: rule(c, "matchUpdateTypes", "minor").update(automerge=False)), 1),
            "major automerge": (changed(lambda c: strings(rule(c, "matchUpdateTypes", "minor"), "matchUpdateTypes").append(MAJOR)), 1),
            "patch missing": (changed(lambda c: strings(rule(c, "matchUpdateTypes", "minor"), "matchUpdateTypes").remove("patch")), 1),
            "not an object": ([], 1),
            "malformed values": ({"extends": "x", "packageRules": ["x", {"matchUpdateTypes": "major"}]}, 8),
        }
        for name, (config, count) in cases.items():
            with self.subTest(name=name):
                self.assertEqual(len(mod.violations(config)), count)


class CommandTests(unittest.TestCase):
    def run_check(self, point: str, content: str | bytes | None) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory(prefix="renovate-baseline-") as temporary:
            repo = Path(temporary)
            for args in (
                ["init", "--quiet"],
                ["config", "user.name", "T"],
                ["config", "user.email", "t@example.invalid"],
                ["config", "commit.gpgsign", "false"],
            ):
                _ = subprocess.run(["git", *args], cwd=repo, check=True)
            if content is not None:
                _ = (repo / "renovate.json").write_bytes(content if isinstance(content, bytes) else content.encode())
            _ = subprocess.run(["git", "add", "."], cwd=repo, check=True)
            _ = subprocess.run(["git", "commit", "--quiet", "--allow-empty", "-m", "test: record"], cwd=repo, check=True)
            context = write_context(temporary, point)
            return subprocess.run([sys.executable, "-B", str(SCRIPT), context], cwd=repo, capture_output=True, text=True, check=False)

    def test_verdicts(self) -> None:
        text = json.dumps(BASELINE)
        self.assertEqual(self.run_check("pre-commit", text).returncode, 0)
        self.assertEqual(self.run_check("check", text).returncode, 0)
        self.assertEqual(self.run_check("pre-push", text).returncode, 0)
        missing = self.run_check("check", None)
        self.assertEqual(missing.returncode, 1)
        self.assertIn("missing", missing.stdout)
        self.assertEqual(self.run_check("pre-push", "{}").returncode, 1)

    def test_invalid_json_is_a_verdict(self) -> None:
        result = self.run_check("check", "{ not json")
        self.assertEqual(result.returncode, 1)
        self.assertIn("not valid JSON", result.stdout)

    def test_unsupported_point_and_binary_file_are_errors(self) -> None:
        self.assertEqual(self.run_check("commit-msg", json.dumps(BASELINE)).returncode, 2)
        self.assertEqual(self.run_check("check", b"\xff").returncode, 2)


if __name__ == "__main__":
    _ = unittest.main()
