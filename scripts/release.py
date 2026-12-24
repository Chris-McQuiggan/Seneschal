"""Release helpers (ADR-020 point 6), run by the release workflow and by hand:

  uv run python scripts/release.py version <tag>     the tag must be v<version> of every package
                                                     released together; prints version= and
                                                     prerelease= lines for $GITHUB_OUTPUT
  uv run python scripts/release.py bump <version>     set that version in every package released
                                                     together
  uv run python scripts/release.py keygen [--replace]
                                                     a new Ed25519 key pair: the public key goes
                                                     to packaging/release-key.pub, the private key
                                                     is printed once and saved nowhere
  RELEASE_SIGNING_KEY=<PEM> uv run python scripts/release.py sign <dir>
                                                     SHA256SUMS of every file in <dir>, signed as
                                                     SHA256SUMS.sig, checked against the public key
  uv run python scripts/release.py verify <dir>      the signature and every listed checksum
  uv run python scripts/release.py compose <dir> <core image> <speaker ID image>
                                                     compose.yaml and env.example for the release,
                                                     with the released images as their defaults

The signature is a raw 64-byte Ed25519 signature of SHA256SUMS, as Skyhold signs its releases,
so that `openssl pkeyutl -verify -rawin` checks it without Seneschal installed.
"""

import argparse
import hashlib
import os
import re
import sys
import tomllib
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_KEY = ROOT / "packaging" / "release-key.pub"
SUMS = "SHA256SUMS"
SIGNATURE = "SHA256SUMS.sig"

# Released together, with one version (ADR-020 point 1): the core, the speaker ID service and
# the wire format between them. The Surface SDK and the telemetry schema carry their API's version.
PYPROJECTS = ("server/pyproject.toml", "speaker-id/pyproject.toml", "wire/pyproject.toml")
VERSION_MODULES = ("server/seneschal/__init__.py", "speaker-id/seneschal_speaker_id/__init__.py")

# MAJOR.MINOR.PATCH, optionally a PEP 440 pre-release such as 1.0.0rc1, tagged v1.0.0rc1.
_VERSION = re.compile(r"^\d+\.\d+\.\d+(?:(?:a|b|rc)\d+)?$")
_MODULE_VERSION = re.compile(r'^__version__ = "([^"]*)"$', re.MULTILINE)

_COMPOSE_IMAGES = {
    "core": "${SENESCHAL_IMAGE:-seneschal:dev}",
    "speaker_id": "${SENESCHAL_SPEAKER_ID_IMAGE:-seneschal-speaker-id:dev}",
}
# A released compose file runs the published images; building needs the repository.
_COMPOSE_BUILDS = re.compile(
    r"^    build:\n      context: \.\.\n      dockerfile: packaging/[\w.-]+\n", re.MULTILINE
)


class ReleaseError(Exception):
    """A release step that cannot go on, with what to do about it."""


def versions(root: Path = ROOT) -> dict[str, str]:
    """Each released package's version, by the file it is read from."""
    found: dict[str, str] = {}
    for name in PYPROJECTS:
        with (root / name).open("rb") as f:
            found[name] = str(tomllib.load(f)["project"]["version"])
    for name in VERSION_MODULES:
        m = _MODULE_VERSION.search((root / name).read_text(encoding="utf-8"))
        found[name] = m.group(1) if m else ""
    return found


def check_tag(tag: str, root: Path = ROOT) -> tuple[str, bool]:
    """The version a tag releases, and whether it is a pre-release."""
    found = versions(root)
    distinct = set(found.values())
    if len(distinct) != 1:
        listed = ", ".join(f"{k} {v or '(none)'}" for k, v in found.items())
        raise ReleaseError(f"the released packages disagree on their version: {listed}")
    version = distinct.pop()
    if not _VERSION.match(version):
        raise ReleaseError(f"{version} is not MAJOR.MINOR.PATCH, with an optional a, b or rc")
    if tag != f"v{version}":
        raise ReleaseError(f"tag {tag} does not match version {version}: tag it v{version}")
    return version, not version.replace(".", "").isdigit()


def bump(version: str, root: Path = ROOT) -> list[str]:
    """Set the version of every package released together; the files changed."""
    if not _VERSION.match(version):
        raise ReleaseError(f"{version} is not MAJOR.MINOR.PATCH, with an optional a, b or rc")
    changed: list[str] = []
    for name in (*PYPROJECTS, *VERSION_MODULES):
        path = root / name
        text = path.read_text(encoding="utf-8")
        pattern = (
            re.compile(r'^(version = ")[^"]*(")$', re.MULTILINE)
            if name.endswith(".toml")
            else re.compile(r'^(__version__ = ")[^"]*(")$', re.MULTILINE)
        )
        new, count = pattern.subn(rf"\g<1>{version}\g<2>", text, count=1)
        if count != 1:
            raise ReleaseError(f"{name} has no version line")
        if new != text:
            path.write_text(new, encoding="utf-8")
            changed.append(name)
    return changed


