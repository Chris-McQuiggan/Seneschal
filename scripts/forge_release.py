"""Draft releases on GitHub or Forgejo, so the release workflow needs no forge-specific action:

  python scripts/forge_release.py draft    <tag> [--prerelease]  create the draft, or reuse it
  python scripts/forge_release.py upload   <tag> <file>...       add assets, replacing same names
  python scripts/forge_release.py download <tag> <dir>           fetch the draft's assets
  python scripts/forge_release.py publish  <tag>                 make it a normal release

Environment: FORGE_TOKEN (a token that may write releases), and GITHUB_API_URL and
GITHUB_REPOSITORY as both GitHub Actions and Forgejo Actions set them. The API is Forgejo's
unless GITHUB_API_URL is GitHub's own. The release check reads only the latest published
release, so a draft is never offered as an update. Standard library only.
"""

import argparse
import http.client
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, cast, override

type Json = Any
type Opener = Callable[[urllib.request.Request], Any]


class ForgeError(Exception):
    """A request the forge refused, or a release in the wrong state."""


class _DropAuthorisationOnRedirect(urllib.request.HTTPRedirectHandler):
    """GitHub answers an asset download with a redirect to storage that refuses our token."""

    @override
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: http.client.HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and (
            urllib.parse.urlsplit(newurl).netloc != urllib.parse.urlsplit(req.full_url).netloc
        ):
            new.remove_header("Authorization")
        return new


_OPENER = urllib.request.build_opener(_DropAuthorisationOnRedirect())


def is_github(api: str) -> bool:
    return re.fullmatch(r"https://api\.github\.com/?", api) is not None


@dataclass
class Forge:
    api: str
    repository: str
    token: str
    open: Opener = field(default=_OPENER.open)

    @property
    def github(self) -> bool:
        return is_github(self.api)

    @property
    def repo(self) -> str:
        return f"{self.api.rstrip('/')}/repos/{self.repository}"

    def call(
        self,
        method: str,
        url: str,
        body: Json = None,
        *,
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> bytes:
        sent = {
            "Authorization": f"Bearer {self.token}" if self.github else f"token {self.token}",
            "Accept": "application/vnd.github+json" if self.github else "application/json",
            **(headers or {}),
        }
        if body is not None:
            data = json.dumps(body).encode()
            sent["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, method=method, headers=sent)
        try:
            with self.open(request) as response:
                return cast(bytes, response.read())
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")
            raise ForgeError(f"{method} {url}: HTTP {e.code} {detail}") from None

    def json(self, method: str, url: str, body: Json = None) -> Json:
        return json.loads(self.call(method, url, body) or b"null")


def find_release(forge: Forge, tag: str) -> dict[str, Json] | None:
    """The release for a tag, drafts included (the by-tag endpoint skips drafts)."""
    for page in range(1, 11):
        found = forge.json("GET", f"{forge.repo}/releases?per_page=50&limit=50&page={page}")
        for release in found:
            if release["tag_name"] == tag:
                return release
        if len(found) < 50:
            break
    return None


def _assets(release: dict[str, Json]) -> list[dict[str, Json]]:
    return cast(list[dict[str, Json]], release.get("assets") or [])


def _require_draft(forge: Forge, tag: str) -> dict[str, Json]:
    release = find_release(forge, tag)
    if release is None:
        raise ForgeError(f"no draft release for {tag}")
    if not release["draft"]:
        raise ForgeError(f"{tag} is already published")
    return release


def draft(forge: Forge, tag: str, prerelease: bool) -> dict[str, Json]:
    existing = find_release(forge, tag)
    if existing is not None:
        if not existing["draft"]:
            raise ForgeError(f"{tag} is already published")
        return existing
    body: dict[str, Json] = {
        "tag_name": tag,
        "name": f"Seneschal {tag.removeprefix('v')}",
        "draft": True,
        "prerelease": prerelease,
    }
    if forge.github:
        body["generate_release_notes"] = True
    return forge.json("POST", f"{forge.repo}/releases", body)


def _multipart(name: str, content: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    head = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="attachment"; '
        f'filename="{name}"\r\nContent-Type: application/octet-stream\r\n\r\n'
    ).encode()
    return head + content + f"\r\n--{boundary}--\r\n".encode(), boundary


def upload(forge: Forge, tag: str, files: list[Path]) -> None:
    release = _require_draft(forge, tag)
    for path in files:
        name = path.name
        quoted = urllib.parse.quote(name)
        for old in _assets(release):
            if old["name"] == name:
                forge.call(
                    "DELETE",
                    f"{forge.repo}/releases/assets/{old['id']}"
                    if forge.github
                    else f"{forge.repo}/releases/{release['id']}/assets/{old['id']}",
                )
        content = path.read_bytes()
        if forge.github:
            url = re.sub(r"\{.*\}$", "", release["upload_url"])
            forge.call(
                "POST",
                f"{url}?name={quoted}",
                data=content,
                headers={"Content-Type": "application/octet-stream"},
            )
        else:
            data, boundary = _multipart(name, content)
            forge.call(
                "POST",
                f"{forge.repo}/releases/{release['id']}/assets?name={quoted}",
                data=data,
                headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            )
        print(f"Uploaded {name} to {tag}")


def download(forge: Forge, tag: str, directory: Path) -> list[str]:
    release = _require_draft(forge, tag)
    assets = _assets(release)
    if not assets:
        raise ForgeError(f"no assets on the draft {tag}")
    directory.mkdir(parents=True, exist_ok=True)
    names: list[str] = []
    for asset in assets:
        name = str(asset["name"])
        if "/" in name or name.startswith("."):
            raise ForgeError(f"unexpected asset name {name!r}")
        url = str(asset["url"] if forge.github else asset["browser_download_url"])
        content = forge.call("GET", url, headers={"Accept": "application/octet-stream"})
        (directory / name).write_bytes(content)
        names.append(name)
        print(f"Downloaded {name}")
    return names


def publish(forge: Forge, tag: str) -> None:
    release = _require_draft(forge, tag)
    forge.call("PATCH", f"{forge.repo}/releases/{release['id']}", {"draft": False})
    print(f"Published {tag}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Draft releases on GitHub or Forgejo")
    parser.add_argument("command", choices=["draft", "upload", "download", "publish"])
    parser.add_argument("tag")
    parser.add_argument("paths", nargs="*", type=Path)
    parser.add_argument("--prerelease", action="store_true")
    args = parser.parse_args(argv)
    forge = Forge(
        os.environ.get("GITHUB_API_URL", ""),
        os.environ.get("GITHUB_REPOSITORY", ""),
        os.environ.get("FORGE_TOKEN", ""),
    )
    if not (forge.api and forge.repository and forge.token):
        parser.error("set FORGE_TOKEN, GITHUB_API_URL and GITHUB_REPOSITORY")
    tag: str = args.tag
    paths: list[Path] = args.paths
    try:
        match args.command:
            case "draft":
                draft(forge, tag, args.prerelease)
            case "upload":
                upload(forge, tag, paths)
            case "download":
                if len(paths) != 1:
                    parser.error("download takes one directory")
                download(forge, tag, paths[0])
            case _:
                publish(forge, tag)
    except ForgeError as e:
        print(f"forge: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
