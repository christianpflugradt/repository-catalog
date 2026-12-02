"""Offline candidate evidence checks without installing or invoking governance."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import shutil
import tarfile
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast
from unittest.mock import patch

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from . import release_evidence as evidence
    from .release_evidence import Policy
else:
    spec = importlib.util.spec_from_file_location("evidence", Path(__file__).with_name("release_evidence.py"))
    evidence = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(evidence)

VERSION = "1.3.0"
EXECUTABLE = 0o755
type Member = tuple[tarfile.TarInfo, bytes]


@dataclass(frozen=True)
class Fixture:
    root: Path
    head: str
    env: dict[str, str]
    policy: Policy

    @property
    def archive(self) -> Path:
        return self.root / "release-candidate" / "macos.tar"


def parse(text: str) -> dict[str, object]:
    data = cast("object", json.loads(text))
    if not evidence.is_object(data):
        raise AssertionError(text)
    return data


@contextlib.contextmanager
def prepared() -> Generator[Fixture]:
    with tempfile.TemporaryDirectory() as scratch, contextlib.chdir(scratch):
        root = Path(scratch)
        head = "a" * 40
        _ = (root / "policy.json").write_text(
            json.dumps({"root": "dist", "targets": {"macos": ["App-{version}.zip", "metadata.json", "SHA256SUMS"]}})
        )
        env = {
            "EXPECTED_RELEASE_VERSION": VERSION,
            "GITHUB_SHA": head,
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_REPOSITORY": "christianpflugradt/PassingBy",
            "GITHUB_WORKFLOW_REF": "christianpflugradt/PassingBy/.github/workflows/release.yml@refs/heads/main",
            "GITHUB_RUN_ID": "123",
            "GITHUB_RUN_ATTEMPT": "1",
        }
        policy = evidence.policy_from(str(root / "policy.json"), env)
        for name in {name for names in policy["targets"].values() for name in names}:
            path = root / policy["root"] / name.replace("{version}", VERSION)
            path.parent.mkdir(parents=True, exist_ok=True)
            _ = path.write_text("tested source")
        for target in policy["targets"]:
            evidence.record(policy, {**env, "RELEASE_TARGET": target}, head)
        yield Fixture(root, head, env, policy)


def rewrite_archive(path: Path, change: Callable[[list[Member]], list[Member]]) -> None:
    """Rebuild the candidate archive after `change` edited its members as (TarInfo, bytes) pairs."""
    members: list[Member] = []
    with tarfile.open(path, "r:") as archive:
        for member in archive.getmembers():
            source = archive.extractfile(member)
            members.append((member, source.read() if source else b""))
    with tarfile.open(path, "w") as archive:
        for info, data in change(members):
            archive.addfile(info, io.BytesIO(data) if info.isreg() else None)


class ReleaseEvidenceTests(unittest.TestCase):
    def test_policy_takes_identity_from_the_context_and_rejects_unknown_fields(self) -> None:
        with prepared() as fx:
            self.assertEqual(fx.policy["repository"], "christianpflugradt/PassingBy")
            self.assertEqual(fx.policy["workflow"], ".github/workflows/release.yml")
            path = fx.root / "policy.json"
            _ = path.write_text(json.dumps({"root": "dist", "targets": {"macos": ["a"]}, "schema_version": 1}))
            with self.assertRaises(ValueError):
                _ = evidence.policy_from(str(path), fx.env)
            _ = path.write_text(json.dumps({"root": "dist", "targets": {"macos": ["a"]}}))
            with self.assertRaises(ValueError):
                _ = evidence.policy_from(str(path), {**fx.env, "GITHUB_REPOSITORY": "attacker/repo"})

    def test_policy_accepts_every_organization_that_hosts_repositories(self) -> None:
        with prepared() as fx:
            for repository in ("please-behave/cli", "christianpflugradt/PassingBy", "why-first/why-mcp"):
                with self.subTest(repository=repository):
                    policy = evidence.policy_from(str(fx.root / "policy.json"), {**fx.env, "GITHUB_REPOSITORY": repository})
                    self.assertEqual(policy["repository"], repository)

    def test_all_candidates_verify_without_running_governance(self) -> None:
        with prepared() as fx:
            with patch("subprocess.run", side_effect=AssertionError("No governance invocation")):
                evidence.verify(fx.policy, fx.env, fx.head)
            self.assertFalse((fx.root / ".git/hooks").exists())

    def test_missing_extra_mismatched_or_modified_evidence_is_rejected(self) -> None:
        with prepared() as fx:
            path = next((fx.root / "release-evidence").iterdir())
            original = path.read_text()
            changes: list[tuple[str, object]] = [
                ("version", "9.9.9"),
                ("source_sha", "b" * 40),
                ("run_id", "456"),
                ("run_attempt", "2"),
                ("repository", "other/repository"),
                ("target", "other"),
                ("workflow", ".github/workflows/other.yml"),
                ("artifacts", {}),
            ]
            for field, value in changes:
                with self.subTest(field=field):
                    data = parse(original)
                    data[field] = value
                    _ = path.write_text(json.dumps(data))
                    with self.assertRaises(ValueError):
                        evidence.verify(fx.policy, fx.env, fx.head)
                    _ = path.write_text(original)
            path.unlink()
            with self.assertRaises(ValueError):
                evidence.verify(fx.policy, fx.env, fx.head)
            _ = path.write_text(original)
            extra = path.with_name("unexpected.json")
            _ = extra.write_text(original)
            with self.assertRaises(ValueError):
                evidence.verify(fx.policy, fx.env, fx.head)
            extra.unlink()

    def test_publish_restores_the_candidate_from_the_archives(self) -> None:
        with prepared() as fx:
            names = [name.replace("{version}", VERSION) for name in fx.policy["targets"]["macos"]]
            for name in names:
                (fx.root / fx.policy["root"] / name).chmod(EXECUTABLE)
            fx.archive.unlink()
            evidence.package_candidate(fx.policy, "macos", VERSION)
            fresh = fx.root.parent / (fx.root.name + "-publish")
            fresh.mkdir()
            self.addCleanup(shutil.rmtree, fresh)
            _ = shutil.copytree(fx.root / "release-evidence", fresh / "release-evidence")
            _ = shutil.copytree(fx.root / "release-candidate", fresh / "release-candidate")
            with contextlib.chdir(fresh):
                evidence.verify(fx.policy, fx.env, fx.head)
            for name in names:
                restored = fresh / fx.policy["root"] / name
                self.assertEqual(restored.read_text(), "tested source")
                self.assertEqual(restored.stat().st_mode & 0o777, EXECUTABLE)

    def test_modified_extra_missing_or_unsafe_archives_are_rejected(self) -> None:
        def tampered(members: list[Member]) -> list[Member]:
            info, _ = members[0]
            return [(info, b"changed after testing"), *members[1:]]

        def with_extra(members: list[Member]) -> list[Member]:
            extra = tarfile.TarInfo("unexpected.txt")
            extra.size = 1
            return [*members, (extra, b"x")]

        def with_link(members: list[Member]) -> list[Member]:
            link = tarfile.TarInfo(members[0][0].name)
            link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
            return [(link, b""), *members[1:]]

        def traversal(members: list[Member]) -> list[Member]:
            info = tarfile.TarInfo("../outside")
            info.size = 1
            return [(info, b"x"), *members[1:]]

        def dropped(members: list[Member]) -> list[Member]:
            return members[1:]

        with prepared() as fx:
            original = fx.archive.read_bytes()
            for change in (tampered, with_extra, with_link, traversal, dropped):
                with self.subTest(change=change.__name__):
                    rewrite_archive(fx.archive, change)
                    with self.assertRaises(ValueError):
                        evidence.verify(fx.policy, fx.env, fx.head)
                    _ = fx.archive.write_bytes(original)
            fx.archive.unlink()
            with self.assertRaises(ValueError):
                evidence.verify(fx.policy, fx.env, fx.head)
            _ = fx.archive.write_bytes(original)
            evidence.verify(fx.policy, fx.env, fx.head)


if __name__ == "__main__":
    _ = unittest.main()
