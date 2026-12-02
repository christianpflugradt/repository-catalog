from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest
import urllib.error
from http.client import HTTPMessage
from pathlib import Path
from typing import IO, TYPE_CHECKING, final, override
from unittest.mock import patch

if TYPE_CHECKING:
    from collections.abc import Generator

    from . import release_image as artifacts
    from .release_image import Json
else:
    spec = importlib.util.spec_from_file_location("artifacts", Path(__file__).with_name("release_image.py"))
    artifacts = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(artifacts)

SHA = "a" * 40
DEFAULT_PREDICATES = ("https://slsa.dev/provenance/v1", "https://spdx.dev/Document")
CONFIG_TYPE = "application/vnd.oci.image.config.v1+json"
LAYER_TYPE = "application/vnd.oci.image.layer.v1.tar+gzip"
ENVIRONMENT = {
    "EXPECTED_RELEASE_VERSION": "4.4.0",
    "GITHUB_SHA": SHA,
    "GITHUB_REPOSITORY": "christianpflugradt/HIITBuddy",
    "GITHUB_REPOSITORY_OWNER": "ChristianPflugradt",
    "RELEASE_IMAGES": "hiitbuddy",
    "GITHUB_REF": "refs/heads/main",
}
PLATFORMS = (("linux-amd64", "amd64"), ("linux-arm64", "arm64"))


def blob_of(content: bytes) -> Json:
    return {"digest": "sha256:" + hashlib.sha256(content).hexdigest(), "size": len(content)}


def read_member(archive: tarfile.TarFile, member: tarfile.TarInfo) -> bytes:
    source = archive.extractfile(member)
    return source.read() if source else b""


@final
class Builder:
    """Writes a synthetic OCI layout archive shaped like BuildKit's output of one platform with attestations."""

    def __init__(
        self,
        platforms: tuple[str, ...] = ("amd64",),
        version: str = "v4.4.0",
        sha: str = SHA,
        predicates: tuple[str, ...] = DEFAULT_PREDICATES,
    ) -> None:
        self.blobs: dict[str, bytes] = {}
        self.manifests: list[Json] = []
        for architecture in platforms:
            config = self.add(
                json.dumps(
                    {
                        "os": "linux",
                        "architecture": architecture,
                        "config": {"Labels": {"org.opencontainers.image.version": version, "org.opencontainers.image.revision": sha}},
                    }
                ).encode()
            )
            layer = self.add(f"layer-{architecture}".encode())
            manifest = self.manifest(config, [layer], CONFIG_TYPE, LAYER_TYPE)
            self.manifests.append({**manifest, "platform": {"os": "linux", "architecture": architecture}})
            predicate_layers: list[Json] = [
                {
                    **self.add(f"{predicate}-{architecture}".encode()),
                    "mediaType": "application/vnd.in-toto+json",
                    "annotations": {"in-toto.io/predicate-type": predicate},
                }
                for predicate in predicates
            ]
            attestation = self.manifest(self.add(b"{}"), predicate_layers, CONFIG_TYPE, None)
            self.manifests.append(
                {
                    **attestation,
                    "platform": {"os": "unknown", "architecture": "unknown"},
                    "annotations": {"vnd.docker.reference.type": "attestation-manifest", "vnd.docker.reference.digest": manifest["digest"]},
                }
            )

    def add(self, content: bytes) -> Json:
        descriptor = blob_of(content)
        self.blobs[str(descriptor["digest"])] = content
        return descriptor

    def manifest(self, config: Json, layers: list[Json], config_type: str, layer_type: str | None) -> Json:
        body = {
            "schemaVersion": 2,
            "mediaType": artifacts.MANIFEST,
            "config": {**config, "mediaType": config_type},
            "layers": [{**layer, "mediaType": layer.get("mediaType", layer_type)} for layer in layers],
        }
        return {**self.add(json.dumps(body).encode()), "mediaType": artifacts.MANIFEST}

    def write(self, path: Path) -> None:
        index = {"schemaVersion": 2, "mediaType": artifacts.INDEX, "manifests": self.manifests}
        root = {**self.add(json.dumps(index).encode()), "mediaType": artifacts.INDEX}
        files = {
            "oci-layout": json.dumps({"imageLayoutVersion": "1.0.0"}).encode(),
            "index.json": json.dumps({"schemaVersion": 2, "manifests": [root]}).encode(),
        }
        files |= {artifacts.blob_name(digest): content for digest, content in self.blobs.items()}
        with tarfile.open(path, "w") as archive:
            for name, content in files.items():
                member = tarfile.TarInfo(name)
                member.size = len(content)
                archive.addfile(member, io.BytesIO(content))


