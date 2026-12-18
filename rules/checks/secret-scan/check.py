"""Scan selected snapshots and outgoing commits with Gitleaks."""

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from itertools import batched
from pathlib import Path
from typing import IO, cast

type Json = dict[str, object]

LEAK_EXIT = 10
ARGUMENT_COUNT = 2
BATCH_HEADER_FIELDS = 3
# Keep the single --log-opts argument below the OS argument size limits.
COMMIT_BATCH_SIZE = 1000
# Imported rule resources must remain immutable.
sys.dont_write_bytecode = True

SNAPSHOTS = {"pre-commit": "worktree", "check": "worktree", "pre-push": "head"}


def load_json(data: str) -> object:
    return cast("object", json.loads(data))


def json_object(value: object, section: str) -> Json:
    if not isinstance(value, dict):
        raise TypeError(f"invalid {section} in run context")
    return cast("Json", value)


def load_context(context_file: str) -> Json:
    context = load_json(Path(context_file).read_text(encoding="utf-8"))
    return json_object(context, "document")


def execution_point(context: Json) -> str:
    point = context.get("execution_point")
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


def populate_commit(dest: Path, commit: str, *paths: str) -> None:
    # Read blobs directly: git archive honors export-ignore/export-subst.
    raw = command("git", "ls-tree", "-rz", commit, "--", *paths)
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


def scan(scanner: str, snapshot: Path, report: Path, *args: str, git_dir: str | None = None) -> list[Json]:
    # Gitleaks discovers its config and ignore list in the isolated source directory.
    env = {key: value for key, value in os.environ.items() if key not in ("GITLEAKS_CONFIG", "GITLEAKS_CONFIG_TOML")}
    if git_dir is not None:
        env["GIT_DIR"] = git_dir
        env["GIT_NO_REPLACE_OBJECTS"] = "1"
    report.unlink(missing_ok=True)
    result = subprocess.run(
        [
            scanner,
            *args,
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


def object_id(value: object) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", value) is None:
        raise ValueError("invalid object ID in push context")
    return value


def unavailable_range(update: Json, tip: str) -> RuntimeError:
    ref = update.get("remote_ref")
    if not isinstance(ref, str) or not ref:
        raise ValueError("missing destination ref in push context")
    message = f"pushed commit range is unavailable for {ref!a}"
    if update.get("kind") != "update":
        return RuntimeError(f"{message} (pushed {tip})")

    remote = object_id(update.get("remote_sha"))
    message = f"{message} (pushed {tip}, remote {remote})"
    git = ("git", "--no-replace-objects")
    env = {**os.environ, "GIT_NO_LAZY_FETCH": "1"}
    probe = subprocess.run(
        (*git, "rev-parse", "--verify", "--quiet", f"{remote}^{{commit}}"), env=env, capture_output=True, check=False
    ).returncode
    if probe == 1:
        return RuntimeError(f"{message}. The remote tip is missing locally. Fetch the remote and retry the push.")
    if probe != 0:
        return RuntimeError(f"{message}. Git could not check the remote tip (exit {probe}).")

    ancestry = subprocess.run((*git, "merge-base", "--is-ancestor", remote, tip), env=env, capture_output=True, check=False).returncode
    if ancestry == 1:
        return RuntimeError(f"{message}. Integrate the remote branch (for example with git pull --rebase), then retry the push.")
    if ancestry != 0:
        return RuntimeError(f"{message}. Git could not check ancestry (exit {ancestry}).")
    return RuntimeError(message)


def push_revisions(update: Json, tip: str, remote: object) -> list[str]:
    if update.get("kind") == "update":
        return [f"{object_id(update.get('remote_sha'))}..{tip}"]
    if update.get("kind") != "create":
        raise ValueError("unknown push update kind")
    omitted = update.get("omitted_commits")
    if type(omitted) is not int or omitted < 0:
        raise ValueError("invalid omitted commit count in push context")
    if omitted:
        if not isinstance(remote, str) or not remote:
            raise ValueError("missing remote name in push context")
        # Reconstruct the same range as Please Behave for a newly created ref.
        revisions = command("git", "rev-list", tip, "--not", f"--remotes={remote}").decode("ascii").splitlines()
    else:
        revisions = update.get("commits")
        if not isinstance(revisions, list):
            raise ValueError("missing commit list in push context")
    return [object_id(revision) for revision in cast("list[object]", revisions)]


def scan_push(scanner: str, base: Path, push: Json) -> list[Json]:
    updates = push.get("updates")
    if not isinstance(updates, list):
        raise TypeError("missing ref updates in push context")
    findings: list[Json] = []
    for index, value in enumerate(cast("list[object]", updates)):
        update = json_object(value, "push update")
        kind = update.get("kind")
        if kind == "delete":
            continue
        tip = object_id(update.get("local_sha"))
        if update.get("range_available") is not True:
            raise unavailable_range(update, tip)
        revisions = push_revisions(update, tip, push.get("remote"))
        if not revisions:
            continue
        config = base / f"push-{index}"
        config.mkdir()
        populate_commit(config, tip, ".gitleaks.toml", ".gitleaksignore")
        # Use the repository's objects without exposing its working-tree configuration to Gitleaks.
        git_dir = os.fsdecode(command("git", "rev-parse", "--absolute-git-dir").removesuffix(b"\n"))
        log_options = [
            "--root",
            "--diff-merges=first-parent",
            "--format=medium",
            "--no-color",
            "--no-ext-diff",
            "--no-textconv",
            "--src-prefix=a/",
            "--dst-prefix=b/",
        ]
        if kind == "create":
            log_options.append("--no-walk=unsorted")
        for batch in batched(revisions, COMMIT_BATCH_SIZE):
            options = " ".join([*log_options, *batch, "--"])
            findings.extend(scan(scanner, config, base / "report.json", "git", f"--log-opts={options}", git_dir=git_dir))
    return findings


def main() -> int:
    if len(sys.argv) != ARGUMENT_COUNT:
        raise ValueError("expected one argument: context file")
    context = load_context(sys.argv[1])
    point = execution_point(context)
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
            populate_commit(snapshot, "HEAD")
        findings = scan(scanner, snapshot, base / "report.json", "dir")
        scope = "current snapshot only"
        if point == "pre-push" and "push" in context:
            findings.extend(scan_push(scanner, base, json_object(context["push"], "push section")))
            scope = "current snapshot and outgoing commits"
        for finding in findings:
            print(f"FAIL: {finding['File']!a}: {finding['RuleID']!a}")
        if findings:
            print(f"Gitleaks detected {len(findings)} potential secret(s); values are not displayed.")
            return 1
        print(f"PASS: Gitleaks found no secrets ({point}, {scope})")
        return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(2)
    except Exception as error:
        print(f"ERROR: unexpected {type(error).__name__}", file=sys.stderr)
        raise SystemExit(2) from error
