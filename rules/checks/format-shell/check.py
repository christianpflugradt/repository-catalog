"""Run shfmt in diff mode on all tracked *.sh files; no scripts means PASS."""

import os
import subprocess
import sys
from pathlib import Path

SUCCESS = 0
FORMAT_DIFFERENCE = 1


def main() -> int:
    listed = subprocess.run(["git", "ls-files", "-z", "--", "*.sh"], capture_output=True, check=False)
    if listed.returncode:
        raise RuntimeError("git ls-files failed")
    scripts = sorted(os.fsdecode(path) for path in listed.stdout.split(b"\0") if path and Path(os.fsdecode(path)).is_file())
    if not scripts:
        print("PASS: no shell scripts to check")
        return 0
    result = subprocess.run(["shfmt", "-d", "--", *scripts], capture_output=True, text=True, check=False)
    if result.returncode == SUCCESS:
        print(f"PASS: shfmt found no formatting differences in {len(scripts)} scripts")
        return 0
    # shfmt also exits 1 for syntax errors, but only differences appear on standard output.
    if result.returncode == FORMAT_DIFFERENCE and result.stdout:
        print(result.stdout, end="")
        print("FAIL: shfmt would reformat these scripts; run mise run format")
        return 1
    raise RuntimeError(f"shfmt failed (exit {result.returncode}): {result.stderr.strip()}")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(2)
    except Exception as exc:  # A crash is a technical failure, never a FAIL verdict.
        print(f"ERROR: unexpected {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(2) from exc
