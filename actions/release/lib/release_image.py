"""Check, assemble and publish the exact multi-architecture image candidates; publication never builds images.

The images are listed in RELEASE_IMAGES, one name per line. Each name is the repository name below ghcr.io/<owner>. Every platform
builds its own candidate on a native runner: an OCI archive `dist/<name>-<target>.tar` (an image index with one platform image and its
provenance and SBOM attestations, labeled with `version` (v<version>) and `revision`). Publication assembles the archives of all
platforms into one deterministic index, so the published digest is the digest of exactly the verified blobs and manifests."""

import base64
import hashlib
import json
import os
import re
import sys
import tarfile
import urllib.error
import urllib.parse
import urllib.request
from contextlib import ExitStack
from http.client import HTTPResponse
from io import BufferedReader
from pathlib import Path, PurePosixPath
from typing import IO, TYPE_CHECKING, Protocol, TypedDict, cast, final

if TYPE_CHECKING:
    from collections.abc import Callable

type Json = dict[str, object]
type Entry = tuple[tarfile.TarFile, tarfile.TarInfo]

DIST = Path("dist")
ASSETS = "assets"
REGISTRY = "https://ghcr.io"
TARGETS = {"linux-amd64": "linux/amd64", "linux-arm64": "linux/arm64"}
INDEX = "application/vnd.oci.image.index.v1+json"
MANIFEST = "application/vnd.oci.image.manifest.v1+json"
CONFIG = "application/vnd.oci.image.config.v1+json"
ATTESTATION_TYPES = ("https://slsa.dev/provenance/", "https://spdx.dev/Document")
BLOBS = "blobs/sha256/"
IMAGE_NAME = r"[a-z0-9][a-z0-9._-]*"
HTTP_NOT_FOUND = 404
MAX_ATTESTED_IMAGES = 4
ERROR_EXIT = 2
ARGUMENT_COUNT = 2


class Binding(TypedDict):
    version: str
    source_sha: str


class Publisher(Protocol):
    def upload_blob(self, digest_value: str, stream: IO[bytes], size: int) -> None: ...

    def put_manifest(self, reference: str, media_type: str, content: bytes) -> None: ...

    def manifest_digest(self, reference: str) -> str: ...


def parse_json(content: str | bytes) -> object:
    return cast("object", json.loads(content))


def as_object(value: object) -> Json:
    if not isinstance(value, dict):
        raise TypeError("Unexpected image metadata")
    return cast("Json", value)


def as_objects(value: object) -> list[Json]:
    if not isinstance(value, list):
        raise TypeError("Unexpected image metadata")
    return [as_object(item) for item in cast("list[object]", value)]


def text(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("Unexpected image metadata")
    return value


def open_member(archive: tarfile.TarFile, member: str | tarfile.TarInfo) -> BufferedReader:
    stream = archive.extractfile(member)
    if stream is None:
        raise ValueError("Unexpected archive entry")
    return cast("BufferedReader", stream)


def components() -> list[str]:
    names = [line.strip() for line in os.environ.get("RELEASE_IMAGES", "").splitlines() if line.strip()]
    if not names or len(set(names)) != len(names) or not all(re.fullmatch(IMAGE_NAME, name) for name in names):
        raise ValueError("RELEASE_IMAGES must list unique lowercase image names, one per line")
    return names


def owner() -> str:
    return os.environ.get("GITHUB_REPOSITORY_OWNER", os.environ.get("GITHUB_REPOSITORY", "").split("/")[0]).lower()


def binding() -> Binding:
    version = os.environ["EXPECTED_RELEASE_VERSION"]
    source = os.environ["GITHUB_SHA"]
    if not re.fullmatch(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)", version):
        raise ValueError("Expected a stable-series semantic release version")
    if not re.fullmatch(r"[0-9a-f]{40}", source):
        raise ValueError("Invalid source SHA")
    if not re.fullmatch(r"(?:please-behave|christianpflugradt|why-first)/[A-Za-z0-9_.-]+", os.environ.get("GITHUB_REPOSITORY", "")):
        raise ValueError("Unexpected release repository")
    if os.environ.get("GITHUB_REF") != "refs/heads/main":
        raise ValueError("Release requires main")
    return {"version": version, "source_sha": source}


def blob_name(digest_value: str) -> str:
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest_value):
        raise ValueError("Invalid image digest")
    return BLOBS + digest_value.removeprefix("sha256:")


