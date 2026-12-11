"""Scan the working tree or HEAD contents with Gitleaks, without Git history."""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import IO, cast

type Json = dict[str, object]

LEAK_EXIT = 10
ARGUMENT_COUNT = 2
BATCH_HEADER_FIELDS = 3
# Imported rule resources must remain immutable.
sys.dont_write_bytecode = True

SNAPSHOTS = {"pre-commit": "worktree", "check": "worktree", "pre-push": "head"}


def load_json(data: str) -> object:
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


def command(*args: str) -> bytes:
    result = subprocess.run(args, capture_output=True, check=False)
    if result.returncode:
        # Tool diagnostics can contain sensitive content; do not echo them.
        raise RuntimeError(f"{args[0]} failed (exit {result.returncode})")
    return result.stdout


def target_path(dest: Path, raw: bytes) -> Path:
    relative = Path(os.fsdecode(raw))
    if relative.is_absolute() or ".." in relative.parts:
        raise RuntimeError("unsafe snapshot path")
    target = dest / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def populate_worktree(dest: Path) -> None:
    index = command("git", "ls-files", "--stage", "-z")
    if any(entry.startswith(b"160000 ") for entry in index.split(b"\0")):
        raise RuntimeError("Git submodules are outside snapshot coverage")
    raw = command("git", "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    for rel in sorted(set(raw.split(b"\0")) - {b""}):
        source = Path(os.fsdecode(rel))
        # A tracked directory may have been replaced by a symlink locally.
        if any(part.is_symlink() for part in (source, *source.parents)):
            continue
        try:
            mode = source.stat().st_mode
        except FileNotFoundError:
            continue  # Deleted working-tree files have no current contents.
        if not stat.S_ISREG(mode):
            raise RuntimeError(f"unsupported working-tree entry {str(source)!a}")
        _ = shutil.copyfile(source, target_path(dest, rel))


def read_blob(requests: IO[bytes], responses: IO[bytes], oid: bytes) -> bytes:
    _ = requests.write(oid + b"\n")
    requests.flush()
    header = responses.readline().split()
    if len(header) != BATCH_HEADER_FIELDS or header[1] != b"blob":
        raise RuntimeError("git cat-file returned no blob")
    content = responses.read(int(header[2]))
    if responses.read(1) != b"\n":
        raise RuntimeError("git cat-file returned a truncated blob")
    return content


def populate_commit(dest: Path) -> None:
    # Read blobs directly: git archive honors export-ignore/export-subst.
    raw = command("git", "ls-tree", "-rz", "HEAD")
    entries: list[tuple[bytes, bytes]] = []
    for entry in raw.split(b"\0"):
        if not entry:
            continue
        metadata, rel = entry.split(b"\t", 1)
        mode, kind, oid = metadata.split()
        if mode == b"120000":
            continue  # Never follow symlinks.
        if kind != b"blob" or mode not in (b"100644", b"100755"):
            raise RuntimeError(f"unsupported commit entry {os.fsdecode(rel)!a}")
        entries.append((rel, oid))
    # One process for all blobs; a process per file dominates the pre-push duration.
    with subprocess.Popen(
        ["git", "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    ) as batch:
        if batch.stdin is None or batch.stdout is None:
            raise RuntimeError("git cat-file has no pipes")
        for rel, oid in entries:
            _ = target_path(dest, rel).write_bytes(read_blob(batch.stdin, batch.stdout, oid))
        batch.stdin.close()
        if batch.wait():
            raise RuntimeError(f"git failed (exit {batch.returncode})")


def is_finding(item: object) -> bool:
    if not isinstance(item, dict):
        return False
    finding = cast("Json", item)
    return all(isinstance(finding.get(key), str) and finding[key] for key in ("File", "RuleID"))


def findings_from(report: Path, status: int) -> list[Json]:
    if status not in (0, LEAK_EXIT):
        raise RuntimeError(f"gitleaks failed (exit {status}); check the tool and scanner configuration")
    findings = load_json(report.read_text(encoding="utf-8"))
    if not isinstance(findings, list) or not all(is_finding(item) for item in cast("list[object]", findings)):
        raise ValueError("invalid Gitleaks findings report")
    listed = cast("list[Json]", findings)
    if bool(listed) != (status == LEAK_EXIT):
        raise ValueError("Gitleaks exit status and findings report disagree")
    return listed


def scan(scanner: str, snapshot: Path, report: Path) -> list[Json]:
    # Use scanner configuration from the selected snapshot, including its
    # .gitleaksignore, rather than files from the caller's working tree.
    env = {key: value for key, value in os.environ.items() if key not in ("GITLEAKS_CONFIG", "GITLEAKS_CONFIG_TOML")}
    result = subprocess.run(
        [
            scanner,
            "dir",
            "--no-banner",
            "--redact",
            "--exit-code",
            str(LEAK_EXIT),
            "--report-format",
            "json",
            "--report-path",
            str(report),
            ".",
        ],
        cwd=snapshot,
        env=env,
        capture_output=True,
        check=False,
    )
    return findings_from(report, result.returncode)


def main() -> int:
    if len(sys.argv) != ARGUMENT_COUNT:
        raise ValueError("expected one argument: context file")
    point = execution_point(sys.argv[1])
    selected = select_snapshot(point)
    found = shutil.which("gitleaks")
    if found is None:
        raise RuntimeError("gitleaks is not installed or is not on PATH")
    scanner = str(Path(found).resolve())
    with tempfile.TemporaryDirectory(prefix="please-secret-scan-") as temp:
        base = Path(temp)
        snapshot = base / "snapshot"
        snapshot.mkdir()
        if selected == "worktree":
            populate_worktree(snapshot)
        else:
            populate_commit(snapshot)
        findings = scan(scanner, snapshot, base / "report.json")
        for finding in findings:
            print(f"FAIL: {finding['File']!a}: {finding['RuleID']!a}")
        if findings:
            print(f"Gitleaks detected {len(findings)} potential secret(s); values are not displayed.")
            return 1
        print(f"PASS: Gitleaks found no secrets ({point}, current snapshot only)")
        return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(2)
    except Exception as error:
        print(f"ERROR: unexpected {type(error).__name__}", file=sys.stderr)
        raise SystemExit(2) from error
