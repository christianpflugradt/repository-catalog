"""Validate the commit-message check."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def write_context(directory: Path, point: str, **fields: object) -> str:
    path = Path(directory) / f"context-{point}.json"
    _ = path.write_text(json.dumps({"execution_point": point, **fields}))
    return str(path)


ROOT = Path(__file__).resolve().parents[3]
RULE = ROOT / "rules/checks/commit-message"


def run(args: list[str], *, env: dict[str, str], expected: int = 0) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(args, env=env, text=True, capture_output=True, check=False)
    if result.returncode != expected:
        raise AssertionError((args, result.returncode, result.stdout, result.stderr))
    return result


def script_tests(root: Path) -> None:
    message = root / "commit message.txt"
    scopes = root / "allowed scopes.txt"
    _ = scopes.write_text("cli\nconfig\ndocs\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PLEASE_")}

    def check(expected: int, point: str = "commit-msg", context: str | None = None, scopes_file: Path = scopes) -> None:
        context = context or write_context(root, point, commit_message={"file": str(message)})
        _ = run([sys.executable, str(RULE / "check.py"), context, str(scopes_file)], env=env, expected=expected)

    accepted = [f"{kind}: describe the change" for kind in (RULE / "commit-types.txt").read_text().splitlines()]
    accepted += ["feat(cli)!: change behavior", "fix!: change behavior", "docs: explain\n\nDetails."]
    rejected = [
        "",
        "\nfeat: hidden",
        "feat:",
        "feat: ",
        "feat: \t",
        "feat:no space",
        "unknown: change",
        "FEAT: change",
        "fix(other): change",
        "fix(): change",
        "fix(cli: change",
        "fix(cli)): change",
        "fix(cli)!!: change",
    ]
    for code, messages in [(0, accepted), (1, rejected)]:
        for text in messages:
            _ = message.write_text(text)
            check(code)
    _ = message.write_text("feat(cli): add command\n")
    check(2, point="pre-commit")
    check(2, scopes_file=root / "missing")
    check(2, context=write_context(root, "commit-msg", commit_message={"file": str(root / "missing")}))
    check(2, context=write_context(root, "commit-msg"))
    check(2, context=str(root / "missing.json"))
    _ = run([sys.executable, str(RULE / "check.py")], env=env, expected=2)
    print(f"Script tests passed: {len(accepted) + len(rejected)} messages and missing context/resources.")


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="ruleset-tests-") as directory:
        root = Path(directory)
        script_tests(root)


if __name__ == "__main__":
    main()
