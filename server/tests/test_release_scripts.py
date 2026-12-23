"""The release helpers (ADR-020 point 6): scripts/release.py and scripts/forge_release.py."""

import importlib.util
import io
import json
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
ROOT = SCRIPTS.parent


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def release() -> ModuleType:
    return load("release")


@pytest.fixture(scope="module")
def forge_release() -> ModuleType:
    return load("forge_release")


@pytest.fixture(autouse=True)
def quiet(forge_release: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    """The forge helpers print progress, which these tests do not need: printed output that a
    test leaves unread goes to pytest's file-descriptor capture, which some temporary folders
    cannot hold."""

    def say(*_args: object, **_kwargs: object) -> None:
        pass

    monkeypatch.setattr(forge_release, "print", say, raising=False)


def a_checkout(tmp_path: Path, versions: dict[str, str]) -> Path:
    for name, version in versions.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if name.endswith(".toml"):
            path.write_text(f'[project]\nname = "x"\nversion = "{version}"\n')
        else:
            path.write_text(f'"""x"""\n\n__version__ = "{version}"\n')
    return tmp_path


def all_at(release: ModuleType, version: str) -> dict[str, str]:
    return dict.fromkeys((*release.PYPROJECTS, *release.VERSION_MODULES), version)


# --- release.py -------------------------------------------------------------------------------


def test_the_repository_s_released_packages_share_one_version(release: ModuleType) -> None:
    assert len(set(release.versions().values())) == 1


def test_a_tag_must_be_v_and_every_package_s_version(release: ModuleType, tmp_path: Path) -> None:
    root = a_checkout(tmp_path, all_at(release, "1.2.0"))
    assert release.check_tag("v1.2.0", root) == ("1.2.0", False)
    with pytest.raises(release.ReleaseError, match=r"tag it v1\.2\.0"):
        release.check_tag("v1.2.1", root)
    with pytest.raises(release.ReleaseError, match=r"tag it v1\.2\.0"):
        release.check_tag("1.2.0", root)


def test_a_pre_release_is_tagged_with_its_pep_440_version(
    release: ModuleType, tmp_path: Path
) -> None:
    root = a_checkout(tmp_path, all_at(release, "1.0.0rc1"))
    assert release.check_tag("v1.0.0rc1", root) == ("1.0.0rc1", True)


def test_packages_that_disagree_or_odd_versions_stop_a_release(
    release: ModuleType, tmp_path: Path
) -> None:
    versions = all_at(release, "1.2.0")
    versions[release.VERSION_MODULES[0]] = "1.1.0"
    with pytest.raises(release.ReleaseError, match="disagree"):
        release.check_tag("v1.2.0", a_checkout(tmp_path / "a", versions))
    with pytest.raises(release.ReleaseError, match=r"not MAJOR\.MINOR\.PATCH"):
        release.check_tag("v1.2", a_checkout(tmp_path / "b", all_at(release, "1.2")))


def test_bump_sets_every_released_package_s_version(release: ModuleType, tmp_path: Path) -> None:
    root = a_checkout(tmp_path, all_at(release, "0.0.0"))
    assert sorted(release.bump("1.0.0rc1", root)) == sorted(all_at(release, "x"))
    assert release.check_tag("v1.0.0rc1", root) == ("1.0.0rc1", True)
    assert release.bump("1.0.0rc1", root) == []
    with pytest.raises(release.ReleaseError, match="not MAJOR"):
        release.bump("1.0", root)


def test_a_release_is_signed_and_verified(release: ModuleType, tmp_path: Path) -> None:
    public = tmp_path / "release-key.pub"
    private = release.keygen(public)
    assert "PRIVATE KEY" in private
    assert "PUBLIC KEY" in public.read_text()
    with pytest.raises(release.ReleaseError, match="--replace"):
        release.keygen(public)

    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "seneschal-1.0.0-py3-none-any.whl").write_bytes(b"wheel")
    (dist / "IMAGES").write_text("ghcr.io/example/seneschal:1.0.0@sha256:00\n")
    sums = release.sign(dist, private, public)
    assert sums.splitlines()[0].endswith("  IMAGES")
    assert len((dist / "SHA256SUMS.sig").read_bytes()) == 64
    assert release.verify(dist, public) == []

    (dist / "IMAGES").write_text("ghcr.io/example/seneschal:1.0.0@sha256:ff\n")
    assert release.verify(dist, public) == ["IMAGES: checksum differs"]
    (dist / "IMAGES").unlink()
    assert release.verify(dist, public) == ["IMAGES: missing"]
    (dist / "SHA256SUMS").write_text("tampered\n")
    assert release.verify(dist, public) == ["the signature does not match SHA256SUMS"]


