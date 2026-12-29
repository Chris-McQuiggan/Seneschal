"""A character's pictures of what it is doing and of its moods: kept with it, managed in the panel,
and shown by display clients (ADR-031)."""

from __future__ import annotations

import io
import json
import logging
import zipfile
from pathlib import Path
from typing import Any

import pytest

from seneschal.api import HomeAssistantError, Outcome, TextFact
from seneschal.core.characters import (
    ARCHIVE_MAX_TOTAL,
    PORTRAIT_FILE,
    PORTRAIT_MAX,
    PORTRAITS_MAX,
    Character,
    CharacterError,
    CharacterStore,
    read_archive,
    write_archive,
)
from seneschal.core.conversation import AGAIN
from tests.test_admin_api import Api
from tests.test_presence import (
    KITCHEN,
    KITCHEN_B,
    change,
    connect,
    home,
    sent,
    shown,
    states,
)
from tests.test_surface import wait_for
from tests.test_timers import house, say

__all__ = ["home", "house"]


def picture(n: int, size: int = 32) -> bytes:
    """A WebP image that is not like the others."""
    return b"RIFF\x10\x00\x00\x00WEBPVP8 " + n.to_bytes(4) + bytes(size - 20)


# Kept with the character.


@pytest.fixture
def store(tmp_path: Path) -> CharacterStore:
    store = CharacterStore(tmp_path)
    (tmp_path / "gardener").mkdir()
    return store


def test_a_character_keeps_its_pictures(store: CharacterStore) -> None:
    folder = store.root / "gardener"
    store.save_portrait("gardener", picture(0))
    for n, name in enumerate(("smile", "listening", "grim-2")):
        store.save_portrait("gardener", picture(n), name)
    assert (folder / "portraits/smile.webp").read_bytes() == picture(0)
    assert store.portrait_names("gardener") == ("grim-2", "listening", "smile")
    assert store.portrait("gardener", "listening") == picture(1)
    assert store.portrait("gardener", "sad") is None

    # Its tag follows the picture, not its name.
    before = store.portrait_tag("gardener", "smile")
    assert before == store.portrait_tag("gardener") is not None
    store.save_portrait("gardener", picture(9, 40), "smile")
    assert store.portrait_tag("gardener", "smile") not in (None, before)
    assert store.portrait_tag("gardener", "sad") is None

    # What is not a picture's name is none, and nothing outside the folder is reached.
    (folder / "portraits/Not One.webp").write_bytes(picture(4))
    (folder / "portraits/notes.txt").write_text("x")
    assert store.portrait_names("gardener") == ("grim-2", "listening", "smile")
    for name in ("../portrait", "Smile", "", "a" * 33):
        assert store.portrait("gardener", name) is None
        with pytest.raises(ValueError, match="not a picture's name"):
            store.save_portrait("gardener", picture(5), name)

    store.save_portrait("gardener", None, "grim-2")
    assert store.portraits("gardener") == (
        picture(0),
        {"listening": picture(1), "smile": picture(9, 40)},
    )
    # They are all replaced together; and without a portrait there are no others.
    store.save_portraits("gardener", picture(6), {"sad": picture(7)})
    assert store.portraits("gardener") == (picture(6), {"sad": picture(7)})
    store.save_portrait("gardener", None)
    assert store.portraits("gardener") == (None, {})
    assert not (folder / "portraits/sad.webp").exists()