class FakeRegistry:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.manifests: dict[str, bytes] = {}
        self.sizes: dict[str, int] = {}
        self.media_types: dict[str, str] = {}

    def upload_blob(self, digest_value: str, stream: IO[bytes], size: int) -> None:
        self.blobs[digest_value] = stream.read()
        self.sizes[digest_value] = size

    def put_manifest(self, reference: str, media_type: str, content: bytes) -> None:
        self.manifests[reference] = content
        self.media_types[reference] = media_type

    def manifest_digest(self, reference: str) -> str:
        return "sha256:" + hashlib.sha256(self.manifests[reference]).hexdigest()


@final
class WrongDigestRegistry(FakeRegistry):
    @override
    def manifest_digest(self, reference: str) -> str:
        return "sha256:" + "c" * 64


def write_platforms(directory: Path, *, version: str = "v4.4.0", sha: str = SHA, predicates: tuple[str, ...] = DEFAULT_PREDICATES) -> None:
    for target, architecture in PLATFORMS:
        Builder(platforms=(architecture,), version=version, sha=sha, predicates=predicates).write(directory / f"hiitbuddy-{target}.tar")


@contextlib.contextmanager
def candidate() -> Generator[Path]:
    with tempfile.TemporaryDirectory() as scratch, patch.dict(os.environ, ENVIRONMENT):
        directory = Path(scratch)
        write_platforms(directory)
        yield directory


