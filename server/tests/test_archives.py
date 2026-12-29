"""Character folders and archives: meta.json, LICENCE, export, inspect and import (design 5.1,
ADR-024)."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest

from seneschal.core.characters import (
    ARCHIVE_MAX_FILE,
    ARCHIVE_MAX_TOTAL,
    Character,
    CharacterError,
    CharacterStore,
    Meta,
    Permissions,
    copy_name,
    read_archive,
    write_archive,
)
from tests.conftest import VOICE
from tests.test_admin_api import Api

HEADER = json.dumps({"schema_version": 1})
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
        permissions=Permissions(denied_skills=("core.skill.maths",)),
        meta=Meta(author="A. Writer", url="https://example.com/gardener", version="1.2"),
        licence="CC BY 4.0",
    )
    data = write_archive(character, {"en": PACK})
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert sorted(z.namelist()) == [
            "LICENCE",
            "character.json",
            "lore.md",
            "meta.json",
            "packs/en.json",
        ]
        stored = json.loads(z.read("character.json"))
        assert not {"port", "meta", "licence", "lore"} & stored.keys()
        assert z.read("lore.md") == b"Tends the roses.\n"
        assert json.loads(z.read("meta.json")) == {
            "schema_version": 1,
            "author": "A. Writer",
            "url": "https://example.com/gardener",
            "version": "1.2",
        }
        assert z.read("LICENCE") == b"CC BY 4.0\n"
    archive = read_archive(data)
    assert archive.character.id == "gardener"
    assert archive.character.lore == "Tends the roses."
    assert archive.character.permissions.denied_skills == ("core.skill.maths",)
    assert archive.character.meta == character.meta
    assert archive.character.licence == "CC BY 4.0"
    assert archive.packs == {"en": PACK}


def test_no_meta_json_is_schema_version_1_and_no_credits() -> None:
    archive = read_archive(make_zip({"character.json": character_json()}))
    assert archive.character.meta == Meta()
    assert archive.character.licence == ""
    data = write_archive(Character(id="plain", name="Plain", port=10701), {})
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert sorted(z.namelist()) == ["character.json", "lore.md", "meta.json"]
        assert z.read("lore.md") == b""
        assert json.loads(z.read("meta.json")) == {"schema_version": 1}


@pytest.mark.parametrize(
    ("data", "says"),
    [
        (b"not a zip", "not a character archive"),
        (make_zip({"meta.json": HEADER}), "isn't a character archive: it has no character.json"),
        (
            make_zip({"archive.json": HEADER, "character.json": character_json()}),
            "files a character does not have: archive.json",
        ),
        (
            make_zip({"meta.json": '{"schema_version": 2}', "character.json": character_json()}),
            "meta.json: schema version 2 needs a newer Seneschal",
        ),
        (
            make_zip({"meta.json": '{"author": "x"}', "character.json": character_json()}),
            "meta.json is not valid: schema_version",
        ),
        (
            make_zip(
                {
                    "meta.json": '{"schema_version": 1, "url": "javascript:x"}',
                    "character.json": "{}",
                }
            ),
            "meta.json is not valid: url",
        ),
        (
            make_zip({"meta.json": '{"schema_version": 1, "format": "x"}', "character.json": "{}"}),
            "meta.json is not valid: format",
        ),
        (
            make_zip({"character.json": character_json(meta={"author": "x"})}),
            "character.json: meta belongs in meta.json.",
        ),
        (
            make_zip({"character.json": character_json(lore="x", licence="y")}),
            "character.json: licence belongs in LICENCE; lore belongs in lore.md.",
        ),
        (
            make_zip({"character.json": character_json(), "lore.md": "x" * 20001}),
            "lore.md is longer than 20000 characters",
        ),
        (make_zip({"character.json": "[]"}), "character.json: it is not a JSON object"),
        (
            make_zip({"character.json": character_json(), "LICENCE": "x" * 70000}),
            "LICENCE is longer than",
        ),
        (
            make_zip({"meta.json": HEADER, "character.json": character_json(port=1)}),
            "character.json is not valid: port",
        ),
        (
            make_zip({"meta.json": HEADER, "character.json": character_json(id="../x")}),
            "character.json is not valid: id",
        ),
        (
            make_zip(
                {
                    "meta.json": HEADER,
                    "character.json": character_json(),
                    "../../etc/passwd": "x",
                    "packs/EN.json": "{}",
                }
            ),
            "files a character does not have: ../../etc/passwd, packs/EN.json",
        ),
        (
            make_zip({"meta.json": HEADER, "character.json": b"\xff\xfe", "packs/en.json": "{}"}),
            "not UTF-8",
        ),
        (
            make_zip(
                {
                    "meta.json": HEADER,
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


def test_the_folder_on_disk_matches_the_archive(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path)
    character = Character(
        id="cook",
        name="Cook",
        port=10702,
        meta=Meta(author="A. Writer"),
        licence="Shared under CC BY 4.0.",
        lore="# The Cook\n\nRuns the kitchens.",
    )
    store.save(character)
    folder = tmp_path / "cook"
    assert sorted(p.name for p in folder.iterdir()) == [
        "LICENCE",
        "character.json",
        "lore.md",
        "meta.json",
    ]
    assert (folder / "lore.md").read_text() == "# The Cook\n\nRuns the kitchens.\n"
    assert "lore" not in json.loads((folder / "character.json").read_text())
    assert json.loads((folder / "meta.json").read_text()) == {
        "schema_version": 1,
        "author": "A. Writer",
    }
    assert store.load() == [character]

    store.save(character.model_copy(update={"licence": "", "lore": "", "meta": Meta()}))
    assert not (folder / "LICENCE").exists()
    assert (folder / "lore.md").read_text() == ""
    assert json.loads((folder / "meta.json").read_text()) == {"schema_version": 1}


def test_folders_without_meta_json_still_load_and_newer_ones_are_skipped(
    tmp_path: Path,
) -> None:
    old = tmp_path / "old"
    old.mkdir()
    (old / "character.json").write_text(json.dumps({"id": "old", "name": "Old", "port": 10701}))
    newer = tmp_path / "newer"
    newer.mkdir()
    (newer / "character.json").write_text(
        json.dumps({"id": "newer", "name": "Newer", "port": 10702})
    )
    (newer / "meta.json").write_text('{"schema_version": 2}')
    store = CharacterStore(tmp_path)
    assert [c.id for c in store.load()] == ["old"]
    assert any("newer" in n and "needs a newer Seneschal" in n for n in store.notices)


def test_too_large_in_all() -> None:
    files: dict[str, str | bytes] = {"meta.json": HEADER, "character.json": character_json()}
    for i in range(ARCHIVE_MAX_TOTAL // ARCHIVE_MAX_FILE):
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
    async with api.http.get(api.base + "/api/admin/characters/isabeau/export", ssl=False) as r:
        assert r.status == 200
        assert r.content_type == "application/zip"
        assert 'filename="isabeau.seneschal.zip"' in r.headers["Content-Disposition"]
        exported = await r.read()

    status, summary = await upload(api, "/api/admin/character-imports/inspect", exported)
    assert status == 200, summary
    assert summary["character"]["id"] == "isabeau"
    assert summary["packs"] == ["en"]
    assert summary["problems"] == []
    assert summary["clash"] == "Isabeau"
    assert summary["copy_name"] == "Isabeau 2"
    assert summary["voice_offered"] is False  # the fake speech server offers another voice

    status, made = await upload(api, "/api/admin/character-imports?mode=new", exported)
    assert status == 201, made
    copy = made["character"]
    assert (copy["id"], copy["name"]) == ("isabeau-2", "Isabeau 2")
    assert copy["port"] != api.core.known["isabeau"].port
    assert set(api.core.characters.packs("isabeau-2")) == {"en"}

    # Replace: the archive's character, its own port kept, its packs exactly the archive's.
    archive = read_archive(exported)
    changed = archive.character.model_copy(
        update={
            "name": "Steward",
            "voice": archive.character.voice.model_copy(update={"name": VOICE}),
        }
    )
    data = write_archive(Character(**changed.model_dump(), port=1024), {"de": PACK})
    port = api.core.known["isabeau"].port
    status, replaced = await upload(api, "/api/admin/character-imports?mode=replace", data)
    assert status == 200, replaced
    assert (replaced["character"]["name"], replaced["character"]["port"]) == ("Steward", port)
    assert set(api.core.characters.packs("isabeau")) == {"de"}
    assert replaced["renamed"]

    status, audit = await api.call("GET", "/api/admin/audit")
    imports = [e for e in audit if e["action"] == "character.import"]
    assert [e["detail"]["mode"] for e in imports] == ["replace", "new"]
    assert any(e["action"] == "character.export" for e in audit)


async def test_imports_that_are_refused(api: Api) -> None:
    bad_pack = make_zip(
        {
            "meta.json": HEADER,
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

    good = make_zip({"meta.json": HEADER, "character.json": character_json()})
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
