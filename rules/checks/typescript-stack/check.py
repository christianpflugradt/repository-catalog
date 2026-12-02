"""Verify the npm and Biome stack of a TypeScript repository."""

import os
import subprocess
import sys
from pathlib import Path

ALTERNATIVES = {"yarn.lock", "pnpm-lock.yaml", "bun.lock", "bun.lockb"}
ALTERNATIVE_PREFIXES = (".yarnrc", ".eslintrc", "eslint.config.", ".prettierrc", "prettier.config.")


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z"], check=True, capture_output=True)
    tracked = {Path(os.fsdecode(path)) for path in result.stdout.split(b"\0") if path}
    failures = [] if any(path.suffix in {".ts", ".tsx"} for path in tracked) else ["No tracked TypeScript sources"]
    for path in sorted(tracked):
        if path.name == "package.json" and path.with_name("package-lock.json") not in tracked:
            failures.append(f"{path}: track a package-lock.json alongside this manifest")
        if path.name in ALTERNATIVES or path.name.startswith(ALTERNATIVE_PREFIXES):
            failures.append(f"{path}: use npm and Biome")
    for failure in failures:
        print(f"FAIL: {failure}")
    return int(bool(failures))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: could not verify the TypeScript stack ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