class CandidateTests(unittest.TestCase):
    def test_images_are_listed_one_per_line_and_validated(self) -> None:
        with candidate():
            with patch.dict(os.environ, {"RELEASE_IMAGES": "pumpbuddy-backend\n\n pumpbuddy-renderer \n"}):
                self.assertEqual(artifacts.components(), ["pumpbuddy-backend", "pumpbuddy-renderer"])
            for invalid in ("", "Upper", "a\na", "../x"):
                with patch.dict(os.environ, {"RELEASE_IMAGES": invalid}), self.assertRaises(ValueError):
                    _ = artifacts.components()

    def test_registry_owner_is_lowercase(self) -> None:
        with candidate():
            self.assertEqual(artifacts.owner(), "christianpflugradt")

    def test_binding_accepts_a_zero_major_version_and_rejects_malformed_ones(self) -> None:
        with candidate():
            for version, valid in (("0.1.0", True), ("1.0.0", True), ("01.0.0", False), ("1.2", False)):
                with patch.dict(os.environ, {"EXPECTED_RELEASE_VERSION": version}):
                    if valid:
                        self.assertEqual(artifacts.binding()["version"], version)
                    else:
                        with self.assertRaises(ValueError):
                            _ = artifacts.binding()

    def test_release_requires_main(self) -> None:
        with candidate(), patch.dict(os.environ, {"GITHUB_REF": "refs/heads/other"}), self.assertRaisesRegex(ValueError, "main"):
            _ = artifacts.binding()

    def test_each_platform_candidate_is_checked_for_its_own_target(self) -> None:
        with candidate() as directory:
            for target in artifacts.TARGETS:
                staging = directory / target
                staging.mkdir()
                for path in directory.glob(f"*-{target}.tar"):
                    _ = shutil.copy(path, staging)
                with patch.dict(os.environ, {"RELEASE_TARGET": target}):
                    artifacts.check(staging)

    def test_a_candidate_of_another_platform_is_rejected_for_the_target(self) -> None:
        with candidate() as directory:
            _ = shutil.copy(directory / "hiitbuddy-linux-arm64.tar", directory / "wrong-linux-amd64.tar")
            (directory / "hiitbuddy-linux-amd64.tar").unlink()
            _ = shutil.move(directory / "wrong-linux-amd64.tar", directory / "hiitbuddy-linux-amd64.tar")
            (directory / "hiitbuddy-linux-arm64.tar").unlink()
            with patch.dict(os.environ, {"RELEASE_TARGET": "linux-amd64"}), self.assertRaisesRegex(ValueError, "platforms differ"):
                artifacts.check(directory)

    def test_check_requires_exactly_the_archives_of_the_target_and_a_known_target(self) -> None:
        with candidate() as directory:
            with patch.dict(os.environ, {"RELEASE_TARGET": "linux-amd64"}), self.assertRaisesRegex(ValueError, "exactly"):
                artifacts.check(directory)
            with patch.dict(os.environ, {"RELEASE_TARGET": "windows"}), self.assertRaisesRegex(ValueError, "RELEASE_TARGET"):
                artifacts.check(directory)

    def test_the_platform_candidates_assemble_into_one_deterministic_index(self) -> None:
        with candidate() as directory:
            first = artifacts.verify(directory)
            self.assertEqual(first, artifacts.verify(directory))
            self.assertRegex(first["hiitbuddy"], r"^sha256:[0-9a-f]{64}$")
            indexes = [
                artifacts.archive_index(directory / f"hiitbuddy-{t}.tar", p, artifacts.binding()) for t, p in artifacts.TARGETS.items()
            ]
            document, _, digest = artifacts.merge_index(list(reversed(indexes)))
            self.assertEqual(digest, first["hiitbuddy"])
            architectures = [artifacts.platform_of(d)[1] for d in artifacts.as_objects(document["manifests"])]
            self.assertEqual(architectures, ["amd64", "arm64", "unknown", "unknown"])

    def test_verification_does_not_run_tools_or_write_files(self) -> None:
        with candidate() as directory:
            before = sorted(path.name for path in directory.iterdir())
            with patch("urllib.request.urlopen", side_effect=AssertionError("verification must stay offline")):
                _ = artifacts.verify(directory)
            self.assertEqual(before, sorted(path.name for path in directory.iterdir()))

    def test_the_candidate_must_hold_one_archive_per_image_and_platform(self) -> None:
        with candidate() as directory:
            (directory / "hiitbuddy-linux-arm64.tar").unlink()
            with self.assertRaisesRegex(ValueError, "one archive per image and platform"):
                _ = artifacts.verify(directory)

    def test_an_extra_file_in_the_candidate_is_rejected(self) -> None:
        with candidate() as directory:
            _ = (directory / "extra").write_text("unexpected")
            with self.assertRaisesRegex(ValueError, "one archive per image and platform"):
                _ = artifacts.verify(directory)

    def test_the_assets_directory_of_the_release_files_is_not_an_extra_file(self) -> None:
        with candidate() as directory:
            (directory / "assets").mkdir()
            _ = (directory / "assets" / "schemas.tar.gz").write_text("release file")
            self.assertEqual(list(artifacts.verify(directory)), ["hiitbuddy"])
            (directory / "other").mkdir()
            with self.assertRaisesRegex(ValueError, "one archive per image and platform"):
                _ = artifacts.verify(directory)

    def test_image_version_and_source_are_checked_independently(self) -> None:
        with candidate() as directory:
            write_platforms(directory, version="v9.9.9")
            with self.assertRaisesRegex(ValueError, "version"):
                _ = artifacts.verify(directory)
            write_platforms(directory, sha="b" * 40)
            with self.assertRaisesRegex(ValueError, "source"):
                _ = artifacts.verify(directory)

    def test_provenance_and_sbom_attestations_are_required(self) -> None:
        with candidate() as directory:
            for predicates in (("https://slsa.dev/provenance/v1",), ("https://spdx.dev/Document",)):
                write_platforms(directory, predicates=predicates)
                with self.assertRaisesRegex(ValueError, "lacks provenance or SBOM"):
                    _ = artifacts.verify(directory)

    def test_a_missing_attestation_manifest_is_rejected(self) -> None:
        with candidate() as directory:
            builder = Builder()
            builder.manifests = builder.manifests[:1]
            builder.write(directory / "hiitbuddy-linux-amd64.tar")
            with self.assertRaisesRegex(ValueError, "attestation"):
                _ = artifacts.verify(directory)

    def test_tampered_blobs_symlinks_and_traversal_are_rejected(self) -> None:
        with candidate() as directory:
            path = directory / "hiitbuddy-linux-amd64.tar"
            tampered = directory / "tampered.tar"
            with tarfile.open(path) as old, tarfile.open(tampered, "w") as new:
                for member in old:
                    content = read_member(old, member) if member.isfile() else b""
                    if member.name.endswith(hashlib.sha256(b"layer-amd64").hexdigest()):
                        content = b"forged"
                        member.size = len(content)
                    new.addfile(member, io.BytesIO(content))
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                _ = artifacts.archive_index(tampered, "linux/amd64", artifacts.binding())
            with tarfile.open(path, "a") as archive:
                archive.addfile(tarfile.TarInfo("../escape"))
            with self.assertRaisesRegex(ValueError, "archive entry"):
                _ = artifacts.archive_index(path, "linux/amd64", artifacts.binding())

    def test_push_copies_every_blob_and_manifest_and_checks_the_published_digest(self) -> None:
        with candidate() as directory:
            registry = FakeRegistry()
            with contextlib.ExitStack() as stack:
                assembled = artifacts.Assembled(directory, "hiitbuddy", artifacts.binding(), stack)
                artifacts.push_image(assembled, registry, ["v4.4.0", "latest"])
                expected_blobs = set(assembled.layout.blobs)
            self.assertEqual(registry.manifest_digest("v4.4.0"), assembled.digest)
            self.assertEqual(registry.manifest_digest("latest"), assembled.digest)
            copied = {artifacts.blob_name(d) for d in registry.blobs}
            manifests = {artifacts.blob_name(r) for r in registry.manifests if r.startswith("sha256:")}
            indexes = {
                artifacts.blob_name(artifacts.text(d["digest"]))
                for index in assembled.indexes
                for d in artifacts.as_objects(index["manifests"])
            }
            self.assertEqual(manifests, indexes)
            roots = {artifacts.blob_name(artifacts.text(root["digest"])) for root in assembled.layout.roots}
            self.assertEqual(copied | manifests | roots, expected_blobs)

    def test_push_fails_when_the_registry_returns_another_digest(self) -> None:
        with candidate() as directory, contextlib.ExitStack() as stack:
            assembled = artifacts.Assembled(directory, "hiitbuddy", artifacts.binding(), stack)
            with self.assertRaisesRegex(ValueError, "differs from the verified candidate"):
                artifacts.push_image(assembled, WrongDigestRegistry(), ["latest"])

    def test_outputs_name_the_registry_subject_and_index_digest_of_each_image(self) -> None:
        with candidate() as directory:
            printed = io.StringIO()
            with contextlib.redirect_stdout(printed):
                artifacts.outputs(directory)
            lines = printed.getvalue().split("\n")
            self.assertEqual(lines[:3], ["names<<RELEASE_IMAGE_NAMES_END", "hiitbuddy", "RELEASE_IMAGE_NAMES_END"])
            self.assertEqual(lines[3], "subject_1=ghcr.io/christianpflugradt/hiitbuddy")
            self.assertEqual(lines[4], "digest_1=" + artifacts.verify(directory)["hiitbuddy"])

    def test_a_rejected_registry_request_names_the_request_without_its_credentials(self) -> None:
        error = urllib.error.HTTPError("https://ghcr.io/v2/o/n/blobs/uploads/?secret=1", 403, "Forbidden", HTTPMessage(), None)
        with (
            patch("urllib.request.urlopen", side_effect=error),
            self.assertRaisesRegex(artifacts.RegistryError, r"HTTP 403 to POST /v2/o/n/blobs/uploads/$"),
        ):
            _ = artifacts.Registry("https://ghcr.io", "o/n", None).open("POST", "https://ghcr.io/v2/o/n/blobs/uploads/?secret=1")

    def test_a_missing_blob_is_not_an_error(self) -> None:
        error = urllib.error.HTTPError("u", 404, "Not Found", HTTPMessage(), None)
        with patch("urllib.request.urlopen", side_effect=error):
            self.assertFalse(artifacts.Registry("https://ghcr.io", "o/n", None).has_blob("sha256:" + "a" * 64))

    @unittest.skipUnless(shutil.which("docker"), "docker is not available")
    def test_real_buildkit_output_of_each_platform_assembles(self) -> None:
        with candidate() as directory:
            context = directory / "context"
            context.mkdir()
            _ = (context / "marker").write_text("offline fixture\n")
            dockerfile = [
                "FROM scratch",
                "LABEL org.opencontainers.image.version=v4.4.0",
                f"LABEL org.opencontainers.image.revision={SHA}",
                "COPY marker /offline-fixture",
            ]
            _ = (context / "Dockerfile").write_text("\n".join(dockerfile) + "\n")
            real = directory / "real"
            real.mkdir()
            for target, platform in artifacts.TARGETS.items():
                destination = real / f"hiitbuddy-{target}.tar"
                _ = subprocess.run(
                    [
                        *["docker", "buildx", "build", "--platform", platform, "--network", "none", "--pull=false"],
                        *["--provenance=mode=max", "--sbom=true", "--output", f"type=oci,dest={destination}", str(context)],
                    ],
                    capture_output=True,
                    check=True,
                )
            self.assertRegex(artifacts.verify(real)["hiitbuddy"], r"^sha256:[0-9a-f]{64}$")


if __name__ == "__main__":
    _ = unittest.main()