@final
class Layout:
    """A verified read-only view of one or more OCI image layout archives; blobs are addressed by their digest."""

    def __init__(self, archives: list[tarfile.TarFile]) -> None:
        self.blobs: dict[str, Entry] = {}
        self.roots: list[Json] = []
        for archive in archives:
            self.add_blobs(archive)
            self.roots.append(self.root_of(archive))

    def add_blobs(self, archive: tarfile.TarFile) -> None:
        names: set[str] = set()
        for member in archive:
            name = PurePosixPath(member.name)
            if name.is_absolute() or ".." in name.parts or member.name in names or not (member.isfile() or member.isdir()):
                raise ValueError("Unexpected archive entry")
            names.add(member.name)
            if member.name.startswith(BLOBS) and member.isfile():
                with open_member(archive, member) as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() != member.name.removeprefix(BLOBS):
                        raise ValueError("Image blob digest mismatch")
                self.blobs[member.name] = (archive, member)

    @staticmethod
    def root_of(archive: tarfile.TarFile) -> Json:
        with open_member(archive, "oci-layout") as stream:
            if as_object(parse_json(stream.read())).get("imageLayoutVersion") != "1.0.0":
                raise ValueError("Unsupported OCI layout")
        with open_member(archive, "index.json") as stream:
            roots = as_objects(as_object(parse_json(stream.read()))["manifests"])
        if len(roots) != 1:
            raise ValueError("Unexpected image set")
        return roots[0]

    def member(self, descriptor: Json) -> Entry:
        entry = self.blobs.get(blob_name(text(descriptor["digest"])))
        if entry is None or entry[1].size != descriptor["size"]:
            raise ValueError("Image blob missing or of unexpected size")
        return entry

    def require_blob(self, descriptor: Json) -> None:
        _ = self.member(descriptor)

    def read(self, descriptor: Json) -> bytes:
        archive, member = self.member(descriptor)
        with open_member(archive, member) as stream:
            return stream.read()

    def json(self, descriptor: Json, media_type: str) -> Json:
        if descriptor["mediaType"] != media_type:
            raise ValueError("Unexpected image media type")
        return as_object(parse_json(self.read(descriptor)))


def annotations_of(descriptor: Json) -> Json:
    return as_object(descriptor.get("annotations", {}))


def is_attestation(descriptor: Json) -> bool:
    return annotations_of(descriptor).get("vnd.docker.reference.type") == "attestation-manifest"


def classify(index: Json) -> tuple[dict[str, Json], dict[str, Json]]:
    images: dict[str, Json] = {}
    attestations: dict[str, Json] = {}
    for descriptor in as_objects(index["manifests"]):
        if is_attestation(descriptor):
            reference = text(annotations_of(descriptor)["vnd.docker.reference.digest"])
            if reference in attestations:
                raise ValueError("Duplicate image attestation")
            attestations[reference] = descriptor
        else:
            platform = as_object(descriptor["platform"])
            key = f"{platform['os']}/{platform['architecture']}"
            if key in images:
                raise ValueError("Duplicate image platform")
            images[key] = descriptor
    return images, attestations


def check_image(layout: Layout, key: str, descriptor: Json, attestation_descriptor: Json, expected: Binding) -> None:
    manifest = layout.json(descriptor, MANIFEST)
    config = layout.json(as_object(manifest["config"]), CONFIG)
    if f"{config['os']}/{config['architecture']}" != key:
        raise ValueError("Image platform differs from its config")
    labels = as_object(as_object(config["config"])["Labels"])
    if labels["org.opencontainers.image.version"] != "v" + expected["version"]:
        raise ValueError("Image version differs from the planned release")
    if labels["org.opencontainers.image.revision"] != expected["source_sha"]:
        raise ValueError("Image source differs from the planned release")
    layers = as_objects(manifest["layers"])
    if not layers:
        raise ValueError("Image layers missing")
    for layer in layers:
        layout.require_blob(layer)
    attestation = layout.json(attestation_descriptor, MANIFEST)
    layout.require_blob(as_object(attestation["config"]))
    attestation_layers = as_objects(attestation["layers"])
    predicates = {str(annotations_of(layer).get("in-toto.io/predicate-type", "")) for layer in attestation_layers}
    for layer in attestation_layers:
        layout.require_blob(layer)
    if not all(any(found.startswith(required) for found in predicates) for required in ATTESTATION_TYPES):
        raise ValueError("Image attestation lacks provenance or SBOM")


def check_index(layout: Layout, index: Json, platforms: set[str], expected: Binding) -> None:
    """Verifies that the index holds exactly the platform images with the planned labels and their attestations."""
    images, attestations = classify(index)
    if set(images) != platforms:
        raise ValueError("Candidate platforms differ from the expected " + ", ".join(sorted(platforms)))
    if set(attestations) != {text(descriptor["digest"]) for descriptor in images.values()}:
        raise ValueError("Every platform image needs exactly one attestation manifest")
    for key, descriptor in images.items():
        check_image(layout, key, descriptor, attestations[text(descriptor["digest"])], expected)


