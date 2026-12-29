"""`core.skill.music_assistant`: the music requests Home Assistant's own commands do not cover, on
Music Assistant's players (design 9.3, docs/modules/skill-music-assistant.md).

Everything goes through Home Assistant's Music Assistant integration, which finds things by their
names. What was found is read from the player afterwards, so that the reply can name it.
A known person's requests are made as their Music Assistant user. That decides whose playlists,
history and place in a book are used, and nothing else (ADR-006).
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, replace
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field
from whenever import TimeDelta

from seneschal.api import (
    DECLINED,
    MODULE_API_VERSION,
    Ask,
    DurationFact,
    Fact,
    FactSpec,
    HaAccess,
    Health,
    HomeAssistantError,
    HomeAssistantUnavailable,
    ListFact,
    Manifest,
    Module,
    ModuleHost,
    Outcome,
    OutcomeSpec,
    PlayerRef,
    RequestContext,
    RoomFact,
    TextFact,
    ToolSpec,
    without_politeness,
)
from seneschal.modules.skill_music_assistant.finding import (
    Asked,
    Finder,
    Found,
    Said,
    To,
    Way,
    is_a_name,
    named,
)
from seneschal.modules.skill_music_assistant.players import (
    Heard,
    Player,
    Players,
    Song,
    same,
    text,
    words,
)

#: How often the players are looked for, for the Health page, and how soon again while Home
#: Assistant is away.
CHECK_S = 900.0
CHECK_AGAIN_S = 10.0
MAX_S = 24 * 3600
#: How many "which one?" is about, and how many of them it names.
MOST_CHOICES = 500
FEW_CHOICES = 4

#: Music Assistant's own playlists, by what asks for them. The first that it has is played.
_OWN = {
    "music": ("builtin://playlist/infinite_mix", "builtin://playlist/random_tracks"),
    "favourites": ("builtin://playlist/all_favorite_tracks",),
}
#: Kinds that Home Assistant's own "play" knows.
_ITS_KINDS = frozenset({None, "album", "artist", "playlist", "track"})

#: Where: a room, a floor, or the word for one, such as "upstairs".
_IN: dict[str, object] = dict.fromkeys(("room", "floor", "storey"), "string?")
_ANYWHERE: dict[str, object] = {**_IN, "everywhere": "string?"}

#: What "play" may be said of instead of a name: "the next song", "it again", "more like this
#: one", "this artist".
_POINTING = frozenset(
    {"another", "different", "last", "next", "previous"}
    | {"it", "that", "these", "this", "those"}
    | {"her", "him", "me", "them", "they", "us"}
)
_THINGS = frozenset(
    {"album", "music", "one", "playlist", "song", "songs", "track", "tracks", "tune"}
    | {"audiobook", "book", "channel", "chapter", "episode", "podcast", "radio", "station"}
    | {"clip", "film", "movie", "program", "programme", "show", "video"}
)
_MAKERS = frozenset({"artist", "band", "group", "singer"})
_LITTLE = frozenset({"a", "again", "my", "now", "the"})
#: What "carry on with" means when it is not a book or podcast.
_NOT_A_BOOK = re.compile(
    r"^((the|my|that|this) )?(music|songs?|tracks?|album|playlist|radio|timers?|film|movie|show|"
    r"it|that|this|what .*)$",
    re.IGNORECASE,
)
#: No music, but one of the things people play.
_A_GAME = re.compile(r"^(?:a|an|another) (?:\w+ )?game\b", re.IGNORECASE)
#: Whose, and not what: "the album by Abba".
_BY_WHOM = re.compile(r"^by\s+", re.IGNORECASE)
#: A name that cannot end here: "Here, There and" before "everywhere".
_UNFINISHED = re.compile(r"\b(?:and|are|be|is|or|was|were)$", re.IGNORECASE)
YES = TextFact(value="yes")


class MusicSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    room_player: dict[str, Annotated[str, Field(pattern=r"^media_player\.[a-z0-9_]+$")]] = Field(
        default_factory=dict[str, str],
        max_length=200,
        title="Players by room",
        description="By area ID, the player to use there. Otherwise the one playing, else the "
        "first by name.",
    )
    default_player: str | None = Field(
        default=None,
        pattern=r"^media_player\.[a-z0-9_]+$",
        title="Default player",
        description="Used when the request names no room or speaker and its own room has none.",
    )
    listeners: dict[str, Annotated[str, Field(min_length=1, max_length=200)]] = Field(
        default_factory=dict[str, str],
        max_length=200,
        title="Music Assistant users",
        description="By person ID, the name of their user in Music Assistant.",
    )


class _NoPlayer(Exception):
    """No player to use, with the reply that says so."""

    def __init__(self, outcome: Outcome) -> None:
        super().__init__(outcome.key)
        self.outcome = outcome


@dataclass(frozen=True)
class _Place:
    """Where a request says: a room, a floor, or a group's name."""

    name: str
    area_ids: tuple[str, ...]
    floor: bool = False

    def fact(self) -> RoomFact:
        """A floor is named as a room is, but is none."""
        return RoomFact(area_id="" if self.floor else self.area_ids[0], name=self.name)