def test_only_the_published_key_signs(release: ModuleType, tmp_path: Path) -> None:
    public = tmp_path / "release-key.pub"
    release.keygen(public)
    other = release.keygen(tmp_path / "other.pub")
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "a.whl").write_bytes(b"a")
    with pytest.raises(release.ReleaseError, match=r"does not match release-key\.pub"):
        release.sign(dist, other, public)
    assert not (dist / "SHA256SUMS").exists()
    with pytest.raises(release.ReleaseError, match="create the key pair first"):
        release.sign(dist, other, tmp_path / "missing.pub")
    with pytest.raises(release.ReleaseError, match="nothing to sign"):
        release.sign(_empty(tmp_path), other, public)


def _empty(tmp_path: Path) -> Path:
    empty = tmp_path / "empty"
    empty.mkdir()
    return empty


@pytest.mark.skipif(shutil.which("openssl") is None, reason="no openssl")
def test_openssl_checks_the_signature_without_seneschal(
    release: ModuleType, tmp_path: Path
) -> None:
    public = tmp_path / "release-key.pub"
    private = release.keygen(public)
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "a.whl").write_bytes(b"a")
    release.sign(dist, private, public)
    done = subprocess.run(
        [
            "openssl",
            "pkeyutl",
            "-verify",
            "-pubin",
            "-inkey",
            str(public),
            "-rawin",
            "-in",
            str(dist / "SHA256SUMS"),
            "-sigfile",
            str(dist / "SHA256SUMS.sig"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr


def test_the_released_compose_file_runs_the_published_images(
    release: ModuleType, tmp_path: Path
) -> None:
    core = "ghcr.io/example/seneschal:1.0.0@sha256:" + "a" * 64
    speaker = "ghcr.io/example/seneschal-speaker-id:1.0.0@sha256:" + "b" * 64
    release.compose(tmp_path, core, speaker)
    text = (tmp_path / "compose.yaml").read_text()
    assert f"${{SENESCHAL_IMAGE:-{core}}}" in text
    assert f"${{SENESCHAL_SPEAKER_ID_IMAGE:-{speaker}}}" in text
    assert "build:" not in text
    assert ":dev" not in text
    assert (tmp_path / "env.example").read_text() == (
        ROOT / "packaging" / "env.example"
    ).read_text()


def run_script(*args: str) -> subprocess.CompletedProcess[str]:
    """The script as the workflow runs it, in a process of its own."""
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "release.py"), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_command_line(release: ModuleType, tmp_path: Path) -> None:
    version = next(iter(release.versions().values()))
    done = run_script("version", f"v{version}")
    assert (done.returncode, done.stdout) == (0, f"version={version}\nprerelease=false\n")
    done = run_script("version", "v999.0.0")
    assert done.returncode == 1
    assert "does not match" in done.stderr
    assert run_script("verify", str(tmp_path)).returncode == 1


# --- forge_release.py -------------------------------------------------------------------------


class FakeForge:
    """Enough of GitHub's and Forgejo's release APIs, recording each request."""

    def __init__(self, releases: list[dict[str, Any]] | None = None) -> None:
        self.releases = releases or []
        self.requests: list[urllib.request.Request] = []

    def __call__(self, request: urllib.request.Request) -> io.BytesIO:
        self.requests.append(request)
        method, url = request.get_method(), request.full_url
        body = request.data if isinstance(request.data, bytes) else b""
        if method == "GET" and "/releases?" in url:
            return io.BytesIO(json.dumps(self.releases).encode())
        if method == "POST" and url.endswith("/releases"):
            made: dict[str, Any] = {
                **json.loads(body),
                "id": 7,
                "assets": [],
                "upload_url": "https://u/{?name}",
            }
            self.releases.append(made)
            return io.BytesIO(json.dumps(made).encode())
        if method == "PATCH":
            self.releases[0].update(json.loads(body))
            return io.BytesIO(b"{}")
        if method == "GET":
            return io.BytesIO(b"content of " + url.encode())
        return io.BytesIO(b"")


def a_forge(module: ModuleType, api: str, fake: FakeForge) -> Any:
    return module.Forge(api, "example/seneschal", "t0ken", open=fake)


def sent(request: urllib.request.Request) -> Any:
    assert isinstance(request.data, bytes)
    return json.loads(request.data)


GITHUB = "https://api.github.com"
FORGEJO = "https://forge.example/api/v1"


def test_a_draft_is_made_once_and_published(forge_release: ModuleType) -> None:
    fake = FakeForge()
    forge = a_forge(forge_release, GITHUB, fake)
    forge_release.draft(forge, "v1.0.0rc1", True)
    made = sent(fake.requests[-1])
    assert made == {
        "tag_name": "v1.0.0rc1",
        "name": "Seneschal 1.0.0rc1",
        "draft": True,
        "prerelease": True,
        "generate_release_notes": True,
    }
    assert fake.requests[-1].get_header("Authorization") == "Bearer t0ken"
    forge_release.draft(forge, "v1.0.0rc1", True)
    assert sum(r.get_method() == "POST" for r in fake.requests) == 1

    forge_release.publish(forge, "v1.0.0rc1")
    assert fake.releases[0]["draft"] is False
    with pytest.raises(forge_release.ForgeError, match="already published"):
        forge_release.draft(forge, "v1.0.0rc1", True)
    with pytest.raises(forge_release.ForgeError, match="already published"):
        forge_release.upload(forge, "v1.0.0rc1", [])
    with pytest.raises(forge_release.ForgeError, match="no draft release"):
        forge_release.publish(forge, "v2.0.0")


def test_forgejo_has_its_own_auth_and_no_generated_notes(forge_release: ModuleType) -> None:
    fake = FakeForge()
    forge_release.draft(a_forge(forge_release, FORGEJO, fake), "v1.0.0", False)
    assert fake.requests[-1].get_header("Authorization") == "token t0ken"
    assert "generate_release_notes" not in sent(fake.requests[-1])
    assert fake.requests[-1].full_url == FORGEJO + "/repos/example/seneschal/releases"


def test_assets_replace_ones_of_the_same_name(forge_release: ModuleType, tmp_path: Path) -> None:
    wheel = tmp_path / "seneschal-1.0.0-py3-none-any.whl"
    wheel.write_bytes(b"wheel")
    draft = {
        "id": 7,
        "tag_name": "v1.0.0",
        "draft": True,
        "upload_url": "https://uploads.example/assets{?name,label}",
        "assets": [{"id": 3, "name": wheel.name}],
    }

    fake = FakeForge([dict(draft)])
    forge_release.upload(a_forge(forge_release, GITHUB, fake), "v1.0.0", [wheel])
    deleted, uploaded = fake.requests[1], fake.requests[2]
    assert (deleted.get_method(), deleted.full_url) == (
        "DELETE",
        GITHUB + "/repos/example/seneschal/releases/assets/3",
    )
    assert uploaded.full_url == f"https://uploads.example/assets?name={wheel.name}"
    assert uploaded.data == b"wheel"

    fake = FakeForge([dict(draft)])
    forge_release.upload(a_forge(forge_release, FORGEJO, fake), "v1.0.0", [wheel])
    deleted, uploaded = fake.requests[1], fake.requests[2]
    assert deleted.full_url.endswith("/releases/7/assets/3")
    assert uploaded.full_url.endswith(f"/releases/7/assets?name={wheel.name}")
    assert str(uploaded.get_header("Content-type")).startswith("multipart/form-data; boundary=")
    assert isinstance(uploaded.data, bytes)
    assert b'name="attachment"; filename="seneschal-1.0.0-py3-none-any.whl"' in uploaded.data


def test_a_draft_s_assets_download(forge_release: ModuleType, tmp_path: Path) -> None:
    draft = {
        "id": 7,
        "tag_name": "v1.0.0",
        "draft": True,
        "assets": [
            {"name": "a.whl", "url": "https://api/a", "browser_download_url": "https://b/a"}
        ],
    }
    fake = FakeForge([draft])
    assert forge_release.download(a_forge(forge_release, GITHUB, fake), "v1.0.0", tmp_path) == [
        "a.whl"
    ]
    assert (tmp_path / "a.whl").read_bytes() == b"content of https://api/a"
    assert fake.requests[-1].get_header("Accept") == "application/octet-stream"

    forge_release.download(a_forge(forge_release, FORGEJO, FakeForge([draft])), "v1.0.0", tmp_path)
    assert (tmp_path / "a.whl").read_bytes() == b"content of https://b/a"

    draft["assets"] = [{"name": "../x", "url": "u", "browser_download_url": "u"}]
    with pytest.raises(forge_release.ForgeError, match="unexpected asset name"):
        forge_release.download(
            a_forge(forge_release, GITHUB, FakeForge([draft])), "v1.0.0", tmp_path
        )


def test_a_refused_request_says_why(forge_release: ModuleType) -> None:
    def refuse(request: urllib.request.Request) -> io.BytesIO:
        raise urllib.error.HTTPError(
            request.full_url, 403, "Forbidden", Message(), io.BytesIO(b"no write access")
        )

    forge = forge_release.Forge(GITHUB, "example/seneschal", "t", open=refuse)
    with pytest.raises(forge_release.ForgeError, match="HTTP 403 no write access"):
        forge_release.draft(forge, "v1.0.0", False)


def test_a_redirect_to_another_host_drops_the_token(forge_release: ModuleType) -> None:
    handler = forge_release._DropAuthorisationOnRedirect()  # pyright: ignore[reportPrivateUsage]
    request = urllib.request.Request(
        GITHUB + "/repos/example/seneschal/releases/assets/3",
        headers={"Authorization": "Bearer t"},
    )
    away = handler.redirect_request(request, None, 302, "Found", Message(), "https://s.example/x")
    assert away is not None
    assert not away.has_header("Authorization")
    same = handler.redirect_request(request, None, 302, "Found", Message(), GITHUB + "/other")
    assert same is not None
    assert same.get_header("Authorization") == "Bearer t"