def archive_index(path: Path, platform: str, expected: Binding) -> Json:
    """Verifies the candidate archive of one platform and returns its image index."""
    with tarfile.open(path, "r:") as archive:
        layout = Layout([archive])
        index = layout.json(layout.roots[0], INDEX)
        check_index(layout, index, {platform}, expected)
        return index


def platform_of(descriptor: Json) -> tuple[str, str]:
    platform = as_object(descriptor["platform"])
    return text(platform["os"]), text(platform["architecture"])


def merge_index(indexes: list[Json]) -> tuple[Json, bytes, str]:
    """The deterministic index of all platforms: images first, then their attestations, each in platform order."""
    manifests = [descriptor for index in indexes for descriptor in as_objects(index["manifests"])]
    platforms = {
        text(descriptor["digest"]): platform_of(descriptor)
        for descriptor in manifests
        if "platform" in descriptor and platform_of(descriptor)[0] != "unknown"
    }

    def order(descriptor: Json) -> tuple[bool, tuple[str, str]]:
        if is_attestation(descriptor):
            return (True, platforms[text(annotations_of(descriptor)["vnd.docker.reference.digest"])])
        return (False, platforms[text(descriptor["digest"])])

    document: Json = {"schemaVersion": 2, "mediaType": INDEX, "manifests": sorted(manifests, key=order)}
    content = json.dumps(document, separators=(",", ":"), sort_keys=True).encode()
    return document, content, "sha256:" + hashlib.sha256(content).hexdigest()


def enter_archive(stack: ExitStack[bool | None], path: Path) -> tarfile.TarFile:
    return stack.enter_context(tarfile.open(path, "r:"))


@final
class Assembled:
    """The platform candidates of one image, merged into the index that is published."""

    def __init__(self, directory: Path, name: str, expected: Binding, stack: ExitStack[bool | None]) -> None:
        paths = [directory / f"{name}-{target}.tar" for target in TARGETS]
        self.indexes = [archive_index(path, platform, expected) for path, platform in zip(paths, TARGETS.values(), strict=True)]
        self.layout = Layout([enter_archive(stack, path) for path in paths])
        self.document, self.content, self.digest = merge_index(self.indexes)
        check_index(self.layout, self.document, set(TARGETS.values()), expected)


def candidate_files(directory: Path) -> list[str]:
    """The entries of the candidate directory, without the directory `assets` that holds the files of the release."""
    return sorted(path.name for path in directory.iterdir() if not (path.name == ASSETS and path.is_dir() and not path.is_symlink()))


def candidate_names(directory: Path) -> list[str]:
    """The image names of the candidate: every platform archive pairs a name with each target."""
    files = candidate_files(directory)
    names = sorted({file.removesuffix(f"-{target}.tar") for file in files for target in TARGETS if file.endswith(f"-{target}.tar")})
    if not names or files != sorted(f"{name}-{target}.tar" for name in names for target in TARGETS):
        raise ValueError("The candidate must hold exactly one archive per image and platform")
    if not all(re.fullmatch(IMAGE_NAME, name) for name in names):
        raise ValueError("Invalid image name in the candidate")
    return names


def check(directory: Path = DIST) -> None:
    """Candidate job of one platform: the archives of the target hold exactly the planned single-platform images."""
    expected = binding()
    target = os.environ.get("RELEASE_TARGET", "")
    if target not in TARGETS:
        raise ValueError("RELEASE_TARGET must be one of " + ", ".join(TARGETS))
    if set(candidate_files(directory)) != {f"{name}-{target}.tar" for name in components()}:
        raise ValueError("Candidate output must hold exactly the image archives of the target")
    for name in components():
        _ = archive_index(directory / f"{name}-{target}.tar", TARGETS[target], expected)


def verify(directory: Path = DIST) -> dict[str, str]:
    """Publication: the platform archives assemble into valid indexes. Nothing is written or published."""
    expected = binding()
    with ExitStack() as stack:
        return {name: Assembled(directory, name, expected, stack).digest for name in candidate_names(directory)}


def outputs(directory: Path = DIST) -> None:
    """Names, registry subjects and index digests for the steps after publication."""
    digests = verify(directory)
    if len(digests) > MAX_ATTESTED_IMAGES:
        raise ValueError("At most four images can be attested per release")
    lines = ["names<<RELEASE_IMAGE_NAMES_END", *digests, "RELEASE_IMAGE_NAMES_END"]
    for number, (name, index_digest) in enumerate(digests.items(), 1):
        lines += [f"subject_{number}=ghcr.io/{owner()}/{name}", f"digest_{number}={index_digest}"]
    print("\n".join(lines))


@final
class RegistryError(ValueError):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


def header(response: HTTPResponse, name: str) -> str:
    value = response.headers.get(name)
    if value is None:
        raise ValueError(f"The registry did not send {name}")
    return value