@dataclass(frozen=True)
class _Playing:
    """What a player plays, and the facts that say where when it is not simply here."""

    player: Player
    where: dict[str, Fact]
    now: Song
    following: Song | None
    favourite: str | None


class MusicSkill(Module[MusicSettings]):
    settings_model = MusicSettings

    def __init__(self, host: ModuleHost, settings: MusicSettings) -> None:
        super().__init__(host, settings)
        self._players = Players(host)
        self._finder = Finder(host, self._players, settings.listeners)
        #: By person and kind, the book, podcast or station they last asked for. Only in memory.
        self._theirs: dict[tuple[str, str], str] = {}
        self._watching: asyncio.Task[None] | None = None
        self._problem = ""

    @classmethod
    def manifest(cls) -> Manifest:
        title = FactSpec(type="text", example=TextFact(value="Arrival"), description="Its name")
        artist = FactSpec(
            type="text",
            optional=True,
            example=TextFact(value="Abba"),
            description="The artist, author or station's song",
        )
        where = {
            "room": FactSpec(
                type="room", optional=True, description="The room, when it is not this one"
            ),
            "speaker": FactSpec(
                type="text",
                optional=True,
                example=TextFact(value="Bookshelf speaker"),
                description="The speaker, when it was named",
            ),
        }
        flag = FactSpec(type="text", optional=True, example=YES)

        def there(when: str) -> FactSpec:
            return flag.model_copy(update={"description": f"There {when}"})

        first = FactSpec(
            type="text", optional=True, example=TextFact(value="Waterloo"), description="Its first"
        )
        player = (
            "core.ask.room",
            "core.room.unknown",
            "core.music.no_player",
            "core.music.no_player.together",
            "core.music.failed",
        )
        return Manifest(
            id="core.skill.music_assistant",
            version="0.1.0",
            api=MODULE_API_VERSION,
            kinds=("skill",),
            off_by_default=True,
            tools=(
                ToolSpec(
                    id="core.music.play",
                    arguments={
                        "title": "string?",
                        "kind": "string?",
                        **_ANYWHERE,
                        "shuffle": "string?",
                        "similar": "string?",
                        "latest": "string?",
                        "some": "string?",
                        "mine": "string?",
                        "plain": "string?",
                        "again": "string?",
                    },
                    outcomes=(
                        "core.music.playing",
                        *(f"core.music.playing.{kind}" for kind in _OWN),
                        "core.music.not_found",
                        *(f"core.music.not_found.{kind}" for kind in _OWN),
                        *player,
                    ),
                    description="Play an artist, album, song, playlist, station, book or podcast, "
                    "similar music, the favourites or just some music",
                ),
                ToolSpec(
                    id="core.music.carry_on",
                    arguments={
                        "title": "string?",
                        "kind": "string?",
                        **_ANYWHERE,
                    },
                    outcomes=(
                        "core.music.playing",
                        "core.music.which",
                        "core.music.nothing_to_carry_on",
                        "core.music.not_found",
                        *player,
                    ),
                    description="Carry on with a book or podcast from where it was left, or with "
                    "the last station",
                ),
                ToolSpec(
                    id="core.music.queue",
                    arguments={
                        "title": "string",
                        "when": "string",
                        "kind": "string?",
                        "some": "string?",
                        "mine": "string?",
                        **_ANYWHERE,
                    },
                    outcomes=(
                        "core.music.queued",
                        "core.music.playing",
                        "core.music.not_found",
                        *player,
                    ),
                    description="Add something after the current song, or at the end",
                ),
                ToolSpec(
                    id="core.music.move",
                    arguments={
                        **_ANYWHERE,
                        "speaker": "string?",
                        "from": "string?",
                    },
                    outcomes=("core.music.moved", "core.music.nothing_playing", *player),
                    description="Move what is playing to another room",
                ),
                ToolSpec(
                    id="core.music.stop_later",
                    arguments={
                        "hours": "number?",
                        "minutes": "number?",
                        "seconds": "number?",
                        "after": "string?",
                        **_IN,
                    },
                    outcomes=("core.music.stopping_later", "core.music.nothing_playing", *player),
                    description="Stop the music after a time, or after this song",
                ),
                ToolSpec(
                    id="core.music.keep_playing",
                    arguments=_IN,
                    outcomes=("core.music.kept_playing", "core.music.nothing_playing", *player),
                    description="Do not stop the music after all",
                ),
                ToolSpec(
                    id="core.music.favourite",
                    arguments=_IN,
                    outcomes=("core.music.favourite", "core.music.nothing_playing", *player),
                    description="Make what is playing a favourite",
                ),
                ToolSpec(
                    id="core.music.now_playing",
                    arguments={"next": "string?", "album": "string?", **_IN},
                    outcomes=(
                        "core.music.now_playing",
                        "core.music.nothing_playing",
                        "core.music.no_player",
                    ),
                    description="Say what is playing, or what follows",
                    read_only=True,
                ),
            ),
            outcomes=(
                OutcomeSpec(
                    key="core.music.playing",
                    description="Something was found and plays",
                    facts={
                        "title": title,
                        "artist": artist,
                        "kind": FactSpec(
                            type="text",
                            optional=True,
                            example=TextFact(value="album"),
                            description="album, artist, track, playlist, radio, audiobook or "
                            "podcast",
                        ),
                        "song": FactSpec(
                            type="text",
                            optional=True,
                            example=TextFact(value="Waterloo"),
                            description="The first song of a playlist or artist, or the episode",
                        ),
                        "shuffled": there("when it was shuffled"),
                        "similar": there("when similar music follows"),
                        **where,
                    },
                ),
                OutcomeSpec(
                    key="core.music.playing.music",
                    description="Music plays, a mix of the library, when nothing was named",
                    facts={"title": title, "song": first, **where},
                ),
                OutcomeSpec(
                    key="core.music.playing.favourites",
                    description="The favourites play, in a random order",
                    facts={"title": title, "song": first, **where},
                ),
                OutcomeSpec(
                    key="core.music.queued",
                    description="Something was added to what is playing",
                    facts={
                        "title": title,
                        "artist": artist,
                        "next": there("when it is next; missing when it is last"),
                        **where,
                    },
                ),
                OutcomeSpec(
                    key="core.music.moved",
                    description="The music moved to another room",
                    facts=where,
                ),
                OutcomeSpec(
                    key="core.music.stopping_later",
                    description="The music will stop by itself",
                    facts={
                        "duration": FactSpec(
                            type="duration", optional=True, description="After how long"
                        ),
                        "chapter": there("when it stops after this chapter, not this song"),
                        **where,
                    },
                ),
                OutcomeSpec(
                    key="core.music.kept_playing",
                    description="It will not stop by itself",
                    facts=where,
                ),
                OutcomeSpec(
                    key="core.music.favourite",
                    description="What is playing became a favourite",
                    facts={
                        "title": title.model_copy(update={"optional": True}),
                        "artist": artist,
                    },
                ),
                OutcomeSpec(
                    key="core.music.which",
                    description="Asks which book to carry on with, or which station to play",
                    facts={
                        "choices": FactSpec(
                            type="list",
                            optional=True,
                            example=ListFact(items=("Emma", "Persuasion")),
                            description="What there is, when it is little",
                        ),
                    },
                ),
                OutcomeSpec(
                    key="core.music.nothing_to_carry_on",
                    description="There is no such book, podcast or station to carry on with",
                    facts={
                        "podcast": there("when a podcast was asked for, not a book"),
                        "radio": there("when a station was asked for, not a book"),
                    },
                ),
                OutcomeSpec(
                    key="core.music.now_playing",
                    description="What is playing; or what follows it, when that was asked",
                    facts={
                        "title": title,
                        "artist": artist,
                        "podcast": FactSpec(
                            type="text",
                            optional=True,
                            example=TextFact(value="Example Weekly"),
                            description="The podcast it is an episode of",
                        ),
                        "station": FactSpec(
                            type="text",
                            optional=True,
                            example=TextFact(value="Example FM"),
                            description="The station it is on",
                        ),
                        "album": FactSpec(
                            type="text",
                            optional=True,
                            example=TextFact(value="Arrival"),
                            description="Its album, when that was asked",
                        ),
                        "next": FactSpec(
                            type="text",
                            optional=True,
                            example=TextFact(value="Waterloo"),
                            description="What follows, when that was asked",
                        ),
                        "last": there("when what follows was asked, and nothing does"),
                        **where,
                    },
                ),
                OutcomeSpec(
                    key="core.music.nothing_playing",
                    description="No music is playing in the room it was asked about",
                    facts={
                        "room": FactSpec(
                            type="room",
                            optional=True,
                            description="The room, when it is not this one and others have music",
                        ),
                        "rooms": FactSpec(
                            type="list",
                            optional=True,
                            example=ListFact(items=("Kitchen", "Study")),
                            description="Where music is playing, when there is any",
                        ),
                    },
                ),
                OutcomeSpec(
                    key="core.music.not_found",
                    description="Music Assistant found nothing by that name, or nothing like it",
                    facts={"title": title, "similar": there("when similar music was asked for")},
                ),
                OutcomeSpec(
                    key="core.music.not_found.music",
                    description="There is no music in the library to play",
                    facts={"title": title},
                ),
                OutcomeSpec(
                    key="core.music.not_found.favourites",
                    description="There are no favourites to play",
                    facts={"title": title},
                ),
                OutcomeSpec(
                    key="core.music.no_player",
                    description="There is no speaker to play on",
                    facts={"room": where["room"]},
                ),
                OutcomeSpec(
                    key="core.music.no_player.together",
                    description="It should play everywhere or on a whole floor, and Music "
                    "Assistant has no group of speakers there",
                    facts={
                        "room": FactSpec(type="room", optional=True, description="The floor named")
                    },
                ),
                OutcomeSpec(
                    key="core.music.failed",
                    description="Music Assistant could not do it, or was slow",
                ),
            ),
            ha=HaAccess(
                domains=("media_player", "button"),
                actions=(
                    "music_assistant.play_media",
                    "music_assistant.transfer_queue",
                    "music_assistant.get_queue",
                    "music_assistant.get_library",
                    "music_assistant.set_sleep_timer",
                    "music_assistant.clear_sleep_timer",
                    "button.press",
                ),
                commands=(
                    "config/entity_registry/list_for_display",
                    "config/entity_registry/get_entries",
                    "subscribe_entities",
                ),
            ),
        )

    # Running.

    async def start(self) -> None:
        self._watching = asyncio.create_task(self._watch())

    async def stop(self) -> None:
        if self._watching is not None:
            self._watching.cancel()
            await asyncio.gather(self._watching, return_exceptions=True)
        self._players.stop()

    async def _watch(self) -> None:
        while True:
            try:
                await self._look()
                wait = CHECK_S
            except (HomeAssistantError, HomeAssistantUnavailable) as err:
                self.host.logger.info("Music Assistant's players cannot be read: %s", err)
                wait = CHECK_AGAIN_S
            await asyncio.sleep(wait)

    async def _look(self) -> list[Player]:
        """The players that may be used."""
        found = await self._players.list()
        allowed = [p for p in found if self.host.may_control(p.entity_id)]
        if not self._players.installed:
            self._problem = "Home Assistant has no Music Assistant"
        elif not found:
            self._problem = "Music Assistant has no players in Home Assistant"
        elif not allowed:
            self._problem = "what Seneschal may control leaves out every Music Assistant player"
        else:
            self._problem = ""
        return allowed

    def health(self) -> Health:
        if not self.host.home_assistant.connected:
            return Health.down("Home Assistant unreachable")
        if self._problem:
            return Health.degraded(self._problem)
        if self._finder.unknown:
            names = ", ".join(sorted(self._finder.unknown))
            return Health.degraded(f"Music Assistant has no user {names}")
        return Health.ok()

    async def players(self) -> list[PlayerRef]:
        return [p.ref() for p in await self._look()]

    async def run(self, tool_id: str, arguments: Said, context: RequestContext) -> Outcome:
        try:
            match tool_id:
                case "core.music.play":
                    return await self._play(arguments, context)
                case "core.music.carry_on":
                    return await self._carry_on(arguments, context)
                case "core.music.queue":
                    return await self._queue(arguments, context)
                case "core.music.move":
                    return await self._move(arguments, context)
                case "core.music.stop_later":
                    return await self._stop_later(arguments, context)
                case "core.music.keep_playing":
                    return await self._keep_playing(arguments, context)
                case "core.music.favourite":
                    return await self._favourite(arguments, context)
                case "core.music.now_playing":
                    return await self._now_playing(arguments, context)
                case _:
                    raise ValueError(f"unknown tool {tool_id}")
        except _NoPlayer as err:
            return err.outcome
        except HomeAssistantUnavailable:
            # Home Assistant that is there but does not answer waits for Music Assistant.
            if self.host.home_assistant.connected:
                return Outcome(key="core.music.failed", severity="error")
            return Outcome(key="core.ha.unavailable", severity="error")
        except HomeAssistantError as err:
            self.host.logger.warning("Music Assistant refused: %s", err)
            return Outcome(key="core.music.failed", severity="error")

    # Which player.

    def _room(self, area_id: str | None) -> RoomFact | None:
        area = next((a for a in self.host.places.areas() if a.id == area_id), None)
        return RoomFact(area_id=area.id, name=area.name) if area else None

    def _place(self, arguments: Said) -> _Place | None:
        """The room or floor a request names."""
        areas = self.host.places.areas()
        if (area_id := text(arguments, "room")) is not None:
            area = next((a for a in areas if a.id == area_id), None)
            if area is None:
                raise _NoPlayer(Outcome(key="core.room.unknown", severity="warning"))
            return _Place(area.name, (area.id,))
        floor_id, storey = text(arguments, "floor"), text(arguments, "storey")
        if floor_id is None and storey is None:
            return None
        if area := next((a for a in areas if storey in _names(a.name, a.aliases)), None):
            return _Place(area.name, (area.id,))
        floors = self.host.places.floors()
        floor = next(
            (f for f in floors if f.id == floor_id or storey in _names(f.name, f.aliases)), None
        )
        if floor is None:
            return _Place(storey or "", (), floor=True)
        return _Place(floor.name, tuple(a.id for a in areas if a.floor_id == floor.id), floor=True)

    def _in_room(self, area_id: str | None, players: list[Player]) -> Player | None:
        """A room's player: the chosen one, else the one that plays, else the first by name."""
        if area_id is None:
            return None
        usable = [p for p in players if self._players.available(p)]
        chosen = self.settings.room_player.get(area_id)
        here = [p for p in usable if p.area_id == area_id]
        return (
            next((p for p in usable if p.entity_id == chosen), None)
            or next((p for p in here if self._players.playing(p)), None)
            or next(iter(here), None)
        )

    def _on_floor(self, floor: _Place, players: list[Player]) -> Player | None:
        """What plays on a whole floor: the group with its name, else the largest whose speakers
        are all on it, else its only speaker."""
        usable = [p for p in players if self._players.available(p)]
        groups = [p for p in usable if p.group]
        if by_name := next((p for p in groups if any(same(floor.name, n) for n in p.names)), None):
            return by_name
        there = {p.entity_id for p in usable if p.area_id in floor.area_ids and not p.group}
        on_it = [p for p in groups if (m := self._players.members(p)) and m <= there]
        if on_it:
            return max(on_it, key=lambda p: len(self._players.members(p)))
        return next(p for p in usable if p.entity_id in there) if len(there) == 1 else None

    async def _player(
        self, arguments: Said, context: RequestContext, speaker: Player | None = None
    ) -> tuple[Player, dict[str, Fact]]:
        """The player a request is for, and the facts that say where when it is not simply
        here. Raises `_NoPlayer` with the reply when there is none."""
        players = await self._look()
        if speaker is not None:
            if speaker not in players or not self._players.available(speaker):
                raise _NoPlayer(Outcome(key="core.music.no_player", severity="warning"))
            return speaker, self._itself(speaker)
        if not players:
            raise _NoPlayer(Outcome(key="core.music.no_player", severity="warning"))
        if arguments.get("everywhere"):
            groups = [p for p in players if p.group and self._players.available(p)]
            if not groups:
                raise _NoPlayer(Outcome(key="core.music.no_player.together", severity="warning"))
            largest = max(groups, key=lambda p: len(self._players.members(p)))
            return largest, self._itself(largest)
        if (place := self._place(arguments)) is not None:
            there: dict[str, Fact] = {"room": place.fact()}
            if place.floor:
                player, key = self._on_floor(place, players), "core.music.no_player.together"
            else:
                player, key = self._in_room(place.area_ids[0], players), "core.music.no_player"
            if player is None:
                raise _NoPlayer(Outcome(key=key, severity="warning", facts=there))
            here = not place.floor and place.area_ids[0] == context.area_id
            return player, {} if here else there
        player = self._in_room(context.area_id, players)
        if player is not None:
            return player, {}
        default = self.settings.default_player
        player = next((p for p in players if p.entity_id == default), None)
        if player is None or not self._players.available(player):
            raise _NoPlayer(Outcome(key="core.ask.room", continue_conversation=True))
        return player, self._whereabouts(player)

    def _itself(self, player: Player) -> dict[str, Fact]:
        """A player by its own name. A group's is said as a place's is: "upstairs", "in the whole
        house"."""
        if player.group and words(player.name)[-1:] not in (["speaker"], ["speakers"]):
            return {"room": RoomFact(area_id="", name=player.name)}
        return {"speaker": TextFact(value=player.name)}

    def _whereabouts(self, player: Player) -> dict[str, Fact]:
        room = None if player.group else self._room(player.area_id)
        return {"room": room} if room else self._itself(player)

    async def _playing(self, arguments: Said, context: RequestContext) -> _Playing:
        """What a request about the music that plays means: that of the room or floor named, else
        of this room, else the only music there is anywhere."""
        players = await self._look()
        playing = [p for p in players if self._players.playing(p)]
        sources = self._players.sources(playing)
        place = self._place(arguments)
        areas = place.area_ids if place else (context.area_id,)
        here = next((p for area in areas if (p := self._in_room(area, playing))), None)
        if here is None and place and place.floor:
            here = self._on_floor(place, playing)
        whole = here
        if here is not None:
            # A group plays, not the speakers in it.
            inside = (p for p in sources if here.entity_id in self._players.members(p))
            whole = next(inside, here)
            now, following = await self._players.queue(whole)
            if now is not None:
                where: dict[str, Fact] = {}
                if place is not None and areas != (context.area_id,):
                    where["room"] = place.fact()
                return _Playing(whole, where, now, following, whole.favourite or here.favourite)
        found = [
            _Playing(player, self._whereabouts(player), now, following, player.favourite)
            for player in sources
            if player not in {here, whole}
            for now, following in [await self._players.queue(player)]
            if now is not None
        ]
        if place is None and len(found) > 1:
            default = [p for p in found if p.player.entity_id == self.settings.default_player]
            found = default or found
        if place is None and len(found) == 1:
            return found[0]
        facts: dict[str, Fact] = {}
        if found:
            names = [_said(p.where) for p in found]
            facts["rooms"] = ListFact(items=tuple(dict.fromkeys(names)))
            if place is not None and areas != (context.area_id,):
                facts["room"] = place.fact()
        raise _NoPlayer(Outcome(key="core.music.nothing_playing", facts=facts))

    async def _on_a_speaker(self, said: str) -> tuple[str, Player | None]:
        """What was asked for, without the speaker named at its end: "Arrival on the bookshelf
        speaker". A group may be named as a place is: "Arrival in the whole house"."""
        best: tuple[int, str, Player] | None = None
        for player in await self._players.list():
            on = "(?:in|on)" if player.group else "on"
            for name in player.names:
                found = re.search(
                    rf"\s+{on}\s+(?:(?:the|my)\s+)?{re.escape(name)}(?:\s+speakers?)?$",
                    said,
                    re.IGNORECASE,
                )
                if found and found.start() and (best is None or len(name) > best[0]):
                    best = (len(name), said[: found.start()], player)
        return (said, None) if best is None else (best[1], best[2])

    def _left_to_home_assistant(
        self, arguments: Said, context: RequestContext, said: str, kind: str | None
    ) -> bool:
        """Whether this is for Home Assistant's own "play": on a player that is not Music
        Assistant's; or a name and no more, which it finds as well where the room has one player
        to choose, and may. It would leave that player shuffling, takes a "please" for part of the
        name, and cannot play as somebody."""
        for name in self._players.others():
            if re.search(rf"\s+on\s+(?:(?:the|my)\s+)?{re.escape(name)}$", said, re.IGNORECASE):
                return True
        if kind not in _ITS_KINDS or arguments.keys() & {"everywhere", "floor", "storey"}:
            return False
        room = text(arguments, "room")
        area = room or context.area_id
        choice = self._players.searchable(area) if area else []
        ours = self._in_room(area, self._players.known())
        if ours is None:
            return len(choice) == 1 and (room is not None or self.settings.default_player is None)
        person = context.person
        return (
            bool(arguments.get("plain"))
            and choice == [ours.entity_id]
            and ours.exposed
            and is_a_name(said)
            and not _polite_at_the_end(context)
            and not self._players.shuffles(ours)
            and (person is None or person.id not in self.settings.listeners)
        )

    # The tools.

    async def _to(
        self,
        arguments: Said,
        context: RequestContext,
        speaker: Player | None,
        options: Said | None = None,
    ) -> tuple[To, dict[str, Fact]]:
        """Where to play something new, and the facts that say where."""
        player, where = await self._player(arguments, context, speaker)
        before, _ = await self._players.queue(player)
        return To(player, context, {"enqueue": "replace", **(options or {})}, before), where

    async def _play(self, arguments: Said, context: RequestContext) -> Outcome:
        if arguments.get("again"):
            return await self._again(arguments, context)
        said = text(arguments, "title") or ""
        kind = "podcast" if arguments.get("latest") else text(arguments, "kind")
        everywhere = text(arguments, "everywhere")
        if everywhere and _UNFINISHED.search(said):
            said = f"{said} {everywhere}"
            arguments = {k: v for k, v in arguments.items() if k != "everywhere"}
        said, speaker = await self._on_a_speaker(said)
        if found := _BY_WHOM.match(said):
            said, kind = said[found.end() :], "artist"
        if kind in _OWN:
            return await self._play_own(kind, arguments, context, speaker)
        similar, shuffled = bool(arguments.get("similar")), bool(arguments.get("shuffle"))
        if _A_GAME.match(said):
            return Outcome(key=DECLINED)
        if not said or _points(said):
            if similar or kind in {"album", "artist"}:
                return await self._of_this(arguments, context, kind)
            return Outcome(key=DECLINED)
        if speaker is None and self._left_to_home_assistant(arguments, context, said, kind):
            return Outcome(key=DECLINED)
        options: dict[str, object] = {"radio_mode": True}
        if not similar:
            options = {"shuffle": shuffled}
            if arguments.get("latest"):
                options["start_item"] = "latest"
        to, where = await self._to(arguments, context, speaker, options)
        mine = text(arguments, "mine")
        asked = Asked(said, kind, mine, some=bool(arguments.get("some")), similar=similar)
        found = None
        for name in dict.fromkeys((_with_now(said, context.text), said)):
            found = found or await self._finder.play_first(to, replace(asked, said=name))
        if found is None:
            return _not_found(f"{mine} {said}" if mine else said, similar=similar)
        self._remember(found, context)
        facts = found.facts() | where
        if shuffled:
            facts["shuffled"] = YES
        if similar:
            facts["similar"] = YES
        return Outcome(key="core.music.playing", facts=facts, ends=True)

    async def _play_own(
        self, kind: str, arguments: Said, context: RequestContext, speaker: Player | None
    ) -> Outcome:
        """One of Music Assistant's own playlists, which are in a random order: a mix of the
        library, or the favourites. Somebody with none of their own has those that Home Assistant
        saves, whoever says what they love."""
        to, where = await self._to(arguments, context, speaker)
        ways = [(to, uri) for uri in _OWN[kind]]
        if kind == "favourites" and context.person is not None:
            shared = replace(to, context=context.model_copy(update={"person": None}))
            ways += [(shared, uri) for uri in _OWN[kind]]
        facts: dict[str, Fact] = {"title": TextFact(value=kind)}
        for each, uri in ways:
            if (found := await self._finder.play(each, Way(uri, kind, "playlist"))) is not None:
                facts |= {"song": TextFact(value=found.now.title)} if found.now else {}
                return Outcome(key=f"core.music.playing.{kind}", facts=facts | where, ends=True)
        return Outcome(key=f"core.music.not_found.{kind}", severity="warning", facts=facts)

    async def _of_this(self, arguments: Said, context: RequestContext, kind: str | None) -> Outcome:
        """More of what plays: its artist's music, its album, or music like it, which follows the
        song that plays."""
        playing = await self._playing(arguments, context)
        now, similar = playing.now, bool(arguments.get("similar"))
        to = To(playing.player, context, {"enqueue": "replace", "shuffle": False}, now)
        ways: list[Way] = []
        if similar:
            to = replace(to, options={"enqueue": "replace_next", "radio_mode": True})
            ways += [Way(now.uri, now.title, now.kind)] if now.uri else []
        if kind == "album":
            ways += [Way(now.album, now.album, kind, now.artist)] if now.album else []
        elif now.artist:
            ways.append(Way(now.artist, now.artist, "artist"))
        for way in ways:
            if not await self._finder.start(to, way):
                continue
            facts = named(way.name, way.artist) | playing.where
            if similar:
                facts["similar"] = YES
            return Outcome(key="core.music.playing", facts=facts, ends=True)
        return _not_found(now.title, similar=similar)

    async def _again(self, arguments: Said, context: RequestContext) -> Outcome:
        """The song that plays, from its beginning; what follows it stays."""
        playing = await self._playing(arguments, context)
        now = playing.now
        if now.uri is None or now.kind != "track":
            return Outcome(key=DECLINED)
        to = To(playing.player, context, {"enqueue": "play"})
        if not await self._finder.start(to, Way(now.uri, now.title, now.kind)):
            return _not_found(now.title)
        return Outcome(
            key="core.music.playing", facts=named(now.title, now.artist) | playing.where, ends=True
        )

    async def _carry_on(self, arguments: Said, context: RequestContext) -> Outcome:
        kind, title = text(arguments, "kind"), text(arguments, "title")
        if title is not None and kind is None and _NOT_A_BOOK.match(title):
            return Outcome(key=DECLINED)
        speaker = None
        if title is not None:
            title, speaker = await self._on_a_speaker(title)
        to, where = await self._to(arguments, context, speaker)
        found: Found | None = None
        if title is None:
            kind = kind or "audiobook"
            ways = await self._last(to, kind)
            if len(ways) > 1:
                return _which([way.name for way in ways])
            for way in ways:
                found = await self._finder.play(to, way)
            if found is None:
                facts: dict[str, Fact] = {} if kind == "audiobook" else {kind: YES}
                return Outcome(
                    key="core.music.nothing_to_carry_on", severity="warning", facts=facts
                )
        else:
            for each in (kind,) if kind else ("audiobook", "podcast"):
                found = found or await self._finder.play_first(to, Asked(title, each))
            if found is None:
                return _not_found(title)
        self._remember(found, context)
        return Outcome(key="core.music.playing", facts=found.facts() | where, ends=True)

    async def _last(self, to: To, kind: str) -> list[Way]:
        """The book, podcast or station that was on last. When nobody can tell, all that there
        are: Music Assistant dates a podcast when it is asked for, but a book only once it is
        finished, and a station after hours."""
        if (heard := self._heard_last(await self._look(), kind, to.context)) is not None:
            return [Way(heard.media_id, heard.name, kind)]
        which: Said = {"limit": MOST_CHOICES}
        if kind == "podcast":
            which = {"order_by": "last_played_desc", "limit": 1}
        found = await self._finder.library(to.player, to.context, kind, which)
        return list({way.name.casefold(): way for way in found}.values())

    def _heard_last(
        self, players: list[Player], kind: str, context: RequestContext
    ) -> Heard | None:
        """The one this person last asked for, else the last that played anywhere. A book or
        podcast that somebody else asked for is not theirs; the radio is everybody's."""
        heard = self._players.heard(players, kind)
        if context.person is not None:
            mine = self._theirs.get((context.person.id, kind))
            if mine and (found := next((h for h in heard if same(mine, h.media_id)), None)):
                return found
            if kind != "radio":
                asked = {each for (_, what), each in self._theirs.items() if what == kind}
                heard = [h for h in heard if h.media_id not in asked]
        return next(iter(heard), None)

    def _remember(self, found: Found, context: RequestContext) -> None:
        """What a known person listens to, for when they want to go on with it."""
        person, now = context.person, found.now
        if person is None or now is None:
            return
        if now.kind == "podcast_episode":
            self._theirs[person.id, "podcast"] = now.podcast or found.way.name
        elif now.kind in {"audiobook", "radio"} and now.uri:
            self._theirs[person.id, now.kind] = now.uri

    async def _queue(self, arguments: Said, context: RequestContext) -> Outcome:
        said, speaker = await self._on_a_speaker(text(arguments, "title") or "")
        if not said or _points(said):
            return Outcome(key=DECLINED)
        player, where = await self._player(arguments, context, speaker)
        following = arguments.get("when") == "next"
        if following and not self._players.busy(player):  # after nothing, so now
            return await self._play({k: v for k, v in arguments.items() if k != "when"}, context)
        to = To(player, context, {"enqueue": "next" if following else "add"})
        kind, mine = text(arguments, "kind"), text(arguments, "mine")
        asked = Asked(said, kind, mine, some=bool(arguments.get("some")))
        async for way in self._finder.ways(to, asked):
            if not await self._finder.start(to, way):
                continue
            facts = named(way.name, way.artist) | where
            if following:
                facts["next"] = YES
            return Outcome(key="core.music.queued", facts=facts, ends=True)
        return _not_found(f"{mine} {said}" if mine else said)

    async def _move(self, arguments: Said, context: RequestContext) -> Outcome:
        target = None
        if (speaker := text(arguments, "speaker")) is not None:
            _, target = await self._on_a_speaker(f"it on {speaker}")
            if target is None:
                return Outcome(key=DECLINED)
        origin = text(arguments, "from")
        playing = await self._playing({"room": origin} if origin else {}, context)
        player, where = await self._player(arguments, context, target)
        if player != playing.player:
            source = {"source_player": playing.player.entity_id}
            await self._finder.call("transfer_queue", player, None, source)
        return Outcome(key="core.music.moved", facts=where, ends=True)

    async def _stop_later(self, arguments: Said, context: RequestContext) -> Outcome:
        after = text(arguments, "after")
        total = 0
        for unit, size in (("hours", 3600), ("minutes", 60), ("seconds", 1)):
            value = arguments.get(unit)
            if isinstance(value, int | float) and not isinstance(value, bool):
                total += round(value * size)
        if after is None and not 0 < total <= MAX_S:
            return Outcome(key=DECLINED)
        playing = await self._playing(arguments, context)
        facts = dict(playing.where)
        if after is None:
            data: dict[str, object] = {"duration": {"seconds": total}}
            facts["duration"] = DurationFact.of(TimeDelta(seconds=total))
        else:
            data = {"mode": after}
            if after == "end_of_chapter":
                facts["chapter"] = YES
        await self._finder.call("set_sleep_timer", playing.player, context, data)
        return Outcome(key="core.music.stopping_later", facts=facts, ends=True)

    async def _keep_playing(self, arguments: Said, context: RequestContext) -> Outcome:
        playing = await self._playing(arguments, context)
        await self._finder.call("clear_sleep_timer", playing.player, context, {})
        return Outcome(key="core.music.kept_playing", facts=playing.where, ends=True)

    async def _favourite(self, arguments: Said, context: RequestContext) -> Outcome:
        playing = await self._playing(arguments, context)
        if playing.favourite is None:
            self.host.logger.warning("%s has no favourite button", playing.player.entity_id)
            return Outcome(key="core.music.failed", severity="error")
        await self.host.home_assistant.command(
            "call_service",
            domain="button",
            service="press",
            target={"entity_id": playing.favourite},
        )
        now = playing.now
        return Outcome(key="core.music.favourite", facts=named(now.title, now.artist), ends=True)

    async def _now_playing(self, arguments: Said, context: RequestContext) -> Outcome:
        if not await self._look():
            return Outcome(key="core.music.no_player", severity="warning")
        playing = await self._playing(arguments, context)
        now, following = playing.now, playing.following
        facts = named(now.title, now.artist) | playing.where
        for name, value in (("podcast", now.podcast), ("station", now.station)):
            if value is not None:
                facts[name] = TextFact(value=value)
        if arguments.get("album") and now.album is not None:
            facts["album"] = TextFact(value=now.album)
        if arguments.get("next"):
            if following is None:
                facts["last"] = YES
            else:
                facts["next"] = TextFact(value=following.title)
        return Outcome(key="core.music.now_playing", facts=facts)