def keygen(public_key: Path = PUBLIC_KEY, replace: bool = False) -> str:
    """Write a new public key and return its private key as PEM."""
    if public_key.exists() and not replace:
        raise ReleaseError(f"{public_key} exists: pass --replace to make a new key pair")
    key = Ed25519PrivateKey.generate()
    public_key.write_bytes(
        key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


def _public_key(path: Path) -> Ed25519PublicKey:
    if not path.exists():
        raise ReleaseError(f"no {path.name}: create the key pair first (release.py keygen)")
    key = serialization.load_pem_public_key(path.read_bytes())
    if not isinstance(key, Ed25519PublicKey):
        raise ReleaseError(f"{path.name} is not an Ed25519 public key")
    return key


def checksums(directory: Path) -> str:
    """SHA256SUMS of every file in a directory but the checksums and signature themselves."""
    files = sorted(
        p for p in directory.iterdir() if p.is_file() and p.name not in {SUMS, SIGNATURE}
    )
    if not files:
        raise ReleaseError(f"nothing to sign in {directory}")
    return "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in files)


def sign(directory: Path, private_pem: str, public_key: Path = PUBLIC_KEY) -> str:
    """Write SHA256SUMS and SHA256SUMS.sig, refusing a key that is not the published one."""
    key = serialization.load_pem_private_key(private_pem.encode(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ReleaseError("RELEASE_SIGNING_KEY is not an Ed25519 private key")
    sums = checksums(directory)
    signature = key.sign(sums.encode())
    try:
        _public_key(public_key).verify(signature, sums.encode())
    except InvalidSignature:
        raise ReleaseError(
            f"RELEASE_SIGNING_KEY does not match {public_key.name}: a release would be refused"
        ) from None
    (directory / SUMS).write_text(sums, encoding="utf-8")
    (directory / SIGNATURE).write_bytes(signature)
    return sums


def verify(directory: Path, public_key: Path = PUBLIC_KEY) -> list[str]:
    """Problems with a release's signature or files; empty when it is intact."""
    sums_path, sig_path = directory / SUMS, directory / SIGNATURE
    if not sums_path.exists() or not sig_path.exists():
        return [f"no {SUMS} or {SIGNATURE}"]
    sums = sums_path.read_bytes()
    try:
        _public_key(public_key).verify(sig_path.read_bytes(), sums)
    except InvalidSignature:
        return [f"the signature does not match {SUMS}"]
    problems: list[str] = []
    for line in sums.decode().splitlines():
        digest, _, name = line.partition("  ")
        path = directory / name
        if "/" in name or not path.is_file():
            problems.append(f"{name}: missing")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            problems.append(f"{name}: checksum differs")
    return problems


def compose(directory: Path, core_image: str, speaker_id_image: str, root: Path = ROOT) -> None:
    """The release's compose file and environment example."""
    text = (root / "packaging" / "compose.yaml").read_text(encoding="utf-8")
    for key, image in (("core", core_image), ("speaker_id", speaker_id_image)):
        placeholder = _COMPOSE_IMAGES[key]
        if text.count(placeholder) != 1:
            raise ReleaseError(f"packaging/compose.yaml no longer has {placeholder}")
        variable = placeholder.removeprefix("${").split(":-", 1)[0]
        text = text.replace(placeholder, f"${{{variable}:-{image}}}")
    text, builds = _COMPOSE_BUILDS.subn("", text)
    if builds != len(_COMPOSE_IMAGES):
        raise ReleaseError(f"packaging/compose.yaml has {builds} build sections, not 2")
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "compose.yaml").write_text(text, encoding="utf-8")
    env = (root / "packaging" / "env.example").read_text(encoding="utf-8")
    (directory / "env.example").write_text(env, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seneschal release helpers")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("version").add_argument("tag")
    commands.add_parser("bump").add_argument("version")
    commands.add_parser("keygen").add_argument("--replace", action="store_true")
    commands.add_parser("sign").add_argument("dir", type=Path)
    commands.add_parser("verify").add_argument("dir", type=Path)
    c = commands.add_parser("compose")
    c.add_argument("dir", type=Path)
    c.add_argument("core_image")
    c.add_argument("speaker_id_image")
    args = parser.parse_args(argv)
    try:
        match args.command:
            case "version":
                version, prerelease = check_tag(args.tag)
                print(f"version={version}\nprerelease={str(prerelease).lower()}")
            case "bump":
                for name in bump(args.version):
                    print(f"{name}: {args.version}")
                print("Run `uv lock` to record it in uv.lock.", file=sys.stderr)
            case "keygen":
                private = keygen(replace=args.replace)
                print(f"Wrote {PUBLIC_KEY.relative_to(ROOT)}; commit it.", file=sys.stderr)
                print(
                    "The private key follows. Store it as RELEASE_SIGNING_KEY in the release "
                    "environment; it is not saved anywhere else.",
                    file=sys.stderr,
                )
                print(private, end="")
            case "sign":
                pem = os.environ.get("RELEASE_SIGNING_KEY", "")
                if not pem:
                    raise ReleaseError("RELEASE_SIGNING_KEY is not set")
                print(sign(args.dir, pem), end="")
            case "verify":
                problems = verify(args.dir)
                for problem in problems:
                    print(problem, file=sys.stderr)
                if problems:
                    return 1
                print("The signature and every checksum match.")
            case _:
                compose(args.dir, args.core_image, args.speaker_id_image)
    except ReleaseError as e:
        print(f"release: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
