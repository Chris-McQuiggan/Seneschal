"""The shipped cast (design 5.1): the default character, the others offered in the panel, and
portraits in folders and archives."""

from __future__ import annotations

import io
import zipfile

import pytest

from seneschal.core.characters import (
    PORTRAIT_FILE,
    PORTRAIT_MAX,
    CharacterError,
    portrait_problem,
    read_archive,
    shipped_cast,
)
from tests.test_admin_api import Api

WEBP = b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"\x00" * 8


def test_the_cast() -> None:
    cast = shipped_cast()
    assert sorted(cast) == ["bramblewick", "isabeau", "peregrine", "tumbletoe", "verity"]
    for shipped in cast.values():
        character = shipped.character
        assert character.lore.startswith(f"# {character.name}")
        assert "CC BY 4.0" in character.licence
        assert character.meta.author == "The Seneschal project"
        assert character.description
        assert character.accent
    assert cast["isabeau"].character.voice.name == "en_GB-cori-medium"
    # Each has a voice of its own.
    voices = {(s.character.voice.name, s.character.voice.speaker) for s in cast.values()}
    assert len(voices) == len(cast)


def test_portraits_are_checked() -> None:
    assert portrait_problem(WEBP) is None
    assert (
        portrait_problem(b"\x89PNG\r\n\x1a\n" + b"\x00" * 8)
        == f"{PORTRAIT_FILE} is not a WebP image."
    )
    assert portrait_problem(b"RIFF") == f"{PORTRAIT_FILE} is not a WebP image."
    assert "larger" in (portrait_problem(WEBP + b"\x00" * PORTRAIT_MAX) or "")


async def test_the_default_character_has_its_portrait(api: Api) -> None:
    status, listed = await api.call("GET", "/api/admin/characters")
    assert status == 200
    [isabeau] = listed
    assert (isabeau["character"]["id"], isabeau["portrait"]) == ("isabeau", True)
    async with api.http.get(f"{api.base}/api/admin/characters/isabeau/portrait", ssl=False) as r:
        assert r.status == 200
        assert r.content_type == "image/webp"
        assert await r.read() == shipped_cast()["isabeau"].portrait
    status, err = await api.call("GET", "/api/admin/characters/nobody/portrait")
    assert (status, err["error"]["code"]) == (404, "not_found")


async def test_adding_the_rest_of_the_cast(api: Api) -> None:
    status, offered = await api.call("GET", "/api/admin/shipped-characters")
    assert status == 200
    assert [o["character"]["id"] for o in offered] == [
        "bramblewick",
        "peregrine",
        "tumbletoe",
        "verity",
    ]
    assert all(o["portrait"] and o["packs"] == ["en"] for o in offered)
    async with api.http.get(
        f"{api.base}/api/admin/shipped-characters/bramblewick/portrait", ssl=False
    ) as r:
        assert r.status == 200
        assert await r.read() == shipped_cast()["bramblewick"].portrait

    status, out = await api.call("POST", "/api/admin/shipped-characters/bramblewick")
    assert status == 201, out
    assert out["character"]["id"] == "bramblewick"
    assert out["character"]["name"] == "Bramblewick"
    assert out["portrait"]
    assert out["character"]["port"] != api.core.known["isabeau"].port
    assert set(api.core.characters.packs("bramblewick")) == {"en"}
    assert api.core.characters.portrait("bramblewick") == shipped_cast()["bramblewick"].portrait
    assert api.core.endpoint("bramblewick") is not None

    status, err = await api.call("POST", "/api/admin/shipped-characters/bramblewick")
    assert (status, err["error"]["code"]) == (409, "exists")
    status, err = await api.call("POST", "/api/admin/shipped-characters/nobody")
    assert (status, err["error"]["code"]) == (404, "not_found")
    status, offered = await api.call("GET", "/api/admin/shipped-characters")
    assert [o["character"]["id"] for o in offered] == ["peregrine", "tumbletoe", "verity"]
    status, err = await api.call("GET", "/api/admin/shipped-characters/nobody/portrait")
    assert status == 404

    # Bramblewick answers in his own words.
    reply = await api.core.conversation.handle(
        api.core.known["bramblewick"],
        "what is two plus two",
        language="en",
        conversation_id=None,
        device_id=None,
        satellite_id=None,
    )
    assert "4" in reply.text or "four" in reply.text


async def test_setting_and_removing_a_portrait(api: Api) -> None:
    url = f"{api.base}/api/admin/characters/isabeau/portrait"
    headers = {"Content-Type": "image/webp", "X-CSRF-Token": api.csrf}
    async with api.http.put(url, data=WEBP, headers=headers, ssl=False) as r:
        assert r.status == 204
    assert api.core.characters.portrait("isabeau") == WEBP
    async with api.http.put(url, data=b"GIF89a", headers=headers, ssl=False) as r:
        assert r.status == 422
    async with api.http.put(
        url, data=WEBP, headers={"Content-Type": "image/png", "X-CSRF-Token": api.csrf}, ssl=False
    ) as r:
        assert r.status == 415
    async with api.http.delete(url, headers={"X-CSRF-Token": api.csrf}, ssl=False) as r:
        assert r.status == 204
    assert api.core.characters.portrait("isabeau") is None
    _status, out = await api.call("GET", "/api/admin/characters")
    assert out[0]["portrait"] is False
    audit = [e["action"] for e in (await api.call("GET", "/api/admin/audit"))[1]]
    assert {"character.portrait", "character.portrait_remove"} <= set(audit)


async def test_archives_carry_the_portrait(api: Api) -> None:
    async with api.http.get(f"{api.base}/api/admin/characters/isabeau/export", ssl=False) as r:
        data = await r.read()
    archive = read_archive(data)
    assert archive.portrait == shipped_cast()["isabeau"].portrait

    # Imported as a new character, the portrait comes too.
    async with api.http.post(
        f"{api.base}/api/admin/character-imports?mode=new",
        data=data,
        headers={"Content-Type": "application/zip", "X-CSRF-Token": api.csrf},
        ssl=False,
    ) as r:
        assert r.status == 201
        copy = (await r.json())["character"]
    assert api.core.characters.portrait(copy["id"]) == archive.portrait

    # A portrait that is not WebP stops the import.
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w") as dst:
        for name in src.namelist():
            body = b"not an image" if name == PORTRAIT_FILE else src.read(name)
            dst.writestr(name, body)
    with pytest.raises(CharacterError, match="not a WebP image"):
        read_archive(out.getvalue())
