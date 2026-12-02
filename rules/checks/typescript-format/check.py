"""Check formatting of exactly the tracked JavaScript and TypeScript sources."""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import cast

CONFIG = Path("biome.jsonc")
SOURCES = {".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"}


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z"], check=True, capture_output=True)
    tracked = {Path(os.fsdecode(path)) for path in result.stdout.split(b"\0") if path}
    if not any(path.suffix in {".ts", ".tsx"} for path in tracked):
        print("FAIL: No tracked TypeScript sources")
        return 1
    if (
        CONFIG not in tracked
        or not CONFIG.is_file()
        or any(path.name in {"biome.json", CONFIG.name} and path != CONFIG for path in tracked)
    ):
        print(f"FAIL: Track only the root {CONFIG} for Biome")
        return 1
    sources = sorted(path for path in tracked if path.suffix in SOURCES)
    result = subprocess.run(
        [
            "biome",
            "format",
            f"--config-path={CONFIG}",
            "--vcs-enabled=false",
            "--reporter=json",
            "--max-diagnostics=none",
            *(f"./{path}" for path in sources),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode not in {0, 1} or not result.stdout:
        raise RuntimeError("Biome could not format with the root configuration")
    report = cast("dict[str, object]", json.loads(result.stdout))
    summary = cast("dict[str, int]", report["summary"])
    if summary["changed"] != 0 or summary["skipped"] != 0 or summary["unchanged"] != len(sources):
        raise RuntimeError(f"Biome format processed {summary['unchanged']} of {len(sources)} tracked sources")
    diagnostics = cast("list[dict[str, object]]", report["diagnostics"])
    if any(not str(entry["category"]).startswith(("format", "parse")) for entry in diagnostics):
        raise RuntimeError("Biome reported a tooling or configuration diagnostic")
    if result.returncode and not diagnostics:
        raise RuntimeError("Biome format exited without a verdict")
    for entry in diagnostics:
        location = cast("dict[str, object]", entry["location"])
        print(f"FAIL: {location['path']}: {entry['category']}")
    return int(bool(diagnostics))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(2) from error
    except Exception as error:
        print(f"ERROR: could not verify TypeScript formatting ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(2) from error