@final
class Registry:
    def __init__(self, base: str, repository: str, credentials: tuple[str, str] | None) -> None:
        self.base, self.repository = base, repository
        self.token: str | None = None
        if credentials:
            basic = base64.b64encode(":".join(credentials).encode()).decode()
            scope = f"repository:{repository}:push,pull"
            with self.open("GET", f"{base}/token?service=ghcr.io&scope={scope}", {"Authorization": f"Basic {basic}"}) as response:
                self.token = text(as_object(parse_json(response.read()))["token"])

    def open(self, method: str, url: str, headers: dict[str, str] | None = None, body: bytes | IO[bytes] | None = None) -> HTTPResponse:
        headers = dict(headers or {})
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if urllib.parse.urlsplit(url).scheme != "https":
            raise ValueError("The registry accepts https URLs only")
        try:
            return cast(
                "HTTPResponse",
                urllib.request.urlopen(
                    urllib.request.Request("https://" + url.removeprefix("https://"), data=body, headers=headers, method=method)
                ),
            )
        except urllib.error.HTTPError as error:
            raise RegistryError(
                error.code, f"The registry answered HTTP {error.code} to {method} {urllib.parse.urlsplit(url).path}"
            ) from None

    def has_blob(self, digest_value: str) -> bool:
        try:
            self.open("HEAD", f"{self.base}/v2/{self.repository}/blobs/{digest_value}").close()
        except RegistryError as error:
            if error.code == HTTP_NOT_FOUND:
                return False
            raise
        return True

    def upload_blob(self, digest_value: str, stream: IO[bytes], size: int) -> None:
        if self.has_blob(digest_value):
            return
        with self.open("POST", f"{self.base}/v2/{self.repository}/blobs/uploads/", {"Content-Length": "0"}, b"") as response:
            location = header(response, "Location")
        location = urllib.parse.urljoin(self.base + "/", location)
        separator = "&" if "?" in location else "?"
        headers = {"Content-Type": "application/octet-stream", "Content-Length": str(size)}
        self.open("PUT", f"{location}{separator}digest={digest_value}", headers, stream).close()

    def put_manifest(self, reference: str, media_type: str, content: bytes) -> None:
        headers = {"Content-Type": media_type, "Content-Length": str(len(content))}
        self.open("PUT", f"{self.base}/v2/{self.repository}/manifests/{reference}", headers, content).close()

    def manifest_digest(self, reference: str) -> str:
        with self.open("HEAD", f"{self.base}/v2/{self.repository}/manifests/{reference}", {"Accept": INDEX}) as response:
            return header(response, "Docker-Content-Digest")


def credentials() -> tuple[str, str]:
    return os.environ["GITHUB_ACTOR"], os.environ["GITHUB_TOKEN"]


def push_image(assembled: Assembled, registry: Publisher, tags: list[str]) -> None:
    """Copies the blobs and manifests of the verified candidate unchanged, so the pushed index has the assembled digest."""
    manifests = {text(descriptor["digest"]): descriptor for descriptor in as_objects(assembled.document["manifests"])}
    for name, (archive, member) in assembled.layout.blobs.items():
        blob_digest = "sha256:" + name.removeprefix(BLOBS)
        if blob_digest not in manifests:
            with open_member(archive, member) as stream:
                registry.upload_blob(blob_digest, stream, member.size)
    for descriptor in manifests.values():
        registry.put_manifest(text(descriptor["digest"]), text(descriptor["mediaType"]), assembled.layout.read(descriptor))
    for tag in tags:
        registry.put_manifest(tag, INDEX, assembled.content)
    for tag in tags:
        if registry.manifest_digest(tag) != assembled.digest:
            raise ValueError("Published image differs from the verified candidate")


def push(directory: Path = DIST) -> None:
    expected = binding()
    with ExitStack() as stack:
        candidates = {name: Assembled(directory, name, expected, stack) for name in candidate_names(directory)}
        for name, assembled in candidates.items():
            registry = Registry(REGISTRY, f"{owner()}/{name}", credentials())
            push_image(assembled, registry, [f"v{expected['version']}", "latest"])


def main() -> None:
    commands: dict[str, Callable[[], object]] = {"check": check, "verify": verify, "push": push, "outputs": outputs}
    if len(sys.argv) != ARGUMENT_COUNT or sys.argv[1] not in commands:
        raise SystemExit("Usage: release_image.py check|verify|push|outputs")
    try:
        _ = commands[sys.argv[1]]()
    except (OSError, KeyError, TypeError, ValueError) as error:
        print(f"ERROR: image candidate could not be established: {error}", file=sys.stderr)
        sys.exit(ERROR_EXIT)


if __name__ == "__main__":
    main()
