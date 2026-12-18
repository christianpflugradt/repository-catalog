"""Require a root renovate.json that states the shared Renovate baseline."""

import json
import re
import stat
import subprocess
import sys
from pathlib import Path
from typing import cast

# Imported rule resources must remain immutable.
sys.dont_write_bytecode = True

type Json = dict[str, object]

SNAPSHOTS = {"pre-commit": "worktree", "check": "worktree", "pre-push": "head"}
ARGUMENT_COUNT = 2


def load_json(data: str | bytes) -> object:
    return cast("object", json.loads(data))


def execution_point(context_file: str) -> str:
    context = load_json(Path(context_file).read_text(encoding="utf-8"))
    point = cast("Json", context).get("execution_point") if isinstance(context, dict) else None
    if not isinstance(point, str) or not point:
        raise ValueError("run context has no execution point")
    return point


def select_snapshot(point: str) -> str:
    if point not in SNAPSHOTS:
        raise ValueError(f"unsupported execution point: {point}")
    return SNAPSHOTS[point]


def read_file(selected: str, name: str) -> bytes | None:
    """Return the bytes of a root file in the selected snapshot, or None when it is absent."""
    if selected == "head":
        listed = subprocess.run(["git", "ls-tree", "-z", "HEAD", "--", f":(literal){name}"], capture_output=True, check=False)
        if listed.returncode != 0:
            raise RuntimeError(listed.stderr.decode(errors="replace").strip())
        if not listed.stdout:
            return None
        if listed.stdout.split(b" ", 1)[0] not in (b"100644", b"100755"):
            raise RuntimeError(f"{name} is not a regular file in HEAD")
        shown = subprocess.run(["git", "show", f"HEAD:{name}"], capture_output=True, check=False)
        if shown.returncode != 0:
            raise RuntimeError(shown.stderr.decode(errors="replace").strip())
        return shown.stdout
    path = Path.cwd().resolve() / name
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode):
        raise RuntimeError(f"{name} is not a regular file")
    return path.read_bytes()


TARGET = "renovate.json"
GOVERNOR = "github>christianpflugradt/repository-catalog:renovate-governor"
WEEKLY_PRESET = ":maintainLockFilesWeekly"
DAILY_PRESET = ":maintainLockFilesDaily"
FREQUENT_SCHEDULES = ("schedule:daily", "schedule:weekly")
DEFAULT_DAYS = 7
SLOW_DAYS = 14
DAYS_PER_WEEK = 7
# The governor preset applies updates of these packages immediately; cooldown rules must not delay them.
# The governor is a mise tool and the action a GitHub Action, so a rule excludes only what it can match.
GOVERNOR_PACKAGE = "please-behave/cli"
ACTION_PACKAGE = "please-behave/action"
# The governance imports (repository-catalog and why-rules pins) are git-refs digests from custom.regex
# managers in these files. The presets group them and apply them without a cooldown; a later local rule
# that groups or delays them would override that and mix them with third-party updates.
GOVERNANCE_EFFECTS = ("groupName", "minimumReleaseAge")
GOVERNANCE_NAMES = ("repository-catalog", "why-rules")
GOVERNANCE_FILES = (".github", ".please", "mise.toml", ".mise.toml")
GOVERNANCE_MANAGERS = ("custom.regex", "regex")
GOVERNANCE_DATASOURCE = "git-refs"
GOVERNANCE_UPDATE_TYPE = "digest"
PATTERN_STARTS = ("*", "/")


def days(value: object) -> int:
    """Return a minimumReleaseAge such as "7 days" or "2 weeks" in days; 0 when absent or unsupported."""
    match = re.fullmatch(r"(\d+) (day|week)s?", value) if isinstance(value, str) else None
    return int(match.group(1)) * (DAYS_PER_WEEK if match.group(2) == "week" else 1) if match else 0


def items(value: object) -> list[object]:
    return cast("list[object]", value) if isinstance(value, list) else []


def has(rule: Json, key: str, value: str) -> bool:
    return value in items(rule.get(key))


def slow(rule: Json, *immediate: str) -> bool:
    """True when the rule delays updates for SLOW_DAYS without delaying the given immediate packages."""
    return days(rule.get("minimumReleaseAge")) >= SLOW_DAYS and all(has(rule, "matchPackageNames", f"!{name}") for name in immediate)


def positives(rule: Json, key: str) -> list[str]:
    return [value for value in items(rule.get(key)) if isinstance(value, str) and not value.startswith("!")]


def limited_to(rule: Json, key: str, governance: tuple[str, ...]) -> bool:
    """True when the matcher lists values without a governance one, or negates the first governance value."""
    listed = positives(rule, key)
    if listed:
        return not any(value in governance for value in listed)
    return has(rule, key, f"!{governance[0]}")


def names_governance(name: str) -> bool:
    return name.startswith(PATTERN_STARTS) or any(part in name for part in GOVERNANCE_NAMES)


def spares_governance(rule: Json) -> bool:
    """True when the rule cannot match a governance import pin."""
    if limited_to(rule, "matchManagers", GOVERNANCE_MANAGERS) or limited_to(rule, "matchDatasources", (GOVERNANCE_DATASOURCE,)):
        return True
    update_types = positives(rule, "matchUpdateTypes")
    if update_types and GOVERNANCE_UPDATE_TYPE not in update_types:
        return True
    for key in ("matchPackageNames", "matchDepNames"):
        names = positives(rule, key)
        if names and not any(names_governance(name) for name in names):
            return True
    files = positives(rule, "matchFileNames")
    return bool(files) and not any(name.startswith(GOVERNANCE_FILES + PATTERN_STARTS) for name in files)


