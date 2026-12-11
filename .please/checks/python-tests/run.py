"""Run Rule, adapter, workflow-tooling and action tests, each in its own interpreter."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from operator import itemgetter
from pathlib import Path
from time import perf_counter


def run_test(test: Path) -> tuple[float, str | None]:
    start = perf_counter()
    result = subprocess.run(
        [sys.executable, "-B", str(test)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        check=False,
    )
    return perf_counter() - start, result.stdout if result.returncode else None


def main() -> int:
    tests = sorted(
        path
        for top in ("rules", "adapters", ".github/scripts", "actions")
        for path in Path(top).rglob("test_*.py")
        if "node_modules" not in path.parts  # Installed dependencies bring their own tests.
    )
    failed = False
    timings: list[tuple[Path, float]] = []
    with ThreadPoolExecutor(max_workers=os.cpu_count() or 1) as executor:
        for test, (duration, failure_output) in zip(tests, executor.map(run_test, tests), strict=True):
            timings.append((test, duration))
            if failure_output is not None:
                failed = True
                print(f"FAIL: {test}", file=sys.stderr)
                if failure_output:
                    print(failure_output, end="" if failure_output.endswith("\n") else "\n", file=sys.stderr)

    if timings:
        print("Slowest Python test files:")
        for test, duration in sorted(timings, key=itemgetter(1), reverse=True)[:5]:
            print(f"  {duration:.2f} s  {test}")
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:  # A crash is a technical failure, never a FAIL verdict.
        print(f"ERROR: {type(error).__name__}: {error}", file=sys.stderr)
        raise SystemExit(2) from error
