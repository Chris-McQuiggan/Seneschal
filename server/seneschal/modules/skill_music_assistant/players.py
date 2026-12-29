"""Music Assistant's players in Home Assistant: which there are, what they do now, and their
queues. Read from Home Assistant's entity registry and states."""

from __future__ import annotations

import re
import time
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import cast

from seneschal.api import HomeAssistantError, HomeAssistantUnavailable, ModuleHost, PlayerRef

PLATFORM = "music_assistant"
#: The translation key of the button that keeps what a player plays as a favourite.
FAVOURITE = "favorite_now_playing"
#: How long the list of players is used before it is read again.
FRESH_S = 60.0
#: What people go on with later, by the kind in its address.
_KEPT = re.compile(r"://(audiobook|podcast_episode|radio)/")
#: What Home Assistant's own "play" needs of a player: that it plays media, and can search.
_CAN_SEARCH = 0x200 | 0x400000


def as_dict(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


def as_list(value: object) -> list[object]:
    return cast("list[object]", value) if isinstance(value, list) else []


def text(row: Mapping[str, object], key: str) -> str | None:
    value = row.get(key)
    return value.strip() or None if isinstance(value, str) else None


def words(name: str) -> list[str]:
    """A name's words, without its accents and marks."""
    plain = unicodedata.normalize("NFKD", name.casefold())
    return re.findall(r"[^\W_]+", "".join(c for c in plain if not unicodedata.combining(c)))


def same(one: str, other: str | None) -> bool:
    """Whether two names are one, however they are written: "Don't Stop" and "dont stop"."""
    return other is not None and "".join(words(one)) == "".join(words(other)) != ""


def alike(one: str, other: str) -> bool:
    """Whether two artists' names are one but for little words: "Beatles" and "The Beatles"."""
    a, b = set(words(one)), set(words(other))
    return same(one, other) or (
        bool(a and b) and (a <= b or b <= a) and all(len(word) <= 3 for word in a ^ b)
    )


@dataclass(frozen=True)
class Player:
    entity_id: str
    #: Its name in Home Assistant, then its aliases there.
    names: tuple[str, ...]
    area_id: str | None
    #: Its Music Assistant server's config entry, which reading the library needs.
    entry_id: str | None
    favourite: str | None
    #: Several speakers that play as one, such as "Upstairs".
    group: bool = False
    #: Whether Home Assistant's own voice commands may use it.
    exposed: bool = True

    @property
    def name(self) -> str:
        return self.names[0]

    def ref(self) -> PlayerRef:
        return PlayerRef(id=self.entity_id, name=self.name, area_id=self.area_id)


@dataclass(frozen=True)
class Song:
    """What a player plays, or has next."""

    title: str
    kind: str | None = None
    #: Who made it; the author of a book.
    artists: tuple[str, ...] = ()
    album: str | None = None
    #: The podcast it is an episode of, or the station it is on.
    podcast: str | None = None
    station: str | None = None
    #: What tells one place in the queue from another.
    queue_id: str | None = None
    #: Its address in Music Assistant.
    uri: str | None = None

    @property
    def artist(self) -> str | None:
        return self.artists[0] if self.artists else None


@dataclass(frozen=True)
class Heard:
    """A book, podcast or station that a player has had."""

    kind: str
    #: Its address, or a podcast's name: the player has the address of an episode.
    media_id: str
    name: str
    #: When it last played there, as Home Assistant writes it.
    at: str


def song(item: object) -> Song | None:
    """An item of Music Assistant's queue."""
    row = as_dict(item)
    media = as_dict(row.get("media_item"))
    title = text(media, "name") or text(row, "name")
    if title is None:
        return None
    return Song(
        title=title,
        kind=text(media, "media_type"),
        artists=tuple(
            name for a in as_list(media.get("artists")) if (name := text(as_dict(a), "name"))
        ),
        album=text(as_dict(media.get("album")), "name"),
        queue_id=text(row, "queue_item_id"),
        uri=text(media, "uri"),
    )


class Players:
    def __init__(self, host: ModuleHost) -> None:
        self._host = host
        self._found: list[Player] = []
        self._read_at: float | None = None
        self._states: dict[str, dict[str, object]] = {}
        #: What each player has had that people go on with later. Only in memory.
        self._heard: dict[str, dict[str, Heard]] = {}
        self._stop: Callable[[], None] | None = None
        #: Whether Home Assistant has the integration at all.
        self.installed = False

    async def follow(self) -> None:
        """Follow what every player does, once."""
        if self._stop is None:
            self._stop = await self._host.home_assistant.follow(
                self._event, "subscribe_entities", include={"domains": ["media_player"]}
            )

    def stop(self) -> None:
        if self._stop is not None:
            self._stop()
            self._stop = None

    def _event(self, event: dict[str, object]) -> None:
        for entity, row in as_dict(event.get("a")).items():
            state = as_dict(row)
            self._states[entity] = {"s": state.get("s"), "a": as_dict(state.get("a"))}
            self._notice(entity)
        for entity, diff in as_dict(event.get("c")).items():
            known = self._states.setdefault(entity, {"s": None, "a": dict[str, object]()})
            added, gone = as_dict(as_dict(diff).get("+")), as_dict(as_dict(diff).get("-"))
            if "s" in added:
                known["s"] = added["s"]
            attributes = {**as_dict(known["a"]), **as_dict(added.get("a"))}
            for name in as_list(gone.get("a")):
                attributes.pop(str(name), None)
            known["a"] = attributes
            self._notice(entity)
        for entity in as_list(event.get("r")):
            self._states.pop(str(entity), None)

    def _notice(self, entity_id: str) -> None:
        """Remember a book, podcast or station: it is asked for again after music has taken its
        place."""
        attributes = self._attributes(entity_id)
        uri = text(attributes, "media_content_id") or ""
        found = _KEPT.search(uri)
        if found is None:
            return
        kind, title = found.group(1), text(attributes, "media_title")
        match kind:
            case "podcast_episode":
                kind, name = "podcast", text(attributes, "media_artist")
            case "radio":  # its title is the song's
                name = text(attributes, "media_album_name") or title
            case _:
                name = title
        if name is not None:
            media_id = name if kind == "podcast" else uri
            at = text(attributes, "media_position_updated_at") or ""
            self._heard.setdefault(entity_id, {})[media_id] = Heard(kind, media_id, name, at)

    def heard(self, players: Iterable[Player], kind: str) -> list[Heard]:
        """What of a kind these players have, or had while Seneschal ran, the latest first."""
        had = (each for p in players for each in self._heard.get(p.entity_id, {}).values())
        return sorted((h for h in had if h.kind == kind), key=lambda h: h.at, reverse=True)

    def _attributes(self, entity_id: str) -> dict[str, object]:
        return as_dict(self._states.get(entity_id, {}).get("a"))

    async def list(self) -> list[Player]:
        """Every player by name, those the administrator denies included."""
        now = time.monotonic()
        if self._read_at is None or not self._found or now - self._read_at > FRESH_S:
            await self._read()
            self._read_at = now
        return self._found

    def known(self) -> list[Player]:
        """Those of the last reading."""
        return self._found

    async def _read(self) -> None:
        ha = self._host.home_assistant
        await self.follow()
        listed = as_dict(await ha.command("config/entity_registry/list_for_display"))
        rows = [r for r in map(as_dict, as_list(listed.get("entities"))) if r.get("pl") == PLATFORM]
        self.installed = bool(rows)
        ids = [e for r in rows if (e := text(r, "ei")) and e.startswith("media_player.")]
        buttons = {
            device: entity
            for r in rows
            if r.get("tk") == FAVOURITE and (entity := text(r, "ei")) and (device := text(r, "di"))
        }
        entries = (
            as_dict(await ha.command("config/entity_registry/get_entries", entity_ids=ids))
            if ids
            else {}
        )
        found: list[Player] = []
        for entity in ids:
            attributes = self._attributes(entity)
            if attributes.get("device_class") == "tv":
                continue  # a dashboard's display, which these actions do not take
            entry = as_dict(entries.get(entity))
            name = (
                text(attributes, "friendly_name")
                or text(entry, "name")
                or text(entry, "original_name")
                or entity.removeprefix("media_player.").replace("_", " ")
            )
            aliases = [str(a).strip() for a in as_list(entry.get("aliases")) if a]
            voice = as_dict(as_dict(entry.get("options")).get("conversation"))
            found.append(
                Player(
                    entity_id=entity,
                    names=tuple(dict.fromkeys([name, *(a for a in aliases if a)])),
                    area_id=self._host.places.room_of(entity),
                    entry_id=text(entry, "config_entry_id"),
                    favourite=buttons.get(text(entry, "device_id") or ""),
                    group=attributes.get("mass_player_type") == "group",
                    exposed=voice.get("should_expose") is not False,
                )
            )
        self._found = sorted(found, key=lambda p: (p.name.casefold(), p.entity_id))

    def state(self, player: Player) -> str | None:
        state = self._states.get(player.entity_id, {}).get("s")
        return state if isinstance(state, str) else None

    def available(self, player: Player) -> bool:
        return self.state(player) != "unavailable"

    def playing(self, player: Player) -> bool:
        return self.state(player) in {"playing", "buffering"}

    def busy(self, player: Player) -> bool:
        """Whether it plays, or would go on with something."""
        return self.playing(player) or self.state(player) == "paused"

    def shuffles(self, player: Player) -> bool:
        return self._attributes(player.entity_id).get("shuffle") is True

    def members(self, player: Player) -> frozenset[str]:
        """The players that play with this one: a group's, or those joined to it for now."""
        return frozenset(
            str(e) for e in as_list(self._attributes(player.entity_id).get("group_members"))
        )

    def sources(self, playing: Iterable[Player]) -> list[Player]:
        """Of the players that play, one for each music: the group and not the speakers in it, and
        the first of those that are joined."""
        playing = list(playing)
        grouped = {e for p in playing if p.group for e in self.members(p)}
        joined: set[frozenset[str]] = set()
        found: list[Player] = []
        for player in playing:
            members = frozenset[str]() if player.group else self.members(player)
            if player.entity_id in grouped or members in joined:
                continue
            if members:
                joined.add(members)
            found.append(player)
        return found

    # Those of others in Home Assistant.

    def searchable(self, area_id: str) -> list[str]:
        """The players in a room that Home Assistant's own "play" could choose, whoever's they
        are. It needs there to be one."""
        room_of = self._host.places.room_of
        return [e for e in self._states if self._can_search(e) and room_of(e) == area_id]

    def _can_search(self, entity_id: str) -> bool:
        features = self._attributes(entity_id).get("supported_features")
        here = self._states[entity_id].get("s") != "unavailable"
        return here and isinstance(features, int) and features & _CAN_SEARCH == _CAN_SEARCH

    def others(self) -> list[str]:
        """The names of the players that are not Music Assistant's speakers."""
        ours = {p.entity_id for p in self._found}
        names = (text(self._attributes(e), "friendly_name") for e in self._states if e not in ours)
        return [name for name in names if name]

    # What they play.

    async def queue(self, player: Player) -> tuple[Song | None, Song | None]:
        """What it plays and what follows; None for either when Home Assistant does not say."""
        try:
            answer = await self._host.home_assistant.command(
                "call_service",
                domain=PLATFORM,
                service="get_queue",
                target={"entity_id": player.entity_id},
                service_data={},
                return_response=True,
            )
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            self._host.logger.info("a player's queue cannot be read: %s", err)
            return None, None
        queue = as_dict(as_dict(as_dict(answer).get("response")).get(player.entity_id))
        now, following = song(queue.get("current_item")), song(queue.get("next_item"))
        return self._told(player, now), following

    def _told(self, player: Player, now: Song | None) -> Song | None:
        """With what only the player's state says: the author of a book, the podcast of an
        episode, a station's song, and music that does not come from the queue."""
        attributes = self._attributes(player.entity_id)
        title, artist = text(attributes, "media_title"), text(attributes, "media_artist")
        if title is None or not self.playing(player):
            return now
        artists = (artist,) if artist else ()
        if now is None:
            return Song(title=title, artists=artists, album=text(attributes, "media_album_name"))
        if now.kind == "radio":
            if same(title, now.title):
                return now
            return replace(now, title=title, artists=artists, station=now.title)
        if now.artists or not same(title, now.title):
            return now
        if now.kind == "podcast_episode":
            return replace(now, podcast=artist)
        return replace(now, artists=artists)