def _names(name: str, aliases: tuple[str, ...]) -> set[str]:
    return {each.casefold() for each in (name, *aliases)}


def _said(where: dict[str, Fact]) -> str:
    match next(iter(where.values()), None):
        case RoomFact(name=name) | TextFact(value=name):
            return name
        case _:
            return ""


def _points(said: str) -> bool:
    """Whether this is no name, but points at what plays: "the next song", "it again", "the
    music"."""
    each = words(said)
    if not set(each) <= _POINTING | _THINGS | _MAKERS | _LITTLE:
        return False
    thing = each[0] in {"the", "my"} and _MAKERS.isdisjoint(each)
    return not _POINTING.isdisjoint(each) or (len(each) > 1 and thing)


def _polite_at_the_end(context: RequestContext) -> bool:
    bare = words(without_politeness(context.text, context.language))
    return words(context.text)[-len(bare) :] != bare


def _with_now(said: str, request: str) -> str:
    """The name with a "now" said after it, which is taken for impatience before a request is
    matched: "Don't Stop Me Now"."""
    name = r"\s+".join(map(re.escape, said.split()))
    found = re.search(rf"\b{name}\s+(?:right\s+)?now\b", request, re.IGNORECASE)
    return found.group(0) if found else said


def _which(names: list[str]) -> Outcome:
    few = len(names) <= FEW_CHOICES
    return Outcome(
        key="core.music.which",
        facts={"choices": ListFact(items=tuple(names))} if few else {},
        continue_conversation=True,
        ask=Ask(argument="title", choices={name: name for name in names}),
    )


def _not_found(said: str, *, similar: bool = False) -> Outcome:
    facts: dict[str, Fact] = {"title": TextFact(value=said)}
    if similar:
        facts["similar"] = YES
    return Outcome(key="core.music.not_found", severity="warning", facts=facts)
