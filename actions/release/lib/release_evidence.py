"""Release candidate evidence used directly by GitHub Actions.

The candidate artifacts are listed in the repository's policy file (RELEASE_ARTIFACTS_POLICY, default .github/release-artifacts.json)."""

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
from collections.abc import Callable, Mapping
from pathlib import Path, PurePosixPath
from typing import TypedDict, TypeGuard, cast

WORKFLOW = ".github/workflows/release.yml"
CANDIDATES = Path("release-candidate")
JSON_LIMIT = 1024 * 1024
GIT_TIMEOUT = 15
CONTROL_LIMIT = 32
MAX_TARGETS = 64
MODE_MASK = 0o777
REPOSITORY_PATTERN = r"(?:please-behave|christianpflugradt|why-first)/[A-Za-z0-9_.-]+"
PASS_EXIT = 0
ERROR_EXIT = 2


class Policy(TypedDict):
    root: str
    targets: dict[str, list[str]]
    repository: str
    workflow: str


class Context(TypedDict):
    schema_version: int
    repository: str
    workflow: str
    source_sha: str
    version: str
    run_id: str
    run_attempt: str


class Record(Context):
    target: str
    artifacts: dict[str, str]


def require(condition: object, message: str) -> None:
    if not condition:
        raise ValueError(message)


def is_object(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict)


def is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        require(key not in result, "Duplicate JSON field")
        result[key] = value
    return result


def read_json(path: Path) -> object:
    require(path.is_file() and not path.is_symlink(), f"Missing regular JSON file: {path}")
    require(path.stat().st_size <= JSON_LIMIT, "JSON exceeds the size limit")
    return cast("object", json.loads(path.read_text(), object_pairs_hook=unique_object))


def relative(value: object, *, root: bool = False) -> Path:
    value = value if isinstance(value, str) else ""
    require(value and "\\" not in value and not any(ord(char) < CONTROL_LIMIT for char in value), "Invalid relative path")
    path = PurePosixPath(value)
    require(
        not path.is_absolute() and ".." not in path.parts and ((value == "." and root) or (str(path) == value and value != ".")),
        "Unsafe relative path",
    )
    return Path(value)


def regular(path: Path) -> Path:
    require(not any(part.is_symlink() for part in [path, *path.parents]), "Symlinks are forbidden")
    require(path.is_file(), f"Missing artifact: {path}")
    return path


