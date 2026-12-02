"""Verify formatting without changing the consumer's files."""

import os
import subprocess
import sys
from pathlib import Path


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z", "--", "*.py"], check=True, capture_output=True)
    scripts = sorted({os.fsdecode(path) for path in result.stdout.split(b"\0") if path})
    if not scripts:
        print("FAIL: no tracked Python sources")
        return 1
    if not all(Path(path).is_file() for path in scripts):
        raise FileNotFoundError("Tracked Python source is missing")
    command = ["ruff", "format", "--check", "--config", ".ruff.toml", "--no-force-exclude", "--no-cache", "--"]
    result = subprocess.run([*command, *scripts], capture_output=True, text=True, check=False)
    if result.returncode not in {0, 1} or (result.returncode == 1 and not result.stdout):
        raise RuntimeError(f"Ruff exited {result.returncode}")
    print(result.stdout, end="")
    return result.returncode


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: could not verify Python formatting ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
