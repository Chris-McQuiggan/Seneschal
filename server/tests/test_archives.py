"""Character archives: export, inspect and import (design 5.1, ADR-019 9)."""

from __future__ import annotations

import io
import json
import zipfile
from typing import Any

import pytest

from seneschal.core.characters import (
    ARCHIVE_MAX_FILE,
    Character,
    CharacterError,
    Permissions,
    copy_name,
    read_archive,
    write_archive,
)
from tests.conftest import VOICE
from tests.test_admin_api import Api

HEADER = json.dumps({"format": "seneschal.character", "version": 1})
PACK = json.dumps({"_default": [{"say": "Imported."}]}, indent="\t") + "\n"


def make_zip(files: dict[str, str | bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return out.getvalue()


def character_json(**fields: Any) -> str:
    return json.dumps({"id": "gardener", "name": "Gardener", **fields})


def test_round_trip_keeps_everything_but_the_port() -> None:
    character = Character(
        id="gardener",
        name="Gardener",
        port=10705,
        lore="Tends the roses.",
        permissions=Permissions(denied_skills=("skill.maths",)),
    )
    data = write_archive(character, {"en": PACK})
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert sorted(z.namelist()) == ["archive.json", "character.json", "packs/en.json"]
        assert "port" not in json.loads(z.read("character.json"))
        assert json.loads(z.read("archive.json")) == {
            "format": "seneschal.character",
            "version": 1,
        }
    archive = read_archive(data)
    assert archive.character.id == "gardener"
    assert archive.character.lore == "Tends the roses."
    assert archive.character.permissions.denied_skills == ("skill.maths",)
    assert archive.packs == {"en": PACK}


@pytest.mark.parametrize(
    ("data", "says"),
    [
        (b"not a zip", "not a character archive"),
        (make_zip({"character.json": character_json()}), "no archive.json"),
        (make_zip({"archive.json": HEADER}), "no character.json"),
        (
            make_zip({"archive.json": '{"format": "other", "version": 1}'}),
            "not a character archive",
        ),
        (
            make_zip(
                {
                    "archive.json": '{"format": "seneschal.character", "version": 2}',
                    "character.json": character_json(),
                }
            ),
            "newer Seneschal",
        ),
        (
            make_zip({"archive.json": HEADER, "character.json": character_json(port=1)}),
            "character.json is not valid: port",
        ),
        (
            make_zip({"archive.json": HEADER, "character.json": character_json(id="../x")}),
            "character.json is not valid: id",
        ),
        (
            make_zip(
                {
                    "archive.json": HEADER,
                    "character.json": character_json(),
                    "../../etc/passwd": "x",
                    "packs/EN.json": "{}",
                }
            ),
            "files a character does not have: ../../etc/passwd, packs/EN.json",
        ),
        (
            make_zip(
                {"archive.json": HEADER, "character.json": b"\xff\xfe", "packs/en.json": "{}"}
            ),
            "not UTF-8",
        ),
        (
            make_zip(
                {
                    "archive.json": HEADER,
                    "character.json": character_json(),
                    "packs/en.json": "x" * (ARCHIVE_MAX_FILE + 1),
                }
            ),
            "too large",
        ),
        (
            make_zip({f"packs/l{i:02d}.json"[:10] + "x": "" for i in range(101)}),
            "more than 100 files",
        ),
    ],
)
def test_bad_archives_are_refused(data: bytes, says: str) -> None:
    with pytest.raises(CharacterError) as caught:
        read_archive(data)
    assert caught.value.code == "invalid_archive"
    assert says in str(caught.value)


def test_too_large_in_all() -> None:
    files: dict[str, str | bytes] = {"archive.json": HEADER, "character.json": character_json()}
    for i in range(6):
        files[f"packs/a{chr(97 + i)}.json"] = "x" * ARCHIVE_MAX_FILE
    with pytest.raises(CharacterError, match="too large"):
        read_archive(make_zip(files))


def test_copy_name() -> None:
    assert copy_name("Cook", ["Gardener"]) == "Cook"
    assert copy_name("Cook", ["Cook", "Cook 2"]) == "Cook 3"
    assert len(copy_name("x" * 64, ["x" * 64])) == 64


async def upload(api: Api, path: str, data: bytes, kind: str = "application/zip") -> Any:
    async with api.http.post(
        api.base + path,
        data=data,
        headers={"Content-Type": kind, "X-CSRF-Token": api.csrf},
        ssl=False,
    ) as r:
        return r.status, await r.json()


async def test_export_inspect_and_import(api: Api) -> None:
    async with api.http.get(api.base + "/api/admin/characters/seneschal/export", ssl=False) as r:
        assert r.status == 200
        assert r.content_type == "application/zip"
        assert 'filename="seneschal.seneschal.zip"' in r.headers["Content-Disposition"]
        exported = await r.read()

    status, summary = await upload(api, "/api/admin/character-imports/inspect", exported)
    assert status == 200, summary
    assert summary["character"]["id"] == "seneschal"
    assert summary["packs"] == ["en"]
    assert summary["problems"] == []
    assert summary["clash"] == "Seneschal"
    assert summary["copy_name"] == "Seneschal 2"
    assert summary["voice_offered"] is False  # the fake speech server offers another voice

    status, made = await upload(api, "/api/admin/character-imports?mode=new", exported)
    assert status == 201, made
    copy = made["character"]
    assert (copy["id"], copy["name"]) == ("seneschal-2", "Seneschal 2")
    assert copy["port"] != api.core.known["seneschal"].port
    assert set(api.core.characters.packs("seneschal-2")) == {"en"}

    # Replace: the archive's character, its own port kept, its packs exactly the archive's.
    archive = read_archive(exported)
    changed = archive.character.model_copy(
        update={
            "name": "Steward",
            "voice": archive.character.voice.model_copy(update={"name": VOICE}),
        }
    )
    data = write_archive(Character(**changed.model_dump(), port=1024), {"de": PACK})
    port = api.core.known["seneschal"].port
    status, replaced = await upload(api, "/api/admin/character-imports?mode=replace", data)
    assert status == 200, replaced
    assert (replaced["character"]["name"], replaced["character"]["port"]) == ("Steward", port)
    assert set(api.core.characters.packs("seneschal")) == {"de"}
    assert replaced["renamed"]

    status, audit = await api.call("GET", "/api/admin/audit")
    imports = [e for e in audit if e["action"] == "character.import"]
    assert [e["detail"]["mode"] for e in imports] == ["replace", "new"]
    assert any(e["action"] == "character.export" for e in audit)


async def test_imports_that_are_refused(api: Api) -> None:
    bad_pack = make_zip(
        {
            "archive.json": HEADER,
            "character.json": character_json(),
            "packs/en.json": '{"a.b": [{"say": "{x"}]}',
        }
    )
    status, summary = await upload(api, "/api/admin/character-imports/inspect", bad_pack)
    assert status == 200
    assert summary["problems"][0].startswith("packs/en.json: ")
    assert summary["clash"] is None
    status, err = await upload(api, "/api/admin/character-imports?mode=new", bad_pack)
    assert (status, err["error"]["code"]) == (422, "invalid_archive")
    assert "gardener" not in api.core.known

    good = make_zip({"archive.json": HEADER, "character.json": character_json()})
    status, err = await upload(api, "/api/admin/character-imports?mode=replace", good)
    assert (status, err["error"]["code"]) == (404, "not_found")
    status, err = await upload(api, "/api/admin/character-imports?mode=merge", good)
    assert (status, err["error"]["code"]) == (422, "invalid")
    status, err = await upload(api, "/api/admin/character-imports/inspect", good, "text/plain")
    assert (status, err["error"]["code"]) == (415, "zip_required")
    status, err = await upload(api, "/api/admin/character-imports/inspect", b"junk")
    assert (status, err["error"]["code"]) == (422, "invalid_archive")

    status, made = await upload(api, "/api/admin/character-imports?mode=new", good)
    assert (status, made["character"]["id"], made["character"]["name"]) == (
        201,
        "gardener",
        "Gardener",
    )
    assert api.core.characters.packs("gardener") == {}