def digest(path: Path) -> str:
    with regular(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def artifact_paths(files: object) -> list[str]:
    names = [file for file in files if isinstance(file, str)] if is_list(files) else []
    require(names and is_list(files) and len(names) == len(files), "Missing artifact paths")
    require(len(names) == len(set(names)), "Duplicate artifact paths")
    for name in names:
        _ = relative(name.replace("{version}", "1.2.3"))
        bare = name.replace("{version}", "")
        require("{" not in bare and "}" not in bare, "Unsupported artifact path substitution")
    return names


def policy_from(path: str, env: Mapping[str, str]) -> Policy:
    """The candidate artifacts come from the repository's policy file; its identity comes from the workflow context."""
    data = read_json(Path(path))
    if not is_object(data) or set(data) != {"root", "targets"}:
        raise ValueError("Invalid artifact policy fields")
    repository = env.get("GITHUB_REPOSITORY", "")
    require(re.fullmatch(REPOSITORY_PATTERN, repository), "Invalid repository")
    root = relative(data["root"], root=True)
    targets = data["targets"]
    if not is_object(targets) or not 1 <= len(targets) <= MAX_TARGETS:
        raise ValueError("Missing candidate targets")
    checked: dict[str, list[str]] = {}
    for target, files in targets.items():
        require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", target), "Invalid target")
        checked[target] = artifact_paths(files)
    return Policy(root=str(root), targets=checked, repository=repository, workflow=WORKFLOW)


def identity(policy: Policy, env: Mapping[str, str], head: str) -> Context:
    version = env.get("EXPECTED_RELEASE_VERSION", "")
    require(
        re.fullmatch(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)(?:-[0-9A-Za-z]+(?:[.-][0-9A-Za-z]+)*)?", version),
        "Invalid planned release version",
    )
    require(re.fullmatch(r"[0-9a-f]{40}", head) and head == env.get("GITHUB_SHA"), "Checkout differs from planned source")
    require(env.get("GITHUB_REF") == "refs/heads/main", "Release requires main")
    require(env.get("GITHUB_REPOSITORY") == policy["repository"], "Unexpected repository")
    require(
        env.get("GITHUB_WORKFLOW_REF") == policy["repository"] + "/" + policy["workflow"] + "@refs/heads/main",
        "Unexpected release workflow",
    )
    run, attempt = env.get("GITHUB_RUN_ID", ""), env.get("GITHUB_RUN_ATTEMPT", "")
    require(re.fullmatch(r"[1-9][0-9]*", run) and re.fullmatch(r"[1-9][0-9]*", attempt), "Invalid run or attempt")
    return Context(
        schema_version=1,
        repository=policy["repository"],
        workflow=policy["workflow"],
        source_sha=head,
        version=version,
        run_id=run,
        run_attempt=attempt,
    )


def artifact_hashes(policy: Policy, target: str, version: str) -> dict[str, str]:
    require(target in policy["targets"], "Unexpected candidate target")
    root = relative(policy["root"], root=True)
    result: dict[str, str] = {}
    for template in policy["targets"][target]:
        name = template.replace("{version}", version)
        require(name not in result, "Duplicate resolved artifact paths")
        result[name] = digest(root / relative(name))
    return result


def package_candidate(policy: Policy, target: str, version: str) -> None:
    """Archive exactly the files the policy lists for the target, so Publish can restore the tested candidate."""
    root = relative(policy["root"], root=True)
    require(not CANDIDATES.is_symlink(), "Unsafe candidate directory")
    CANDIDATES.mkdir(exist_ok=True)
    path = CANDIDATES / f"{target}.tar"
    require(not path.exists() and not path.is_symlink(), "Candidate archive already exists")
    with tarfile.open(path, "w") as archive:
        for name in artifact_hashes(policy, target, version):
            archive.add(regular(root / name), arcname=name, recursive=False)


def extract_member(archive: tarfile.TarFile, member: tarfile.TarInfo, root: Path) -> None:
    destination = root / relative(member.name)
    require(not any(part.is_symlink() for part in [destination.parent, *destination.parent.parents]), "Symlinks are forbidden")
    destination.parent.mkdir(parents=True, exist_ok=True)
    source = archive.extractfile(member)
    if source is None:
        raise ValueError("Candidate archives hold regular files only")
    with source, destination.open("wb") as output:
        shutil.copyfileobj(source, output)
    destination.chmod(stat.S_IMODE(member.mode) & MODE_MASK)


def unpack_target(root: Path, target: str, templates: list[str], version: str) -> None:
    expected = [template.replace("{version}", version) for template in templates]
    with tarfile.open(CANDIDATES / f"{target}.tar", "r:") as archive:
        members = archive.getmembers()
        require(sorted(member.name for member in members) == sorted(expected), f"Candidate archive differs from the policy: {target}")
        require(all(member.isreg() for member in members), "Candidate archives hold regular files only")
        for member in members:
            extract_member(archive, member, root)


def unpack_candidates(policy: Policy, version: str) -> None:
    """Restore the candidate files of every target from their archives, and nothing the policy does not list."""
    require(CANDIDATES.is_dir() and not CANDIDATES.is_symlink(), "Missing candidate directory")
    require(
        {path.name for path in CANDIDATES.iterdir()} == {f"{target}.tar" for target in policy["targets"]},
        "Incomplete or unexpected candidate archive set",
    )
    root = relative(policy["root"], root=True)
    for target, templates in policy["targets"].items():
        unpack_target(root, target, templates, version)


def expected_record(context: Context, target: str, artifacts: dict[str, str]) -> Record:
    return Record(**context, target=target, artifacts=artifacts)


def record(policy: Policy, env: Mapping[str, str], head: str) -> None:
    context = identity(policy, env, head)
    target = env.get("RELEASE_TARGET", "")
    hashes = artifact_hashes(policy, target, context["version"])
    directory = Path("release-evidence")
    require(not directory.is_symlink(), "Unsafe evidence directory")
    directory.mkdir(exist_ok=True)
    path = directory / f"{target}.json"
    require(not path.exists() and not path.is_symlink(), "Candidate evidence already exists")
    _ = path.write_text(json.dumps(expected_record(context, target, hashes), indent=2, sort_keys=True) + "\n")
    package_candidate(policy, target, context["version"])


def verify(policy: Policy, env: Mapping[str, str], head: str) -> None:
    context = identity(policy, env, head)
    unpack_candidates(policy, context["version"])
    directory = Path("release-evidence")
    require(directory.is_dir() and not directory.is_symlink(), "Missing evidence directory")
    require(
        {path.name for path in directory.iterdir()} == {f"{target}.json" for target in policy["targets"]},
        "Incomplete or unexpected candidate evidence set",
    )
    for target in policy["targets"]:
        data = read_json(directory / f"{target}.json")
        require(is_object(data) and type(data.get("schema_version")) is int, "Invalid evidence schema")
        expected = expected_record(context, target, artifact_hashes(policy, target, context["version"]))
        require(data == expected, f"Candidate identity or checksums differ: {target}")


def main() -> int:
    operations: dict[str, Callable[[Policy, Mapping[str, str], str], None]] = {"record": record, "verify": verify}
    try:
        require(sys.argv[1:] in (["record"], ["verify"]), "Usage: release_evidence.py record|verify")
        operation = sys.argv[1]
        policy = policy_from(os.environ.get("RELEASE_ARTIFACTS_POLICY", ".github/release-artifacts.json"), os.environ)
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, timeout=GIT_TIMEOUT).strip()
        operations[operation](policy, os.environ, head)
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
        print(f"ERROR: release contract could not be established: {error}", file=sys.stderr)
        return ERROR_EXIT
    print(f"PASS: {operation} verified source, version, workflow attempt and artifact hashes")
    return PASS_EXIT


if __name__ == "__main__":
    sys.exit(main())
