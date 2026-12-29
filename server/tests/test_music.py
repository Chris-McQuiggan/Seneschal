"""`core.skill.music_assistant`: Music Assistant's players through Home Assistant."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from importlib import resources
from typing import Any

import pytest

from seneschal.api import (
    DECLINED,
    AreaRef,
    FloorRef,
    HomeAssistantError,
    HomeAssistantUnavailable,
    ListFact,
    Outcome,
    PersonRef,
    RequestContext,
    RoomFact,
    TextFact,
)
from seneschal.core.modules import NoPlaces
from seneschal.modules.intent_templates import IntentTemplatesSettings, TemplateIntents
from seneschal.modules.skill_music_assistant import MusicSettings, MusicSkill, finding
from seneschal.modules.skill_music_assistant.players import alike, same
from tests.fakes.host import FakeHa, FakeHost
from tests.test_admin_api import Api

STUDY = RequestContext(
    character_id="isabeau", language="en", text="", conversation_id="c", area_id="study"
)
SAM = PersonRef(id="p1", name="Sam", source="voice")
NOWHERE = STUDY.model_copy(update={"area_id": None})
KITCHEN = STUDY.model_copy(update={"area_id": "kitchen"})
ATTIC = STUDY.model_copy(update={"area_id": "attic"})
SHELF, DESK, OVEN = "media_player.shelf", "media_player.desk", "media_player.oven"
HOUSE, UPSTAIRS = "media_player.house", "media_player.upstairs"
ROOMS = {SHELF: "study", DESK: "study", OVEN: "kitchen"}
NAMES = {
    SHELF: "Bookshelf",
    DESK: "Desk speaker",
    OVEN: "Oven",
    HOUSE: "Whole house",
    UPSTAIRS: "Upper speakers",
}
#: What a player that Home Assistant's own "play" could use says it can do.
SEARCHES = 0x200 | 0x400000


class Places(NoPlaces):
    def areas(self) -> list[AreaRef]:
        floors = {"study": "top", "attic": "top", "kitchen": "ground"}
        return [AreaRef(id=n, name=n.capitalize(), floor_id=f) for n, f in floors.items()]

    def floors(self) -> list[FloorRef]:
        return [FloorRef(id="top", name="Upstairs"), FloorRef(id="ground", name="Ground floor")]

    def room_of(self, entity_id: str) -> str | None:
        return ROOMS.get(entity_id)


def item(
    name: str, artist: str | None = None, album: str | None = None, kind: str = "track"
) -> dict[str, Any]:
    media: dict[str, Any] = {"name": name, "media_type": kind, "uri": f"library://{kind}/{name}"}
    if artist:
        media["artists"] = [{"name": artist}]
    if album:
        media["album"] = {"name": album}
    return {"queue_item_id": f"q-{name}", "name": name, "media_item": media}


class MusicHouse(FakeHa):
    """Home Assistant with Music Assistant: a study with two players, and one in the kitchen."""

    def __init__(self) -> None:
        super().__init__()
        self.installed = True
        self.states = {SHELF: "idle", DESK: "idle", OVEN: "idle"}
        #: Which players each group has.
        self.groups: dict[str, list[str]] = {}
        self.queues: dict[str, tuple[Any, Any]] = {}
        #: What each name finds: what plays then. "artist:Abba" is found only as that kind.
        self.library: dict[str, dict[str, Any]] = {}
        #: Whether a player goes on saying what it played before.
        self.stuck = False
        self.played = 0
        #: By kind, what the library has, and what was played last.
        self.has: dict[str, list[str]] = {}
        self.last: list[dict[str, Any]] = []
        self.users = {"sam"}
        #: What a user has none of, though others do.
        self.lacks: set[tuple[str | None, str]] = set()
        #: Players that Home Assistant's own voice commands may not use.
        self.hidden: set[str] = set()
        self.fail: Exception | None = None

    async def follow(
        self, handler: Callable[[dict[str, object]], None], type_: str, **payload: object
    ) -> Callable[[], None]:
        stop = await super().follow(handler, type_, **payload)
        rows: dict[str, Any] = {
            e: {
                "s": s,
                "a": {
                    "friendly_name": NAMES[e],
                    "supported_features": SEARCHES,
                    "mass_player_type": "group" if e in self.groups else "player",
                    "group_members": self.groups.get(e, []),
                },
            }
            for e, s in self.states.items()
        }
        rows["media_player.screen"] = {"s": "idle", "a": {"device_class": "tv"}}
        rows["media_player.tv"] = {"s": "idle", "a": {"friendly_name": "Telly"}}
        handler({"a": rows})
        return stop

    def set(self, entity: str, state: str, **attributes: object) -> None:
        self.states[entity] = state
        for _, _, handler in self.followed:
            handler({"c": {entity: {"+": {"s": state, "a": {"volume_level": 1, **attributes}}}}})

    async def command(self, type_: str, **payload: object) -> object:
        await super().command(type_, **payload)
        p: dict[str, Any] = payload
        players = [*self.states, "media_player.screen"]
        if type_ == "config/entity_registry/list_for_display":
            rows = [{"ei": e, "di": e, "pl": "music_assistant"} for e in players]
            rows.append(
                {
                    "ei": "button.shelf_favourite",
                    "di": SHELF,
                    "pl": "music_assistant",
                    "tk": "favorite_now_playing",
                }
            )
            rows.append({"ei": "media_player.tv", "di": "tv", "pl": "other"})
            return {"entities": rows if self.installed else rows[-1:]}
        if type_ == "config/entity_registry/get_entries":
            aliases: dict[str, list[Any]] = {SHELF: ["The big speaker", None]}
            return {
                e: {
                    "device_id": e,
                    "config_entry_id": "ma1",
                    "aliases": aliases.get(e, []),
                    "options": {"conversation": {"should_expose": e not in self.hidden}},
                }
                for e in p["entity_ids"]
            }
        assert type_ == "call_service", type_
        if self.fail:
            raise self.fail
        if p["service"] == "press":
            return None
        data = p["service_data"]
        if (user := data.get("username")) is not None and user not in self.users:
            raise HomeAssistantError("service_validation_error", "No such user", "invalid_username")
        match p["service"]:
            case "get_queue":
                entity = p["target"]["entity_id"]
                now, following = self.queues.get(entity, (None, None))
                queue = {"current_item": now, "next_item": following}
                return {"response": {entity: queue}}
            case "get_library":
                kind, wanted = data["media_type"], data.get("search")
                if data.get("order_by") == "last_played_desc":
                    return {"response": {"items": self.last}}
                asked = (wanted or "").casefold()
                names = [n for n in self.has.get(kind, ()) if asked in n.casefold()]
                items = [{"uri": f"library://{kind}/{n}", "name": n} for n in names]
                return {"response": {"items": items}}
            case "play_media":
                key = " by ".join(x for x in (data["media_id"], data.get("artist")) if x)
                found = self.library.get(f"{data.get('media_type')}:{key}", self.library.get(key))
                if found is None or (user, key) in self.lacks:
                    raise HomeAssistantError(
                        "home_assistant_error",
                        f"Could not resolve ['{key}'] to playable media item",
                    )
                if data["enqueue"] == "replace" and not self.stuck:
                    self.played += 1
                    now = {**found, "queue_item_id": f"q-{self.played}"}
                    self.queues[p["target"]["entity_id"]] = (now, None)
                return None
            case _:
                return None

    def asked(self, service: str) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for type_, p in self.sent:
            if type_ == "call_service" and p["service"] == service:
                data: Any = p.get("service_data", {})
                target: Any = p.get("target", {})
                found.append({"on": target.get("entity_id"), **data})
        return found


type House = tuple[MusicSkill, MusicHouse]


async def make(settings: MusicSettings, ha: MusicHouse) -> MusicSkill:
    host = FakeHost()
    host.ha = ha
    host.where = Places()
    skill = MusicSkill(host, settings)
    await skill.start()
    await asyncio.sleep(0)
    return skill


@pytest.fixture
async def house(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[House]:
    monkeypatch.setattr(finding, "ASK_S", 0.001)
    monkeypatch.setattr(finding, "SETTLE_S", 0.003)
    ha = MusicHouse()
    ha.library = {
        "Arrival": item("When I Kissed the Teacher", "Abba", "Arrival"),
        "Stand by Me": item("Stand by Me", "Ben E. King"),
        "Emma": item("Emma", "Jane Austen"),
        "beatles": item("Something", "The Beatles"),
    }
    skill = await make(MusicSettings(listeners={"p1": "sam", "p2": "gone"}), ha)
    yield skill, ha
    await skill.stop()


@pytest.fixture
async def grouped(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[House]:
    """The same with two groups: the whole house, and the two speakers of the study, upstairs."""
    monkeypatch.setattr(finding, "ASK_S", 0.001)
    monkeypatch.setattr(finding, "SETTLE_S", 0.003)
    ha = MusicHouse()
    ha.groups = {HOUSE: [SHELF, DESK, OVEN], UPSTAIRS: [SHELF, DESK]}
    ha.states |= {HOUSE: "idle", UPSTAIRS: "idle"}
    ha.library = {"Arrival": item("Dancing Queen", "Abba", "Arrival")}
    skill = await make(MusicSettings(), ha)
    yield skill, ha
    await skill.stop()


def said(**facts: str) -> dict[str, TextFact]:
    return {k: TextFact(value=v) for k, v in facts.items()}


def room(area_id: str, name: str) -> RoomFact:
    return RoomFact(area_id=area_id, name=name)


async def test_an_album_plays_in_the_room_and_is_named(house: House) -> None:
    skill, ha = house
    outcome = await skill.run("core.music.play", {"title": "Arrival", "kind": "album"}, STUDY)
    assert outcome.key == "core.music.playing"
    # As Music Assistant found it; and here, so no room is said.
    assert outcome.facts == said(title="Arrival", artist="Abba", kind="album")
    assert ha.asked("play_media") == [
        {
            "on": SHELF,
            "media_id": "Arrival",
            "media_type": "album",
            "enqueue": "replace",
            "shuffle": False,
        }
    ]


@pytest.mark.parametrize(
    ("arguments", "data", "facts"),
    [
        (
            {"title": "Arrival", "kind": "album", "shuffle": "yes"},
            {"shuffle": True},
            said(title="Arrival", artist="Abba", kind="album", shuffled="yes"),
        ),
        (
            {"title": "beatles", "similar": "yes"},
            {"radio_mode": True, "media_type": "artist"},
            said(title="The Beatles", kind="artist", song="Something", similar="yes"),
        ),
        (
            {"title": "Arrival", "latest": "yes"},
            {"start_item": "latest", "media_type": "podcast"},
            said(title="Arrival", kind="podcast", song="When I Kissed the Teacher"),
        ),
        (
            {"title": "Emma", "kind": "audiobook"},
            {"media_type": "audiobook"},
            said(title="Emma", artist="Jane Austen", kind="audiobook"),
        ),
        ({"title": "Emma", "kind": "radio"}, {}, said(title="Emma", kind="radio")),
    ],
)
async def test_every_way_to_play(
    house: House, arguments: dict[str, str], data: dict[str, object], facts: dict[str, TextFact]
) -> None:
    skill, ha = house
    outcome = await skill.run("core.music.play", arguments, STUDY)
    assert outcome.facts == facts
    sent = ha.asked("play_media")[-1]
    assert data.items() <= sent.items()


async def test_by_is_the_artist_only_when_that_finds_something(house: House) -> None:
    skill, ha = house
    ha.library["Waterloo by Abba"] = item("Waterloo", "Abba")
    outcome = await skill.run(
        "core.music.play", {"title": "Waterloo by Abba", "kind": "track"}, STUDY
    )
    assert outcome.facts == said(title="Waterloo", artist="Abba", kind="track")
    assert ha.asked("play_media")[-1]["artist"] == "Abba"
    outcome = await skill.run("core.music.play", {"title": "Stand by Me", "kind": "track"}, STUDY)
    assert outcome.facts["title"] == TextFact(value="Stand by Me")
    outcome = await skill.run("core.music.play", {"title": "Nonsense", "similar": "yes"}, STUDY)
    assert outcome.key == "core.music.not_found"
    assert outcome.facts == said(title="Nonsense", similar="yes")
    assert [a["media_type"] for a in ha.asked("play_media")[-2:]] == ["artist", "track"]


async def test_by_somebody_else(house: House) -> None:
    skill, ha = house

    async def play(title: str) -> Outcome:
        return await skill.run("core.music.play", {"title": title, "kind": "track"}, STUDY)

    # What is found under the name is somebody else's: the whole name is tried before it is taken.
    ha.library["Stand by Me"] = item("Stand", "R.E.M.")
    ha.library["track:Stand by Me"] = item("Stand by Me", "Ben E. King")
    assert (await play("Stand by Me")).facts["artist"] == TextFact(value="Ben E. King")
    ha.library = {"Waterloo by Aba": item("Waterloo", "Abba")}
    assert (await play("Waterloo by Aba")).facts == said(
        title="Waterloo", artist="Abba", kind="track"
    )
    # The album or the songs of somebody, without a name of their own.
    ha.library = {"artist:Abba": item("Waterloo", "Abba")}
    outcome = await skill.run("core.music.play", {"title": "by Abba", "kind": "album"}, STUDY)
    assert outcome.facts == said(title="Abba", kind="artist", song="Waterloo")


async def test_a_name_alone(house: House) -> None:
    skill, ha = house
    ha.has = {
        "artist": ["The Beatles", "The Beatles Revival Band"],
        "playlist": ["Sunday", "Sunday Evening", "Cooking"],
        "radio": ["BBC Radio 4 Extra", "BBC Radio 4", "Radio Ga Ga Hits"],
    }
    ha.library |= {
        "library://artist/The Beatles": item("Something", "The Beatles"),
        "library://playlist/Sunday": item("Dancing Queen", "Abba"),
        "library://playlist/Cooking": item("Bohemian Rhapsody", "Queen"),
        "library://radio/BBC Radio 4": item("BBC Radio 4", kind="radio"),
        "Waterloo": item("Waterloo", "Abba", "Waterloo"),
        "Queen": item("We Will Rock You", "Queen", "News of the World"),
        "artist:Queen": item("Bohemian Rhapsody", "Queen"),
        "Example Weekly": item("Episode 1", kind="podcast_episode"),
        "The Sound of Music": item("The Sound of Music", "Julie Andrews"),
        "Radio Ga Ga": item("Radio Ga Ga", "Queen"),
    }

    async def play(title: str) -> dict[str, str]:
        outcome = await skill.run("core.music.play", {"title": title, "plain": "yes"}, STUDY)
        assert outcome.key == "core.music.playing", title
        return {k: v.value for k, v in outcome.facts.items() if isinstance(v, TextFact)}

    # Music Assistant alone would play one song for each of these.
    beatles = {"title": "The Beatles", "kind": "artist", "song": "Something"}
    assert await play("beatles") == beatles
    assert await play("Sunday") == {
        "title": "Sunday",
        "kind": "playlist",
        "song": "Dancing Queen",
    }
    assert (await play("cooking music"))["title"] == "Cooking"
    assert await play("Radio 4") == {"title": "BBC Radio 4", "kind": "radio"}
    # Not in the library: what was found says what it is.
    assert await play("Waterloo") == {"title": "Waterloo", "artist": "Abba", "kind": "track"}
    assert await play("Arrival") == {"title": "Arrival", "artist": "Abba", "kind": "album"}
    assert await play("Example Weekly") == {
        "title": "Example Weekly",
        "kind": "podcast",
        "song": "Episode 1",
    }
    assert (await play("The Sound of Music"))["artist"] == "Julie Andrews"
    assert (await play("Radio Ga Ga"))["kind"] == "track"
    # A song by the one who was asked for is not all of their music.
    assert await play("Queen") == {
        "title": "Queen",
        "kind": "artist",
        "song": "Bohemian Rhapsody",
    }
    ha.library["Emma"] = item("Emma", kind="audiobook")
    assert (await play("Emma"))["kind"] == "audiobook"


async def test_a_library_that_cannot_be_searched(
    house: House, monkeypatch: pytest.MonkeyPatch
) -> None:
    skill, _ = house

    async def refuse(*_: object, **__: object) -> None:
        raise HomeAssistantError("home_assistant_error", "No such library")

    monkeypatch.setattr(finding.Finder, "library", refuse)
    outcome = await skill.run("core.music.play", {"title": "Arrival"}, STUDY)
    assert outcome.key == "core.music.playing"


async def test_some_and_my(house: House) -> None:
    skill, ha = house
    ha.has = {"artist": ["Sunday"], "playlist": ["Sunday"]}
    ha.library |= {
        "library://artist/Sunday": item("A Song", "Sunday"),
        "library://playlist/Sunday": item("Dancing Queen", "Abba"),
        "playlist:jazz": item("So What", "Miles Davis"),
        "artist:Coldplay": item("Yellow", "Coldplay"),
        "my Way": item("My Way", "Frank Sinatra"),
    }

    async def play(**arguments: str) -> Outcome:
        return await skill.run("core.music.play", arguments, STUDY)

    assert (await play(title="Sunday")).facts["kind"] == TextFact(value="artist")
    assert (await play(title="Sunday", mine="my")).facts["kind"] == TextFact(value="playlist")
    assert (await play(title="Way", mine="my")).facts["title"] == TextFact(value="My Way")
    outcome = await play(title="Nonsense", mine="my")
    assert outcome.facts == said(title="my Nonsense")
    assert (await play(title="jazz", some="yes")).facts["kind"] == TextFact(value="playlist")
    assert (await play(title="jazz music")).key == "core.music.not_found"
    assert (await play(title="Coldplay", some="yes")).facts["title"] == TextFact(value="Coldplay")


async def test_a_now_that_belongs_to_the_name(house: House) -> None:
    skill, ha = house
    ha.library |= {
        "Don't Stop Me Now": item("Don't Stop Me Now", "Queen"),
        "Don't Stop Me": item("Another", "Somebody"),
    }

    async def play(text: str, title: str) -> object:
        context = STUDY.model_copy(update={"text": text})
        outcome = await skill.run("core.music.play", {"title": title}, context)
        return outcome.facts["title"]

    found = await play("play Don't Stop Me Now", "Don't Stop Me")
    assert found == TextFact(value="Don't Stop Me Now")
    assert await play("play Arrival right now, please", "Arrival") == TextFact(value="Arrival")


async def test_music_in_general_and_favourites(house: House) -> None:
    skill, ha = house

    async def play(kind: str) -> Outcome:
        return await skill.run("core.music.play", {"kind": kind}, KITCHEN)

    outcome = await play("music")
    assert (outcome.key, outcome.facts) == ("core.music.not_found.music", said(title="music"))
    outcome = await play("favourites")
    assert outcome.key == "core.music.not_found.favourites"
    ha.library = {
        "builtin://playlist/random_tracks": item("Waterloo", "Abba"),
        "builtin://playlist/all_favorite_tracks": item("Yellow", "Coldplay"),
    }
    outcome = await play("music")  # an older Music Assistant has no endless mix
    assert outcome.key == "core.music.playing.music"
    assert outcome.facts == said(title="music", song="Waterloo")
    ha.library["builtin://playlist/infinite_mix"] = item("Fernando", "Abba")
    assert (await play("music")).facts["song"] == TextFact(value="Fernando")
    outcome = await play("favourites")
    assert outcome.key == "core.music.playing.favourites"
    # They are in a random order: a list with nothing in it leaves alone what plays.
    assert "shuffle" not in ha.asked("play_media")[-1]
    # Somebody's own, else those that "I love this song" goes to.
    known = KITCHEN.model_copy(update={"person": SAM})
    for lacks, users in ((set[tuple[str | None, str]](), ["sam"]), (None, ["sam", None])):
        ha.lacks = {("sam", "builtin://playlist/all_favorite_tracks")} if lacks is None else lacks
        before = len(ha.asked("play_media"))
        outcome = await skill.run("core.music.play", {"kind": "favourites"}, known)
        assert outcome.key == "core.music.playing.favourites"
        assert [p.get("username") for p in ha.asked("play_media")[before:]] == users
    ha.stuck = True
    assert (await play("music")).facts == said(title="music")


async def test_more_of_what_plays(house: House) -> None:
    skill, ha = house

    async def play(where: RequestContext = STUDY, **arguments: str) -> Outcome:
        return await skill.run("core.music.play", arguments, where)

    assert (await play(similar="yes")).key == "core.music.nothing_playing"
    ha.set(SHELF, "playing")
    ha.queues[SHELF] = (item("Waterloo", "Abba", "Greatest Hits"), None)
    ha.library = {
        "Abba": item("Fernando", "Abba"),
        "Greatest Hits by Abba": item("SOS", "Abba", "Greatest Hits"),
    }
    outcome = await play(title="this artist", kind="artist")
    assert outcome.facts == said(title="Abba")
    assert ha.asked("play_media")[-1]["media_type"] == "artist"
    ha.queues[SHELF] = (item("Waterloo", "Abba", "Greatest Hits"), None)
    outcome = await play(title="this", kind="album")
    assert outcome.facts == said(title="Greatest Hits", artist="Abba")
    # Like the song, when Music Assistant knows what is, and otherwise like the artist.
    ha.queues[SHELF] = (item("Waterloo", "Abba", "Greatest Hits"), None)
    outcome = await play(title="this", similar="yes")
    assert outcome.facts == said(title="Abba", similar="yes")
    asked = ha.asked("play_media")
    assert [a["media_id"] for a in asked[-2:]] == ["library://track/Waterloo", "Abba"]
    assert asked[-1]["enqueue"] == "replace_next"  # the song goes on
    ha.library["library://track/Waterloo"] = item("Dancing Queen", "Abba")
    outcome = await play(title="this one", similar="yes")
    assert outcome.facts == said(title="Waterloo", similar="yes")
    ha.library = {}
    outcome = await play(similar="yes")
    assert outcome.facts == said(title="Waterloo", similar="yes")
    ha.queues[SHELF] = (item("Birdsong"), None)
    assert (await play(title="this", kind="album")).key == "core.music.not_found"


async def test_a_song_again(house: House) -> None:
    skill, ha = house

    async def again() -> Outcome:
        return await skill.run("core.music.play", {"again": "yes"}, KITCHEN)

    ha.set(SHELF, "playing")
    ha.queues[SHELF] = (item("Waterloo", "Abba"), None)
    assert (await again()).key == "core.music.not_found"
    ha.library["library://track/Waterloo"] = item("Waterloo", "Abba")
    outcome = await again()
    assert outcome.facts == {
        **said(title="Waterloo", artist="Abba"),
        "room": room("study", "Study"),
    }
    assert ha.asked("play_media")[-1]["enqueue"] == "play"  # what follows stays
    # A book would go on from where it is.
    ha.queues[SHELF] = (item("Emma", "Jane Austen", kind="audiobook"), None)
    assert (await again()).key == DECLINED


async def test_everywhere_and_on_a_floor(grouped: House) -> None:
    skill, ha = grouped

    async def play(where: RequestContext = KITCHEN, **arguments: str) -> Outcome:
        found = {"title": "Arrival", "plain": "yes"} | arguments
        return await skill.run("core.music.play", found, where)

    def player() -> object:
        return ha.asked("play_media")[-1]["on"]

    outcome = await play(everywhere="everywhere")
    assert (player(), outcome.facts["room"]) == (HOUSE, room("", "Whole house"))
    outcome = await play(floor="top")
    assert (player(), outcome.facts["room"]) == (UPSTAIRS, room("", "Upstairs"))
    outcome = await play(storey="upstairs")
    assert (player(), outcome.facts["room"]) == (UPSTAIRS, room("", "Upstairs"))
    outcome = await play(floor="ground")  # its only speaker
    assert (player(), outcome.facts["room"]) == (OVEN, room("", "Ground floor"))
    outcome = await play(title="Arrival in the whole house")
    assert (player(), outcome.facts["room"]) == (HOUSE, room("", "Whole house"))
    outcome = await play(title="Arrival on the upper speakers")
    assert (player(), outcome.facts["speaker"]) == (UPSTAIRS, TextFact(value="Upper speakers"))
    # A storey that is no floor of the home's, and is no group's name.
    outcome = await play(storey="downstairs")
    assert (outcome.key, outcome.facts["room"]) == (
        "core.music.no_player.together",
        room("", "downstairs"),
    )
    # "Here, there and everywhere" is a name.
    ha.library["Here There and everywhere"] = item("Here, There and Everywhere", "The Beatles")
    outcome = await play(where=STUDY, title="Here There and", everywhere="everywhere")
    assert (player(), outcome.facts["artist"]) == (SHELF, TextFact(value="The Beatles"))


async def test_without_a_group_for_it(house: House) -> None:
    skill, ha = house

    async def play(**arguments: str) -> Outcome:
        return await skill.run("core.music.play", {"title": "Arrival", **arguments}, KITCHEN)

    outcome = await play(everywhere="everywhere")
    assert (outcome.key, outcome.facts) == ("core.music.no_player.together", {})
    outcome = await play(floor="top")
    assert outcome.facts == {"room": room("", "Upstairs")}
    ha.set(DESK, "unavailable")
    assert (await play(floor="top")).key == "core.music.playing"  # one speaker needs no group


async def test_a_group_plays_for_its_speakers(grouped: House) -> None:
    skill, ha = grouped
    for entity in (HOUSE, SHELF, DESK, OVEN):
        ha.set(entity, "playing")
    ha.queues[HOUSE] = (item("Waterloo", "Abba"), None)

    async def ask(where: RequestContext, **arguments: str) -> Outcome:
        return await skill.run("core.music.now_playing", arguments, where)

    assert (await ask(STUDY)).facts == said(title="Waterloo", artist="Abba")
    assert (await ask(ATTIC)).facts["room"] == room("", "Whole house")
    assert (await ask(ATTIC, storey="upstairs")).facts["room"] == room("", "Upstairs")
    assert (await ask(ATTIC, room="kitchen")).facts["room"] == room("kitchen", "Kitchen")
    outcome = await skill.run("core.music.stop_later", {"minutes": 5}, STUDY)
    assert (outcome.key, ha.asked("set_sleep_timer")[-1]["on"]) == (
        "core.music.stopping_later",
        HOUSE,
    )
    # The group has no favourite button, and the study's speaker has one.
    await skill.run("core.music.favourite", {}, STUDY)
    assert ha.asked("press") == [{"on": "button.shelf_favourite"}]
    outcome = await skill.run("core.music.move", {"room": "kitchen"}, STUDY)
    assert ha.asked("transfer_queue") == [{"on": OVEN, "source_player": HOUSE}]
    outcome = await skill.run("core.music.move", {"everywhere": "everywhere"}, STUDY)
    assert (outcome.key, len(ha.asked("transfer_queue"))) == ("core.music.moved", 1)  # it does
    # Two speakers that somebody joined for now play one music as well.
    for entity in (HOUSE, OVEN):
        ha.set(entity, "idle")
    for entity in (SHELF, DESK):
        ha.set(entity, "playing", group_members=[SHELF, DESK])
        ha.queues[entity] = (item("Fernando", "Abba"), None)
    assert (await ask(ATTIC)).facts["title"] == TextFact(value="Fernando")


@pytest.mark.parametrize(
    ("where", "arguments", "text"),
    [
        (KITCHEN, {"title": "Abba", "plain": "yes"}, "play Abba"),
        (KITCHEN, {"title": "Abba", "plain": "yes"}, "could you play Abba"),
        (STUDY, {"title": "Abba", "plain": "yes", "room": "kitchen"}, "play Abba in the kitchen"),
        (STUDY, {"title": "Abba on the telly", "plain": "yes"}, "play Abba on the telly"),
        (STUDY, {"title": "the next song", "plain": "yes"}, "play the next song"),
        (STUDY, {"title": "it again", "plain": "yes"}, "play it again"),
        (STUDY, {"title": "the music", "plain": "yes"}, "play the music"),
        (STUDY, {"title": "me"}, "listen to me"),
        (STUDY, {"title": "a card game", "plain": "yes"}, "play a card game"),
        (KITCHEN, {"title": "The Game", "plain": "yes"}, "play The Game"),
        (STUDY, {}, "play"),
    ],
)
async def test_what_home_assistant_plays_itself(
    house: House, where: RequestContext, arguments: dict[str, str], text: str
) -> None:
    skill, ha = house
    context = where.model_copy(update={"text": text})
    assert (await skill.run("core.music.play", arguments, context)).key == DECLINED
    assert not ha.asked("play_media")


async def test_what_home_assistant_could_not_play_as_well(house: House) -> None:
    skill, ha = house
    ha.has = {"radio": ["BBC Radio 4"]}
    ha.library |= {
        "library://radio/BBC Radio 4": item("BBC Radio 4", kind="radio"),
        "playlist:jazz music": item("So What", "Miles Davis"),
    }

    async def play(title: str = "Arrival", text: str = "", **more: Any) -> str:
        context = KITCHEN.model_copy(update={"text": text or f"play {title}", **more})
        return (await skill.run("core.music.play", {"title": title, "plain": "yes"}, context)).key

    assert await play() == DECLINED
    assert await play("Radio 4") == "core.music.playing"
    assert await play("jazz music") == "core.music.playing"
    assert await play("Stand by Me") == "core.music.playing"
    assert await play(text="play Arrival, please") == "core.music.playing"  # part of the name
    assert await play(person=SAM) == "core.music.playing"  # as somebody
    ha.set(OVEN, "idle", shuffle=True)  # which it would leave on
    assert await play() == "core.music.playing"
    ha.set(OVEN, "idle", shuffle=False)
    assert await play() == DECLINED
    # Kept from its voice commands by the administrator, who let Seneschal have it.
    other = MusicHouse()
    other.library, other.hidden = ha.library, {OVEN}
    skill = await make(MusicSettings(), other)
    assert await play() == "core.music.playing"
    await skill.stop()


async def test_a_room_with_somebody_elses_player(house: House) -> None:
    skill, ha = house
    for _, _, handler in ha.followed:
        features = {"friendly_name": "Loft", "supported_features": SEARCHES}
        handler({"a": {"media_player.loft": {"s": "idle", "a": features}}})
    ROOMS["media_player.loft"] = "attic"
    try:
        arguments = {"title": "Arrival", "kind": "album"}
        assert (await skill.run("core.music.play", arguments, ATTIC)).key == DECLINED
        # Home Assistant knows no books.
        book = {"title": "Emma", "kind": "audiobook"}
        assert (await skill.run("core.music.play", book, ATTIC)).key == "core.ask.room"
    finally:
        del ROOMS["media_player.loft"]


async def test_the_name_asked_for_is_said_while_the_player_does_not_say(house: House) -> None:
    skill, ha = house
    ha.stuck = True
    ha.queues[SHELF] = (item("Same"), None)
    outcome = await skill.run("core.music.play", {"title": "Arrival", "kind": "album"}, STUDY)
    assert outcome.facts == said(title="Arrival", kind="album")


async def test_which_player(house: House) -> None:
    skill, ha = house

    async def on(title: str = "Arrival", where: RequestContext = STUDY, **more: str) -> Outcome:
        return await skill.run("core.music.play", {"title": title, "kind": "album", **more}, where)

    def player() -> object:
        return ha.asked("play_media")[-1]["on"]

    ha.set(DESK, "playing")
    await on()
    assert player() == DESK  # the one that plays, rather than the first
    outcome = await on(room="kitchen")
    assert (player(), outcome.facts["room"]) == (OVEN, RoomFact(area_id="kitchen", name="Kitchen"))
    assert "room" not in (await on(room="study")).facts
    outcome = await on("Arrival on the bookshelf speaker", NOWHERE)
    assert (player(), outcome.facts["speaker"]) == (SHELF, TextFact(value="Bookshelf"))
    await on("Arrival on the big speaker")  # an alias
    assert (player(), ha.asked("play_media")[-1]["media_id"]) == (SHELF, "Arrival")

    assert (await on(where=NOWHERE)).key == "core.ask.room"
    assert (await on(room="garage")).key == "core.room.unknown"
    outcome = await on(room="attic")
    assert (outcome.key, set(outcome.facts)) == ("core.music.no_player", {"room"})
    ha.set(OVEN, "unavailable")
    assert (await on(room="kitchen")).key == "core.music.no_player"
    assert (await on("Arrival on the oven")).key == "core.music.no_player"


async def test_the_players_the_administrator_chose(house: House) -> None:
    _, ha = house
    ha.set(SHELF, "playing")
    settings = MusicSettings(room_player={"study": DESK}, default_player=OVEN)
    skill = await make(settings, ha)
    await skill.run("core.music.play", {"title": "Arrival"}, STUDY)
    assert ha.asked("play_media")[-1]["on"] == DESK
    outcome = await skill.run("core.music.play", {"title": "Arrival"}, NOWHERE)
    assert ha.asked("play_media")[-1]["on"] == OVEN
    assert "room" in outcome.facts
    await skill.stop()


async def test_a_denied_player_is_not_used_or_named(house: House) -> None:
    skill, ha = house
    host = skill.host
    assert isinstance(host, FakeHost)
    host.denied = {SHELF, OVEN}
    await skill.run("core.music.play", {"title": "Arrival"}, STUDY)
    assert ha.asked("play_media")[-1]["on"] == DESK
    outcome = await skill.run("core.music.play", {"title": "Arrival on the bookshelf"}, STUDY)
    assert (outcome.key, outcome.facts) == ("core.music.no_player", {})
    assert [p.id for p in await skill.players()] == [DESK]
    host.denied.add(DESK)
    assert (
        await skill.run("core.music.play", {"title": "Arrival"}, STUDY)
    ).key == "core.music.no_player"
    assert "may control" in skill.health().reason


async def test_a_known_persons_own_music(house: House) -> None:
    skill, ha = house
    known = STUDY.model_copy(update={"person": SAM})
    await skill.run("core.music.play", {"title": "Arrival"}, known)
    assert ha.asked("play_media")[-1]["username"] == "sam"
    await skill.run("core.music.play", {"title": "Arrival"}, STUDY)
    assert "username" not in ha.asked("play_media")[-1]
    # One Music Assistant does not know still plays, and is on the Health page.
    gone = STUDY.model_copy(update={"person": SAM.model_copy(update={"id": "p2"})})
    assert (
        await skill.run("core.music.play", {"title": "Arrival"}, gone)
    ).key == "core.music.playing"
    assert "username" not in ha.asked("play_media")[-1]
    assert "gone" in skill.health().reason
    ha.users.add("gone")
    await skill.run("core.music.play", {"title": "Arrival"}, gone)
    assert skill.health().state == "ok"


async def test_carrying_on_with_a_book(house: House) -> None:
    skill, ha = house

    async def carry_on(**arguments: str) -> Outcome:
        context = STUDY.model_copy(update={"person": SAM})
        return await skill.run("core.music.carry_on", arguments, context)

    outcome = await carry_on(kind="audiobook")
    assert (outcome.key, outcome.facts) == ("core.music.nothing_to_carry_on", {})
    assert set((await carry_on(kind="podcast")).facts) == {"podcast"}
    assert set((await carry_on(kind="radio")).facts) == {"radio"}
    # The only book there is.
    ha.has["audiobook"] = ["Emma"]
    ha.library["library://audiobook/Emma"] = item("Emma", "Jane Austen", kind="audiobook")
    outcome = await carry_on()
    assert outcome.facts == said(title="Emma", artist="Jane Austen", kind="audiobook")
    assert (await carry_on(title="Emma")).key == "core.music.playing"
    outcome = await carry_on(title="Persuasion")
    assert (outcome.key, outcome.facts) == ("core.music.not_found", said(title="Persuasion"))
    assert (await carry_on(title="the music")).key == DECLINED
    assert (await carry_on(title="what you were saying")).key == DECLINED
    # A book may be called so, when it is said to be one.
    assert (await carry_on(title="It", kind="audiobook")).key == "core.music.not_found"


def plays(ha: MusicHouse, entity: str, kind: str, name: str, at: int) -> None:
    """A player plays something, as its state says it."""
    known: dict[str, object] = {"media_title": name, "media_artist": None, "media_album_name": None}
    if kind == "radio":
        known |= {"media_title": "Waterloo", "media_artist": "Abba", "media_album_name": name}
    if kind == "podcast_episode":
        known |= {"media_title": "Episode 1", "media_artist": name}
    ha.set(
        entity,
        "playing",
        media_content_id=f"library://{kind}/{name}",
        media_position_updated_at=f"2026-01-01T0{at}:00:00+00:00",
        **known,
    )


async def test_whose_book(house: House) -> None:
    skill, ha = house
    for book in ("Emma", "Persuasion", "Ulysses"):
        ha.library[book] = item(book, "Somebody", kind="audiobook")
        ha.library[f"library://audiobook/{book}"] = ha.library[book]
    ha.has["audiobook"] = ["Emma", "Persuasion"]
    alex, robin = (
        SAM.model_copy(update={"id": i, "name": n}) for i, n in (("p3", "Alex"), ("p4", "Robin"))
    )

    async def carry_on(person: PersonRef | None = None, **arguments: str) -> Outcome:
        context = STUDY.model_copy(update={"person": person})
        return await skill.run("core.music.carry_on", arguments, context)

    async def title(person: PersonRef | None = None) -> str:
        fact = (await carry_on(person)).facts["title"]
        assert isinstance(fact, TextFact)
        return fact.value

    # Nobody can tell which: the character asks, and names them while they are few.
    outcome = await carry_on(kind="audiobook")
    assert (outcome.key, outcome.continue_conversation) == ("core.music.which", True)
    assert outcome.facts == {"choices": ListFact(items=("Emma", "Persuasion"))}
    assert outcome.ask is not None
    assert (outcome.ask.argument, set(outcome.ask.choices)) == ("title", {"Emma", "Persuasion"})
    ha.has["audiobook"] = [f"Volume {n}" for n in range(5)]
    outcome = await carry_on()
    assert (outcome.key, outcome.facts) == ("core.music.which", {})
    # The last one that played anywhere, though music has taken its place.
    plays(ha, SHELF, "audiobook", "Emma", 1)
    plays(ha, OVEN, "audiobook", "Ulysses", 2)
    plays(ha, OVEN, "track", "Waterloo", 3)
    assert await title() == "Ulysses"
    assert ha.asked("play_media")[-1]["media_id"] == "library://audiobook/Ulysses"
    # A known person's is the last they asked for, and nobody else's.
    asked = {"title": "Persuasion", "kind": "audiobook"}
    await skill.run("core.music.play", asked, STUDY.model_copy(update={"person": SAM}))
    plays(ha, SHELF, "audiobook", "Persuasion", 4)
    plays(ha, SHELF, "audiobook", "Emma", 5)
    assert (await title(SAM), await title(alex)) == ("Persuasion", "Emma")
    assert (await carry_on(alex, title="Ulysses")).key == "core.music.playing"
    assert (await title(SAM), await title(robin)) == ("Persuasion", "Emma")


async def test_the_last_podcast_and_station(house: House) -> None:
    skill, ha = house
    for name in ("Example FM", "Other FM"):
        ha.library[f"library://radio/{name}"] = item(name, kind="radio")
    ha.has["radio"] = ["Example FM", "Other FM"]
    weekly = item("Episode 1", kind="podcast_episode")
    ha.library |= {"podcast:Example Weekly": weekly, "library://podcast/7": weekly}
    known, other = (
        STUDY.model_copy(update={"person": p})
        for p in (SAM, SAM.model_copy(update={"id": "p3", "name": "Alex"}))
    )

    async def carry_on(kind: str, context: RequestContext = STUDY) -> Outcome:
        return await skill.run("core.music.carry_on", {"kind": kind}, context)

    # Music Assistant knows which podcast was asked for last, but not which station.
    ha.last = [{"uri": "library://podcast/7", "name": "Example Weekly"}]
    outcome = await carry_on("podcast", known)
    assert outcome.facts == said(title="Example Weekly", kind="podcast", song="Episode 1")
    assert ha.asked("get_library")[-1] == {
        "on": None,
        "config_entry_id": "ma1",
        "media_type": "podcast",
        "order_by": "last_played_desc",
        "limit": 1,
        "username": "sam",
    }
    assert (await carry_on("radio")).key == "core.music.which"
    # The players say what was on.
    plays(ha, SHELF, "podcast_episode", "Example Weekly", 1)
    assert (await carry_on("podcast")).key == "core.music.playing"
    asked = ha.asked("play_media")[-1]
    assert (asked["media_id"], asked["media_type"]) == ("Example Weekly", "podcast")
    plays(ha, SHELF, "radio", "Other FM", 2)
    plays(ha, OVEN, "radio", "Example FM", 3)
    outcome = await carry_on("radio", known)
    assert outcome.facts == said(title="Example FM", kind="radio")
    # The radio is everybody's, and a podcast somebody else asked for is not mine.
    plays(ha, SHELF, "radio", "Other FM", 4)
    assert (await carry_on("radio", known)).facts["title"] == TextFact(value="Example FM")
    assert (await carry_on("radio", other)).facts["title"] == TextFact(value="Other FM")
    ha.last = []
    assert (await carry_on("podcast", known)).key == "core.music.playing"
    assert (await carry_on("podcast", other)).key == "core.music.nothing_to_carry_on"


async def test_adding_to_the_queue(house: House) -> None:
    skill, ha = house
    # With nothing playing, what is next is now.
    outcome = await skill.run("core.music.queue", {"title": "Emma", "when": "next"}, STUDY)
    assert outcome.key == "core.music.playing"
    ha.set(SHELF, "paused")
    outcome = await skill.run("core.music.queue", {"title": "Emma", "when": "next"}, STUDY)
    assert (outcome.key, outcome.facts) == ("core.music.queued", said(title="Emma", next="yes"))
    assert ha.asked("play_media")[-1]["enqueue"] == "next"
    outcome = await skill.run("core.music.queue", {"title": "Emma", "when": "add"}, STUDY)
    assert outcome.facts == said(title="Emma")
    assert ha.asked("play_media")[-1]["enqueue"] == "add"
    outcome = await skill.run("core.music.queue", {"title": "Nothing", "when": "add"}, STUDY)
    assert outcome.key == "core.music.not_found"
    asked = {"title": "Nothing", "when": "add", "mine": "my"}
    outcome = await skill.run("core.music.queue", asked, STUDY)
    assert outcome.facts == said(title="my Nothing")
    outcome = await skill.run("core.music.queue", {"title": "this", "when": "add"}, STUDY)
    assert outcome.key == DECLINED


async def test_moving_the_music(house: House) -> None:
    skill, ha = house

    async def move(**arguments: str) -> Outcome:
        return await skill.run("core.music.move", arguments, STUDY)

    assert (await move(room="kitchen")).key == "core.music.nothing_playing"
    ha.set(SHELF, "playing", media_title="Waterloo", media_artist="Abba")
    outcome = await move(room="kitchen")
    assert (outcome.key, set(outcome.facts)) == ("core.music.moved", {"room"})
    assert ha.asked("transfer_queue") == [{"on": OVEN, "source_player": SHELF}]
    outcome = await move(speaker="desk speaker")
    assert outcome.facts == said(speaker="Desk speaker")
    assert (await move(speaker="the moon")).key == DECLINED
    ha.set(SHELF, "idle")
    ha.set(OVEN, "playing", media_title="Waterloo")
    assert (await move(room="study", **{"from": "kitchen"})).facts == {}
    assert ha.asked("transfer_queue")[-1] == {"on": SHELF, "source_player": OVEN}
    assert (await move(room="kitchen")).key == "core.music.moved"  # it is there already
    assert len(ha.asked("transfer_queue")) == 3


async def test_stopping_later(house: House) -> None:
    skill, ha = house
    ha.set(OVEN, "playing", media_title="Emma")  # the only one that plays

    async def stop(**arguments: object) -> Outcome:
        return await skill.run("core.music.stop_later", arguments, STUDY)

    outcome = await stop(hours=1, minutes=30.0)
    assert set(outcome.facts) == {"duration", "room"}
    assert ha.asked("set_sleep_timer")[-1] == {"on": OVEN, "duration": {"seconds": 5400}}
    assert "chapter" not in (await stop(after="end_of_item")).facts
    assert ha.asked("set_sleep_timer")[-1] == {"on": OVEN, "mode": "end_of_item"}
    assert "chapter" in (await stop(after="end_of_chapter")).facts
    assert (await stop(minutes=0)).key == DECLINED
    assert (await skill.run("core.music.keep_playing", {}, STUDY)).key == "core.music.kept_playing"
    assert ha.asked("clear_sleep_timer") == [{"on": OVEN}]


async def test_a_favourite(house: House) -> None:
    skill, ha = house
    ha.set(SHELF, "playing")
    ha.queues[SHELF] = (item("Waterloo", "Abba"), None)
    outcome = await skill.run("core.music.favourite", {}, STUDY)
    assert (outcome.key, outcome.facts) == (
        "core.music.favourite",
        said(title="Waterloo", artist="Abba"),
    )
    assert ha.asked("press") == [{"on": "button.shelf_favourite"}]
    ha.set(SHELF, "idle")
    ha.set(DESK, "playing", media_title="Waterloo")
    assert (
        await skill.run("core.music.favourite", {}, STUDY)
    ).key == "core.music.failed"  # no button


async def test_what_is_playing(house: House) -> None:
    skill, ha = house

    async def ask(where: RequestContext = STUDY, **arguments: str) -> Outcome:
        return await skill.run("core.music.now_playing", arguments, where)

    assert (await ask()).key == "core.music.nothing_playing"
    ha.set(OVEN, "playing")
    ha.queues[OVEN] = (item("Waterloo", "Abba"), item("Fernando", "Abba"))
    outcome = await ask()  # nothing here, so the one other room
    assert outcome.facts["title"] == TextFact(value="Waterloo")
    assert outcome.facts["room"] == RoomFact(area_id="kitchen", name="Kitchen")
    assert (await ask(next="yes")).facts["next"] == TextFact(value="Fernando")
    outcome = await ask(room="attic")
    assert outcome.key == "core.music.nothing_playing"
    assert outcome.facts == {"room": room("attic", "Attic"), "rooms": ListFact(items=("Kitchen",))}
    ha.set(SHELF, "playing")  # it says nothing of what it plays: the kitchen does
    assert (await ask()).facts["title"] == TextFact(value="Waterloo")
    ha.queues[SHELF] = (item("Fernando", "Abba", "Arrival"), None)
    assert (await ask(next="yes")).facts == said(title="Fernando", artist="Abba", last="yes")
    assert (await ask(album="yes")).facts["album"] == TextFact(value="Arrival")
    # Two rooms play, and it was asked from neither.
    outcome = await ask(NOWHERE)
    assert outcome.key == "core.music.nothing_playing"
    assert outcome.facts == {"rooms": ListFact(items=("Study", "Kitchen"))}
    ha.fail = HomeAssistantError("home_assistant_error", "no queue", "no_active_queue")
    assert (await ask()).key == "core.music.nothing_playing"


async def test_what_only_the_player_says(house: House) -> None:
    skill, ha = house

    async def ask(kind: str, name: str, **state: str) -> object:
        ha.queues[SHELF] = (item(name, kind=kind), None)
        for gone in ("media_title", "media_artist", "media_album_name"):
            state.setdefault(gone, "")
        ha.set(SHELF, "playing", **state)
        return (await skill.run("core.music.now_playing", {}, STUDY)).facts

    song = {"media_title": "Waterloo", "media_artist": "Abba"}
    assert await ask("radio", "Example FM", **song) == said(
        title="Waterloo", artist="Abba", station="Example FM"
    )
    assert await ask("radio", "Example FM", media_title="Example FM") == said(title="Example FM")
    assert await ask(
        "podcast_episode", "Episode 1", media_title="Episode 1", media_artist="Example Weekly"
    ) == said(title="Episode 1", podcast="Example Weekly")
    assert await ask("audiobook", "Emma", media_title="Emma", media_artist="Jane Austen") == said(
        title="Emma", artist="Jane Austen"
    )
    ha.queues[SHELF] = (None, None)  # played by something else, such as a phone
    ha.set(SHELF, "playing", **song)
    outcome = await skill.run("core.music.now_playing", {}, STUDY)
    assert outcome.facts == said(title="Waterloo", artist="Abba")


def test_names_that_are_one() -> None:
    assert same("dont stop", "Don't Stop")
    assert same("Beyonce", "Beyonc\u00e9")
    assert not same("", "")
    assert not same("Waterloo", None)
    assert alike("Beatles", "The Beatles")
    assert alike("beatles", "Beatles")
    assert not alike("Queen", "Queen Latifah")
    assert not alike("The The", "Abba")


async def test_music_assistant_failing_or_slow(house: House) -> None:
    skill, ha = house
    play = {"title": "Arrival", "kind": "album"}
    ha.fail = HomeAssistantError("home_assistant_error", "The server is on fire")
    assert (await skill.run("core.music.play", play, STUDY)).key == "core.music.failed"
    ha.fail = HomeAssistantUnavailable("no answer to call_service within 10 s")
    assert (await skill.run("core.music.play", play, STUDY)).key == "core.music.failed"
    ha.connected = False
    assert (await skill.run("core.music.play", play, STUDY)).key == "core.ha.unavailable"
    assert skill.health().state == "down"


async def test_home_assistant_without_music_assistant() -> None:
    ha = MusicHouse()
    ha.installed = False
    skill = await make(MusicSettings(), ha)
    assert (await skill.run("core.music.play", {"title": "x"}, STUDY)).key == "core.music.no_player"
    assert (await skill.run("core.music.now_playing", {}, STUDY)).key == "core.music.no_player"
    assert "no Music Assistant" in skill.health().reason
    await skill.stop()
    assert ha.followed == []


# What is understood.


@pytest.fixture(scope="module")
def recognizer() -> TemplateIntents:
    intents = TemplateIntents(FakeHost(), IntentTemplatesSettings())
    path = resources.files("seneschal.modules.skill_music_assistant") / "sentences" / "en.json"
    rooms = {"values": [{"in": n, "out": n} for n in ("kitchen", "study")]}
    floors = {"values": [{"in": "ground floor", "out": "ground"}]}
    sources = {
        "music": {"en": path.read_text(encoding="utf-8")},
        "core": {"en": json.dumps({"lists": {"area": rooms, "floor": floors}})},
    }
    tools = {t.id: t for t in MusicSkill.manifest().tools}
    assert intents.load_sentences(sources, tools) == ()
    return intents


@pytest.mark.parametrize(
    ("text", "tool", "arguments"),
    [
        ("play the album Arrival", "play", {"kind": "album", "title": "Arrival"}),
        (
            "play the playlist Sunday in the kitchen",
            "play",
            {"kind": "playlist", "title": "Sunday", "room": "kitchen"},
        ),
        ("play my Sunday playlist", "play", {"kind": "playlist", "title": "Sunday"}),
        ("play something like Abba", "play", {"similar": "yes", "title": "Abba"}),
        ("play the radio station Example FM", "play", {"kind": "radio", "title": "Example FM"}),
        ("can you play the audiobook Emma", "play", {"kind": "audiobook", "title": "Emma"}),
        ("play the podcast Example Weekly", "play", {"kind": "podcast", "title": "Example Weekly"}),
        (
            "play the latest episode of Example Weekly",
            "play",
            {"latest": "yes", "title": "Example Weekly"},
        ),
        (
            "shuffle the album Arrival",
            "play",
            {"shuffle": "yes", "kind": "album", "title": "Arrival"},
        ),
        ("shuffle songs by Abba", "play", {"shuffle": "yes", "kind": "artist", "title": "Abba"}),
        (
            "play the album Arrival on the bookshelf speaker",
            "play",
            {"kind": "album", "title": "Arrival on the bookshelf speaker"},
        ),
        ("carry on with my book", "carry_on", {"kind": "audiobook"}),
        ("carry on with my podcast", "carry_on", {"kind": "podcast"}),
        ("carry on with Emma", "carry_on", {"title": "Emma"}),
        ("continue my audiobook in the study", "carry_on", {"kind": "audiobook", "room": "study"}),
        ("play Waterloo next", "queue", {"title": "Waterloo", "when": "next"}),
        ("add Arrival to the queue", "queue", {"title": "Arrival", "when": "add"}),
        (
            "add the album Arrival to the queue",
            "queue",
            {"title": "Arrival", "kind": "album", "when": "add"},
        ),
        ("queue up Waterloo", "queue", {"title": "Waterloo", "when": "add"}),
        (
            "play the Sunday playlist next",
            "queue",
            {"title": "Sunday", "kind": "playlist", "when": "next"},
        ),
        (
            "add some songs by Abba to the queue in the kitchen",
            "queue",
            {"title": "Abba", "kind": "artist", "when": "add", "room": "kitchen"},
        ),
        ("put Waterloo on next", "queue", {"title": "Waterloo", "when": "next"}),
        ("move the music to the study", "move", {"room": "study"}),
        (
            "move the music from the kitchen to the study",
            "move",
            {"from": "kitchen", "room": "study"},
        ),
        ("send the music to the bookshelf speaker", "move", {"speaker": "bookshelf speaker"}),
        ("stop the music in half an hour", "stop_later", {"minutes": 30}),
        ("stop playing in 20 minutes", "stop_later", {"minutes": 20}),
        (
            "in an hour and a half stop the music",
            "stop_later",
            {"hours": 1, "minutes": 30},
        ),
        ("set a sleep timer for 45 minutes", "stop_later", {"minutes": 45}),
        ("stop after this song", "stop_later", {"after": "end_of_item"}),
        ("stop the book at the end of the chapter", "stop_later", {"after": "end_of_chapter"}),
        ("keep the music playing", "keep_playing", {}),
        ("cancel the sleep timer", "keep_playing", {}),
        ("add this song to my favourites", "favourite", {}),
        ("I love this song", "favourite", {}),
        ("what's playing?", "now_playing", {}),
        ("What's playing in the kitchen?", "now_playing", {"room": "kitchen"}),
        ("what song is this", "now_playing", {}),
        ("who sings this", "now_playing", {}),
        ("what's on next?", "now_playing", {"next": "yes"}),
        # A name alone, which may be Home Assistant's to play.
        ("play Abba", "play", {"title": "Abba", "plain": "yes"}),
        ("play Abba in the kitchen", "play", {"title": "Abba", "plain": "yes", "room": "kitchen"}),
        ("I'd like to listen to Abba", "play", {"title": "Abba"}),
        ("let's hear Abba", "play", {"title": "Abba"}),
        ("put on Abba", "play", {"title": "Abba"}),
        ("put Abba on in the study", "play", {"title": "Abba", "room": "study"}),
        ("play some Abba", "play", {"title": "Abba", "some": "yes"}),
        ("put some Abba on", "play", {"title": "Abba", "some": "yes"}),
        ("play some music for dinner", "play", {"title": "dinner", "some": "yes"}),
        ("play my Sunday", "play", {"title": "Sunday", "mine": "my"}),
        ("play Sunday playlist", "play", {"kind": "playlist", "title": "Sunday"}),
        ("play a playlist called Sunday", "play", {"kind": "playlist", "title": "Sunday"}),
        ("play a song by Abba", "play", {"kind": "artist", "title": "Abba"}),
        ("play the next episode of Emma", "play", {"kind": "podcast", "title": "Emma"}),
        (
            "play the latest Example Weekly podcast",
            "play",
            {"latest": "yes", "title": "Example Weekly"},
        ),
        # No name at all.
        ("play some music", "play", {"kind": "music"}),
        ("music, please", "play", {"kind": "music"}),
        ("can we have some music", "play", {"kind": "music"}),
        ("put some music on in the kitchen", "play", {"kind": "music", "room": "kitchen"}),
        ("shuffle my music", "play", {"kind": "music", "shuffle": "yes"}),
        ("play my favourite songs", "play", {"kind": "favourites"}),
        ("play songs I like", "play", {"kind": "favourites"}),
        ("play the radio", "carry_on", {"kind": "radio"}),
        ("put the radio on", "carry_on", {"kind": "radio"}),
        ("play my book", "carry_on", {"kind": "audiobook"}),
        ("read me my book", "carry_on", {"kind": "audiobook"}),
        ("read the book Emma", "carry_on", {"kind": "audiobook", "title": "Emma"}),
        # In another order, or again.
        ("shuffle Abba", "play", {"title": "Abba", "shuffle": "yes"}),
        (
            "play my Sunday playlist on shuffle",
            "play",
            {"kind": "playlist", "title": "Sunday", "shuffle": "yes"},
        ),
        ("start this song again", "play", {"again": "yes"}),
        ("play it from the beginning", "play", {"again": "yes"}),
        ("restart the song", "play", {"again": "yes"}),
        # More of what plays.
        ("play more like this", "play", {"title": "this", "similar": "yes"}),
        ("play similar music", "play", {"similar": "yes"}),
        ("play something by this artist", "play", {"kind": "artist", "title": "this artist"}),
        ("play the rest of this album", "play", {"kind": "album", "title": "this"}),
        # In more places than one.
        (
            "play Abba everywhere",
            "play",
            {"title": "Abba", "plain": "yes", "everywhere": "everywhere"},
        ),
        (
            "play some music in the whole house",
            "play",
            {"kind": "music", "everywhere": "in the whole house"},
        ),
        ("play some music upstairs", "play", {"kind": "music", "storey": "upstairs"}),
        ("play some music on the ground floor", "play", {"kind": "music", "floor": "ground"}),
        ("move the music upstairs", "move", {"storey": "upstairs"}),
        ("play this everywhere", "move", {"everywhere": "everywhere"}),
        ("play it in the study instead", "move", {"room": "study"}),
        ("bring the music here", "move", {}),
        ("what's playing upstairs", "now_playing", {"storey": "upstairs"}),
        ("add some Abba to the queue", "queue", {"title": "Abba", "some": "yes", "when": "add"}),
        ("set a 30 minute sleep timer", "stop_later", {"minutes": 30}),
        ("stop when this episode is over", "stop_later", {"after": "end_of_item"}),
        ("this is one of my favourites", "favourite", {}),
        ("what album is this", "now_playing", {"album": "yes"}),
        ("which album is this song from", "now_playing", {"album": "yes"}),
        ("who's this by", "now_playing", {}),
    ],
)
def test_what_is_understood(
    recognizer: TemplateIntents, text: str, tool: str, arguments: dict[str, object]
) -> None:
    match, *_ = recognizer.recognize(text, STUDY)
    assert (match.tool_id, dict(match.arguments)) == (f"core.music.{tool}", arguments)


@pytest.mark.parametrize(
    "text",
    [
        "pause the music",
        "stop the music",
        "stop",
        "next song",
        "turn the volume up",
        "who is this",
        "what's next",
        "add milk to the shopping list",
        "put milk on the shopping list",
        # A plug or a lamp, as far as anyone can tell.
        "turn on the radio",
        "put the lights on",
        "put the kettle on",
        "turn it off in ten minutes",
        # What it would need Home Assistant's own actions for.
        "shuffle",
        "shuffle the queue",
        "repeat this song",
    ],
)
def test_what_is_left_to_home_assistant(recognizer: TemplateIntents, text: str) -> None:
    assert not recognizer.recognize(text, STUDY)


async def test_it_is_off_until_switched_on(api: Api) -> None:
    async def module() -> dict[str, Any]:
        _, found = await api.call("GET", "/api/admin/modules")
        return next(m for m in found if m["id"] == "core.skill.music_assistant")

    assert not (await module())["enabled"]
    assert "core.music.play" not in api.core.modules.tools()
    assert "core.skill.music_assistant" not in api.core.modules.health()
    status, error = await api.call("GET", "/api/admin/music/players")
    assert (status, error["error"]["code"]) == (409, "music_off")

    path = "/api/admin/modules/core.skill.music_assistant/enabled"
    api.ha.handlers["config/entity_registry/list_for_display"] = lambda _m: {
        "entities": [{"ei": SHELF, "di": "d", "pl": "music_assistant"}]
    }
    api.ha.handlers["config/entity_registry/get_entries"] = lambda _m: {
        SHELF: {"original_name": "Bookshelf"}
    }
    assert (await api.call("PUT", path, {"enabled": True}))[0] == 200
    assert (await module())["enabled"]
    status, players = await api.call("GET", "/api/admin/music/players")
    assert (status, [p["name"] for p in players]) == (200, ["Bookshelf"])
    # The choice is kept for the next start.
    api.core.modules.disabled = frozenset()
    await api.core.modules.start_all()
    assert api.core.modules.enabled("core.skill.music_assistant")
    # With the module that keeps the list of what may be controlled off, nothing may be.
    assert api.core.modules.may_control(SHELF)
    assert not api.core.modules.may_control("lock.front_door")
    await api.core.modules.set_enabled("core.skill.homeassistant", False, "test")
    assert not api.core.modules.may_control(SHELF)
    assert (await api.call("PUT", path, {"enabled": False}))[0] == 200
    assert not (await module())["enabled"]
    api.ha.handlers.pop("config/entity_registry/list_for_display")
    assert (await api.call("PUT", path, {"enabled": True}))[0] == 200
    assert (await api.call("GET", "/api/admin/music/players"))[0] == 502


async def test_its_sentences_beside_every_other_skills(api: Api) -> None:
    await api.core.modules.set_enabled("core.skill.music_assistant", True, "test")
    recognizer = api.core.modules.instance("core.intent.templates")
    assert isinstance(recognizer, TemplateIntents)

    def tool(text: str) -> str | None:
        return next((m.tool_id for m in recognizer.recognize(text, STUDY)), None)

    # "Sleep" is no name for a timer.
    assert tool("set a sleep timer for 45 minutes") == "core.music.stop_later"
    assert tool("set a pasta timer for 45 minutes") == "core.timers.start"
    assert tool("stop the music in ten minutes") == "core.music.stop_later"
    assert tool("cancel the sleep timer") == "core.music.keep_playing"
    assert tool("I love this song") == "core.music.favourite"
    assert tool("what's playing") == "core.music.now_playing"
    assert tool("play a game") == "core.music.play"  # which declines it


async def test_a_whole_conversation(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    """Beside every other skill, and Home Assistant's own commands."""
    monkeypatch.setattr(finding, "ASK_S", 0.001)
    monkeypatch.setattr(finding, "SETTLE_S", 0.003)
    ha = api.ha
    attributes = {"friendly_name": "Oven", "supported_features": SEARCHES}
    ha.first_events["subscribe_entities"] = lambda _m: {"a": {OVEN: {"s": "idle", "a": attributes}}}
    speaker = {"ei": OVEN, "di": "d", "ai": "kitchen", "pl": "music_assistant"}
    ha.handlers |= {
        "config/area_registry/list": lambda _m: [{"area_id": "kitchen", "name": "Kitchen"}],
        "config/floor_registry/list": lambda _m: [],
        "config/device_registry/list": lambda _m: [],
        "config/entity_registry/list_for_display": lambda _m: {"entities": [speaker]},
        "config/entity_registry/get_entries": lambda _m: {OVEN: {"config_entry_id": "ma1"}},
    }
    played: list[str] = []
    delegated: list[Any] = []
    books = ["Emma"]

    def act(message: Any) -> object:
        if message["service"] == "play_media":
            played.append(message["service_data"]["media_id"])
        items = [{"uri": f"library://audiobook/{b}", "name": b} for b in books]
        return {"response": {"items": items} if message["service"] == "get_library" else {}}

    def process(message: Any) -> object:
        delegated.append(message["text"])
        speech = {"plain": {"speech": "Playing."}}
        return {"response": {"response_type": "action_done", "speech": speech}}

    ha.handlers |= {"call_service": act, "conversation/process": process}
    assert await api.core.rooms.refresh()
    await api.core.modules.set_enabled("core.skill.music_assistant", True, "test")

    async def say(text: str) -> str:
        reply = await api.core.conversation.handle(
            api.core.known["isabeau"],
            text,
            language="en",
            conversation_id="c",
            device_id=None,
            satellite_id=None,
        )
        return reply.outcome_key

    assert (await say("play Abba in the kitchen")).startswith("core.ha.done")
    assert (delegated, played) == (["play Abba in the kitchen"], [])
    # "Carry on with my book" is a display's first, and there is none.
    assert await say("carry on with my book in the kitchen") == "core.music.playing"
    assert await say("play some music in the kitchen") == "core.music.playing.music"
    assert await say("play Abba in the kitchen, please") == "core.music.playing"
    assert played == ["library://audiobook/Emma", "builtin://playlist/infinite_mix", "Abba"]
    assert len(delegated) == 1
    books.append("Persuasion")
    assert await say("carry on with my book in the kitchen") == "core.music.which"
    assert await say("Persuasion") == "core.music.playing"
    assert played[-1] == "Persuasion"
    # What means what already plays is Home Assistant's, in words that it knows.
    assert (await say("play the next song")).startswith("core.ha.done")
    assert delegated[1:] == ["next track"]