def governance_violations(rules: list[Json]) -> list[str]:
    found: list[str] = []
    for number, rule in enumerate(rules, start=1):
        effects = [key for key in GOVERNANCE_EFFECTS if key in rule]
        if effects and not spares_governance(rule):
            found.append(
                " ".join(
                    [
                        f"packageRules entry {number} sets {' and '.join(effects)} and can match the governance imports:",
                        "limit it through matchManagers (without custom.regex), matchDatasources (without git-refs),",
                        "matchUpdateTypes (without digest), matchPackageNames, matchDepNames or matchFileNames",
                        "outside .github, .please and mise.toml",
                    ]
                )
            )
    return found


def exclusions(*names: str) -> str:
    return " and ".join(f"!{name}" for name in names)


def weekly_or_daily(config: Json, lock_maintenance: Json) -> bool:
    if WEEKLY_PRESET in items(config.get("extends")):
        return True
    return (
        lock_maintenance.get("enabled") is True
        and "schedule" not in lock_maintenance
        and any(schedule in items(lock_maintenance.get("extends")) for schedule in FREQUENT_SCHEDULES)
    )


def lock_maintenance_violations(config: Json) -> list[str]:
    value = config.get("lockFileMaintenance")
    lock_maintenance = cast("Json", value) if isinstance(value, dict) else {}
    found: list[str] = []
    if DAILY_PRESET in items(config.get("extends")):
        found.append(f"{DAILY_PRESET} does not exist in Renovate: use lockFileMaintenance.extends with schedule:daily and enabled = true")
    elif not weekly_or_daily(config, lock_maintenance):
        schedules = " or ".join(FREQUENT_SCHEDULES)
        found.append(
            " ".join(
                [
                    f"requires lock file maintenance at least weekly: extend {WEEKLY_PRESET}, or set lockFileMaintenance.enabled",
                    f"to true with lockFileMaintenance.extends containing {schedules} and no own schedule",
                ]
            )
        )
    if lock_maintenance.get("automerge") is not True:
        found.append("requires lockFileMaintenance.automerge = true")
    return found


def slow_rule_message(subject: str, *immediate: str) -> str:
    return " ".join(
        [
            f"requires a packageRules entry for {subject} with a minimumReleaseAge of at least {SLOW_DAYS} days",
            f"and matchPackageNames {exclusions(*immediate)}",
        ]
    )


def rule_violations(rules: list[Json]) -> list[str]:
    found: list[str] = []
    if not any(has(r, "matchUpdateTypes", "major") and slow(r, GOVERNOR_PACKAGE, ACTION_PACKAGE) for r in rules):
        found.append(slow_rule_message("major updates", GOVERNOR_PACKAGE, ACTION_PACKAGE))
    if not any(has(r, "matchManagers", "github-actions") and slow(r, ACTION_PACKAGE) for r in rules):
        found.append(slow_rule_message("GitHub Actions", ACTION_PACKAGE))
    if not any(
        r.get("automerge") is True
        and has(r, "matchUpdateTypes", "minor")
        and has(r, "matchUpdateTypes", "patch")
        and not has(r, "matchUpdateTypes", "major")
        for r in rules
    ):
        found.append("requires a packageRules entry with automerge = true for minor and patch updates but not major ones")
    return found + governance_violations(rules)


def violations(config: object) -> list[str]:
    """Return what the parsed renovate.json lacks. Everything else in it is the repository's own."""
    if not isinstance(config, dict):
        return ["must be a JSON object"]
    declared = cast("Json", config)
    found: list[str] = []
    if GOVERNOR not in items(declared.get("extends")):
        found.append(f"must extend {GOVERNOR}")
    found += lock_maintenance_violations(declared)
    if declared.get("platformAutomerge") is not False:
        found.append("requires platformAutomerge = false")
    if days(declared.get("minimumReleaseAge")) < DEFAULT_DAYS:
        found.append(f"requires a minimumReleaseAge of at least {DEFAULT_DAYS} days")
    rules = [cast("Json", rule) for rule in items(declared.get("packageRules")) if isinstance(rule, dict)]
    return found + rule_violations(rules)


def main() -> int:
    if len(sys.argv) != ARGUMENT_COUNT:
        raise ValueError("expected one argument: context file")
    point = execution_point(sys.argv[1])
    content = read_file(select_snapshot(point), TARGET)
    if content is None:
        print(f"FAIL: {TARGET} is missing")
        return 1
    try:
        config = load_json(content.decode("utf-8"))
    except json.JSONDecodeError as exc:
        print(f"FAIL: {TARGET} is not valid JSON ({exc.msg} at line {exc.lineno})")
        return 1
    found = violations(config)
    for message in found:
        print(f"FAIL: {TARGET} {message}")
    if not found:
        print(f"PASS: {TARGET} states the baseline ({point})")
    return 1 if found else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(2)
    except Exception as error:
        print(f"ERROR: unexpected {type(error).__name__}", file=sys.stderr)
        raise SystemExit(2) from error