def archive_of(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("character.json", json.dumps({"id": "gardener", "name": "Gardener"}))
        for name, data in files.items():
            archive.writestr(name, data)
    return out.getvalue()


def test_an_archive_carries_them() -> None:
    character = Character(id="gardener", name="Gardener", port=10705)
    pictures = {"smile": picture(1), "listening": picture(2)}
    data = write_archive(character, {}, picture(0), pictures)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert {n for n in z.namelist() if n.endswith(".webp")} == {
            "portrait.webp",
            "portraits/listening.webp",
            "portraits/smile.webp",
        }
    archive = read_archive(data)
    assert (archive.portrait, archive.portraits) == (picture(0), pictures)
    assert read_archive(write_archive(character, {}, picture(0))).portraits == {}
    # As many as a character may have, as large as they may be, fit in one.
    full = {f"mood{n}": picture(n, PORTRAIT_MAX) for n in range(PORTRAITS_MAX)}
    data = write_archive(character, {}, picture(0, PORTRAIT_MAX), full)
    assert len(data) < ARCHIVE_MAX_TOTAL
    assert read_archive(data).portraits == full


@pytest.mark.parametrize(
    ("files", "says"),
    [
        ({"portraits/smile.webp": picture(1)}, f"but no {PORTRAIT_FILE}"),
        (
            {PORTRAIT_FILE: picture(0), "portraits/smile.webp": b"GIF89a"},
            "portraits/smile.webp is not a WebP image",
        ),
        (
            {PORTRAIT_FILE: picture(0), "portraits/Smile.webp": picture(1)},
            "does not have: portraits/Smile.webp",
        ),
        (
            {PORTRAIT_FILE: picture(0)}
            | {f"portraits/mood{n}.webp": picture(n) for n in range(PORTRAITS_MAX + 1)},
            f"more than {PORTRAITS_MAX} pictures",
        ),
    ],
)
def test_archives_whose_pictures_do_not_fit_are_refused(files: dict[str, bytes], says: str) -> None:
    with pytest.raises(CharacterError, match=says):
        read_archive(archive_of(files))


# In the panel.


async def put(api: Api, name: str, data: bytes, character: str = "isabeau") -> tuple[int, str]:
    async with api.http.put(
        f"{api.base}/api/admin/characters/{character}/portraits/{name}",
        data=data,
        headers={"Content-Type": "image/webp", "X-CSRF-Token": api.csrf},
        ssl=False,
    ) as r:
        return r.status, "" if r.status == 204 else (await r.json())["error"]["code"]


async def listed(api: Api) -> list[dict[str, Any]]:
    status, out = await api.call("GET", "/api/admin/characters/isabeau/portraits")
    assert (status, out["most"]) == (200, PORTRAITS_MAX)
    return out["pictures"]


async def test_the_panel_lists_adds_and_removes_them(api: Api) -> None:
    pack = {
        "core.maths.result": [
            {"say": ["[smile] {result}.", "[smile] [nod] It is {result} [smile]."]},
            {"say": "[gesture:bow] [thinking] {result}."},
        ],
        "_default": [{"say": "Done."}],
    }
    await api.core.save_pack("isabeau", "en", json.dumps(pack), "test")
    # The states, then the moods its lines use, those of the most lines first.
    assert [(p["name"], p["state"], p["lines"], p["present"]) for p in await listed(api)] == [
        ("idle", True, 0, False),
        ("listening", True, 0, False),
        ("thinking", True, 1, False),
        ("speaking", True, 0, False),
        ("smile", False, 2, False),
        ("nod", False, 1, False),
    ]
    assert await put(api, "smile", picture(1)) == (204, "")
    assert await put(api, "speaking", picture(2)) == (204, "")
    assert await put(api, "grim", picture(3)) == (204, "")
    present = {p["name"]: p["lines"] for p in await listed(api) if p["present"]}
    assert present == {"speaking": 0, "smile": 2, "grim": 0}
    path = "/api/admin/characters/isabeau/portraits"
    async with api.http.get(f"{api.base}{path}/grim", ssl=False) as r:
        assert (r.status, r.content_type, await r.read()) == (200, "image/webp", picture(3))

    assert await put(api, "smile", b"GIF89a") == (422, "invalid_portrait")
    assert await put(api, "smile", picture(1), "nobody") == (404, "not_found")
    assert (await put(api, "Smile", picture(1)))[0] == 404  # a cue has no capitals
    for n in range(PORTRAITS_MAX - 3):
        assert await put(api, f"mood{n}", picture(n)) == (204, "")
    assert await put(api, "one-more", picture(1)) == (409, "too_many_portraits")
    assert await put(api, "grim", picture(4)) == (204, "")  # one it has can be replaced

    assert (await api.call("DELETE", f"{path}/grim"))[0] == 204
    assert (await api.call("GET", f"{path}/grim"))[0] == 404
    assert "grim" not in [p["name"] for p in await listed(api)]
    log = [e for e in (await api.call("GET", "/api/admin/audit"))[1] if "portrait" in e["action"]]
    assert log[0]["action"] == "character.portrait_remove"
    assert log[0]["detail"] == {"character": "isabeau", "name": "grim"}

    # They fall back on the portrait: with none, there is nothing to fall back on.
    assert (await api.call("DELETE", "/api/admin/characters/isabeau/portrait"))[0] == 204
    assert [p for p in await listed(api) if p["present"]] == []
    assert await put(api, "smile", picture(1)) == (409, "portrait_needed")


async def test_lines_for_every_character_count_too(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    await api.core.save_pack(
        "isabeau", "en", json.dumps({"_default": [{"say": "[wink] Yes."}]}), "t"
    )
    everyone = {"en": json.dumps({"core.chat.joke": [{"say": ["[wink] Ha.", "[laugh] Ha."]}]})}
    monkeypatch.setattr(api.core.modules, "shared_packs", lambda: everyone)
    api.core.characters.save_pack("isabeau", "de", "not a pack")  # by hand, and not loaded
    moods = {p["name"]: p["lines"] for p in await listed(api) if not p["state"]}
    assert moods == {"wink": 2, "laugh": 1}


async def test_an_archive_with_pictures_is_exported_and_imported(api: Api) -> None:
    pictures = {name: picture(n, 700_000) for n, name in enumerate(("smile", "sad", "idle"))}
    for name, data in pictures.items():
        assert await put(api, name, data) == (204, "")
    url = f"{api.base}/api/admin/characters/isabeau/export"
    async with api.http.get(url, ssl=False) as r:
        archive = await r.read()
    assert len(archive) > 2 * 1024**2  # which other requests may not be

    async def send(path: str, data: bytes) -> tuple[int, Any]:
        async with api.http.post(
            f"{api.base}/api/admin/{path}",
            data=data,
            headers={"Content-Type": "application/zip", "X-CSRF-Token": api.csrf},
            ssl=False,
        ) as r:
            return r.status, await r.json()

    status, summary = await send("character-imports/inspect", archive)
    assert (status, summary["portrait"]) == (200, True)
    assert summary["portraits"] == ["idle", "sad", "smile"]
    status, out = await send("character-imports?mode=new", archive)
    assert status == 201, out
    assert api.core.characters.portraits(out["character"]["id"])[1] == pictures
    # Replaced by an archive, a character has that one's pictures and no others.
    assert await put(api, "grim", picture(1)) == (204, "")
    status, out = await send("character-imports?mode=replace", archive)
    assert status == 200, out
    assert api.core.characters.portraits("isabeau")[1] == pictures
    status, err = await send("character-imports/inspect", bytes(ARCHIVE_MAX_TOTAL + 1))
    assert (status, err["error"]["code"]) == (413, "too_large")


# Shown by displays.

RESULT = "core.maths.result"


async def moods(
    home: Api, *names: str, says: str = "[nod] [gesture:bow] [smile] {result}."
) -> None:
    """Give the character these pictures, and one line for every sum."""
    for n, name in enumerate(names):
        await home.core.set_portrait("isabeau", picture(n), "test", name)
    pack = {RESULT: [{"say": says}], "_default": [{"say": "Done."}]}
    await home.core.save_pack("isabeau", "en", json.dumps(pack), "test")


@pytest.mark.parametrize(
    ("pictures", "says", "mood"),
    [
        (("smile", "sad"), "[nod] [gesture:bow] [smile] [sad] {result}.", "smile"),
        (("sad",), "[nod] [smile] {result} [sad].", "sad"),
        (("thinking",), "[thinking] {result}.", "thinking"),
        ((), "[smile] {result}.", None),
        (("smile",), "{result}.", None),
    ],
)
async def test_a_replys_mood_is_its_first_cue_with_a_picture(
    api: Api, pictures: tuple[str, ...], says: str, mood: str | None
) -> None:
    await moods(api, *pictures, says=says)
    reply = await say(api, "what is two plus two")
    assert (reply.outcome_key, reply.text) == (RESULT, "4.")
    assert reply.mood == mood
    # Said again on request, it has none: a mood is not kept.
    again = await say(api, "say that again")
    assert (again.outcome_key, again.text, again.mood) == (AGAIN, "4.", None)


async def test_a_display_shows_the_state_and_the_mood(home: Api) -> None:
    await moods(home, "smile", "listening")
    avatar = await connect(home, "kitchen", "avatar")
    others = [await connect(home, "strip", "captions"), await connect(home, "speaker", "media")]
    for display in (avatar, *others):
        await wait_for(lambda display=display: states(display) == ["idle"])

    for state, seen in (("listening", "listening"), ("processing", "thinking")):
        await change(home, state)
        await wait_for(lambda seen=seen: states(avatar)[-1] == seen)
    await say(home, "what is two plus two", "dev-ka")
    await change(home, "responding")
    await wait_for(lambda: states(avatar)[-1] == "speaking")
    assert sent(avatar, "assistant.state") == [
        {"state": "idle", "mood": None},
        {"state": "listening", "mood": None},
        {"state": "thinking", "mood": None},
        {"state": "speaking", "mood": "smile"},
    ]
    for display in others:
        await wait_for(lambda display=display: states(display)[-1] == "speaking")
        assert [s["mood"] for s in sent(display, "assistant.state")] == [None] * 4

    # Each picture has a path of its own, fetched with the client's token.
    character = sent(avatar, "assistant.character")[-1]
    paths: Any = character["portraits"]
    assert sorted(paths) == ["listening", "smile"]
    assert paths["smile"].startswith("/api/surface/characters/isabeau/portraits/smile?v=")
    assert await avatar.portrait(paths["smile"]) == picture(0)
    assert await avatar.portrait(paths["listening"]) == picture(1)
    assert await avatar.portrait(paths["smile"].replace("smile", "sad")) is None
    async with home.http.get(home.base + paths["smile"], ssl=False) as r:
        assert r.status == 401
    [strip, _] = others
    assert sent(strip, "assistant.character")[-1]["portraits"] == {}

    # The next words have a mood of their own, or none.
    await change(home, "idle")
    await say(home, "go home", "dev-ka")
    await change(home, "responding")
    await wait_for(lambda: states(avatar)[-2:] == ["idle", "speaking"])
    assert sent(avatar, "assistant.state")[-1]["mood"] is None

    # A picture that is replaced or removed is told of at once.
    await home.core.set_portrait("isabeau", None, "test", "smile")
    await wait_for(
        lambda: list(sent(avatar, "assistant.character")[-1]["portraits"]) == ["listening"]  # type: ignore[call-overload]
    )


async def test_a_mood_is_kept_nowhere(home: Api, caplog: pytest.LogCaptureFixture) -> None:
    await moods(home, "wistful", says="[wistful] {result}.")
    avatar = await connect(home, "kitchen", "avatar")
    await wait_for(lambda: states(avatar) == ["idle"])
    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        await change(home, "processing")
        await wait_for(lambda: states(avatar)[-1] == "thinking")
        await say(home, "what is two plus two", "dev-ka")
        await change(home, "responding")
        await wait_for(lambda: sent(avatar, "assistant.state")[-1]["mood"] == "wistful")
        await change(home, "idle")
        await wait_for(lambda: states(avatar)[-1] == "idle")
    await home.core.tracing.flush()
    _, [request, *_] = await home.call("GET", "/api/admin/traces")
    _, spans = await home.call("GET", f"/api/admin/traces/{request['trace_id']}")
    assert RESULT in json.dumps(spans)
    assert "wistful" not in json.dumps([request, spans])
    assert "wistful" not in home.core.metrics.exposition().decode()
    assert "wistful" not in caplog.text


async def test_the_character_asked_is_seen_thinking(home: Api) -> None:
    """With two characters in a room, the one who is busy there is the one shown."""
    await home.core.add_shipped("peregrine", "test")
    wall = await connect(home, "wall", "avatar", area="kitchen")
    await wait_for(lambda: states(wall) == ["idle"])
    await say(home, "go home", "dev-ka")
    await wait_for(lambda: shown(wall) == ["isabeau"])

    await change(home, "responding")
    await wait_for(lambda: states(wall)[-1] == "speaking")
    await change(home, "processing", KITCHEN_B)
    await home.core.conversation.handle(
        home.core.known["peregrine"],
        "go home",
        language="en",
        conversation_id="c9",
        device_id="dev-kb",
        satellite_id=KITCHEN_B,
    )
    await wait_for(lambda: shown(wall) == ["isabeau", "peregrine"])
    await change(home, "responding", KITCHEN_B)
    # Peregrine is done first: what is left to see is Isabeau, still speaking.
    await change(home, "idle", KITCHEN_B)
    await wait_for(lambda: shown(wall) == ["isabeau", "peregrine", "isabeau"])
    assert states(wall)[-1] == "speaking"
    # When nobody is busy, it is the last who answered.
    await change(home, "idle")
    await wait_for(lambda: shown(wall)[-1] == "peregrine")
    assert states(wall)[-1] == "idle"


async def test_an_announcement_is_made_by_someone_in_a_mood(
    home: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    core = home.core
    await core.add_shipped("peregrine", "test")
    await core.set_portrait("peregrine", picture(1), "test", "smile")
    line = {"core.calls.message": [{"say": "[smile] {message}"}], "_default": [{"say": "Done."}]}
    await core.save_pack("peregrine", "en", json.dumps(line), "test")
    avatar = await connect(home, "kitchen", "avatar")
    await wait_for(lambda: states(avatar) == ["idle"])
    await say(home, "go home", "dev-ka")
    await wait_for(lambda: shown(avatar) == ["isabeau"])

    async def answering(_device: str) -> tuple[Character | None, ...]:
        return (core.known["peregrine"],)

    monkeypatch.setattr(core.satellites, "answering", answering)
    during: list[tuple[object, object]] = []
    errors: list[HomeAssistantError] = []

    async def command_within(_within: float, _type: str, **_payload: object) -> None:
        if errors:
            raise errors.pop()
        await change(home, "responding")
        await wait_for(lambda: states(avatar)[-1] == "speaking")
        during.append((shown(avatar)[-1], sent(avatar, "assistant.state")[-1]["mood"]))
        await change(home, "idle")
        await wait_for(lambda: states(avatar)[-1] == "idle")

    monkeypatch.setattr(core.ha, "command_within", command_within)
    speaking: Any = core.modules._announcements  # pyright: ignore[reportPrivateUsage]
    message = Outcome(key="core.calls.message", facts={"message": TextFact(value="Dinner")})
    assert (await speaking.say(KITCHEN, message)).result == "said"
    assert during == [("peregrine", "smile")]

    # Home Assistant's own announcements have no mood, whether or not the core's was made.
    errors.append(HomeAssistantError("service_validation_error", "Not supported"))
    assert (await speaking.say(KITCHEN, message)).result == "failed"
    await change(home, "responding")
    await wait_for(lambda: states(avatar)[-1] == "speaking")
    assert sent(avatar, "assistant.state")[-1] == {"state": "speaking", "mood": None}
    # Who answers there next is still chosen by who answered, not by who announced.
    assert core.activity.answered("dev-ka") == "isabeau"
