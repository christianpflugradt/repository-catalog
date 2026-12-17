"""Lint the GitHub workflows with jactionlint when the repository tracks any."""

import subprocess
import sys

JACTIONLINT = ["jactionlint", "--profile", "correctness"]


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z", "--", ".github/workflows"], check=True, capture_output=True)
    if not any(path.endswith((b".yml", b".yaml")) for path in result.stdout.split(b"\0")):
        print("No tracked workflows")
        return 0
    result = subprocess.run(JACTIONLINT, check=False)
    if result.returncode not in {0, 1}:
        raise RuntimeError(f"jactionlint exited {result.returncode}")
    return result.returncode


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: could not lint workflows ({type(error).__name__}: {error})", file=sys.stderr)
        raise SystemExit(2) from error
