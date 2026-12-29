"""Asking Music Assistant for music by name, as the person who spoke, and what was found."""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field, replace

from seneschal.api import (
    Fact,
    HomeAssistantError,
    ModuleHost,
    RequestContext,
    TextFact,
)
from seneschal.modules.skill_music_assistant.players import (
    PLATFORM,
    Player,
    Players,
    Song,
    alike,
    as_dict,
    as_list,
    same,
    text,
    words,
)

type Said = Mapping[str, object]

#: How long a player is given to say what it plays now, and how often it is asked.
SETTLE_S = 2.5
ASK_S = 0.25
#: How much of what the library finds is looked through for a name.
_LOOKED_AT = 25

BY = re.compile(r"\s+by\s+", re.IGNORECASE)
#: "Christmas songs" and "jazz music" are a sort of music; "The Sound of Music" is a name.
_SORT = re.compile(
    r"^(?!.*\b(?:and|for|my|of|that|the|this)\b)(.+?)\s+(?:music|songs|tracks|tunes)$",
    re.IGNORECASE,
)
_STATION = re.compile(r"\b(?:radio|fm)\b", re.IGNORECASE)
#: These errors have no key of their own: only their words say that there was nothing to play.
_NOTHING = re.compile(r"could not resolve|not found|nothing to play", re.IGNORECASE)

#: Kinds that somebody made, whom "by" names.
_MADE = frozenset({None, "album", "audiobook", "track"})


def is_a_name(said: str) -> bool:
    """Whether what was asked for is a name and no more: not a sort of music, not a station, and
    not something by somebody."""
    return not (_SORT.match(said) or _STATION.search(said) or BY.search(said))


@dataclass(frozen=True)
class To:
    """Where something is to play, for whom, and how."""

    player: Player
    context: RequestContext
    options: Said = field(default_factory=dict[str, object])
    #: What it played before, to tell from what plays now.
    before: Song | None = None


@dataclass(frozen=True)
class Asked:
    """What was asked for."""

    said: str
    kind: str | None = None
    #: The "my" said before it.
    mine: str | None = None
    some: bool = False
    #: Music like it, and not itself.
    similar: bool = False


@dataclass(frozen=True)
class Way:
    """A way to find it: a name or an address, of a kind and an artist when these are known, and
    what the reply calls it."""

    media_id: str
    name: str
    kind: str | None = None
    artist: str | None = None


@dataclass(frozen=True)
class Found:
    way: Way
    #: What plays now; None when the player does not say.
    now: Song | None

    def facts(self) -> dict[str, Fact]:
        """What the reply names: what was found where the player says, else what was asked for."""
        way, now = self.way, self.now
        kind = way.kind if now is None else way.kind or self._kind(now)
        if now is None:
            facts = named(way.name, way.artist)
        elif kind in {"track", "audiobook"}:
            facts = named(now.title, now.artist)
        elif kind == "radio":
            facts = named(now.station or now.title)
        elif kind == "album":
            facts = named(now.album or way.name, now.artist)
        else:  # an artist, a playlist or a podcast is known by its own name
            theirs = kind == "artist" and now.artist and alike(way.name, now.artist)
            facts = named(now.artist or way.name if theirs else way.name)
            facts["song"] = TextFact(value=now.title)
        if kind:
            facts["kind"] = TextFact(value=kind)
        return facts

    def _kind(self, now: Song) -> str:
        """What a name found that said no kind."""
        if now.kind is not None and now.kind != "track":
            return "podcast" if now.kind == "podcast_episode" else now.kind
        name = self.way.name
        return "album" if same(name, now.album) and not same(name, now.title) else "track"


def named(name: str, artist: str | None = None) -> dict[str, Fact]:
    facts: dict[str, Fact] = {"title": TextFact(value=name)}
    if artist:
        facts["artist"] = TextFact(value=artist)
    return facts


class Finder:
    def __init__(self, host: ModuleHost, players: Players, listeners: Mapping[str, str]) -> None:
        self._host = host
        self._players = players
        self._listeners = listeners
        #: Users that Music Assistant did not know when last asked.
        self.unknown: set[str] = set()

    async def call(
        self,
        action: str,
        player: Player | None,
        context: RequestContext | None,
        data: Said,
        *,
        response: bool = False,
    ) -> object:
        """One of the integration's actions, as the person's own user when they have one."""
        user = None
        if context is not None and context.person is not None:
            user = self._listeners.get(context.person.id)
        sent = {k: v for k, v in data.items() if v is not None}

        async def call(more: dict[str, object]) -> object:
            payload: dict[str, object] = {"service_data": {**sent, **more}}
            if player is not None:
                payload["target"] = {"entity_id": player.entity_id}
            if response:
                payload["return_response"] = True
            return await self._host.home_assistant.command(
                "call_service", domain=PLATFORM, service=action, **payload
            )

        if user is None:
            return await call({})
        try:
            answer = await call({"username": user})
        except HomeAssistantError as err:
            if err.key != "invalid_username":
                raise
            self.unknown.add(user)
            return await call({})
        self.unknown.discard(user)
        return answer

    async def library(
        self, player: Player, context: RequestContext, kind: str, more: Said
    ) -> list[Way]:
        """The library's items of a kind."""
        answer = await self.call(
            "get_library",
            None,
            context,
            {"config_entry_id": player.entry_id, "media_type": kind, **more},
            response=True,
        )
        items = map(as_dict, as_list(as_dict(as_dict(answer).get("response")).get("items")))
        return [
            Way(uri, name, kind)
            for item in items
            if (uri := text(item, "uri")) and (name := text(item, "name"))
        ]

    async def start(self, to: To, way: Way) -> bool:
        """Play it; False when Music Assistant finds nothing."""
        data = {
            "media_id": way.media_id,
            "media_type": way.kind,
            "artist": way.artist,
            **to.options,
        }
        try:
            await self.call("play_media", to.player, to.context, data)
        except HomeAssistantError as err:
            if err.key is None and _NOTHING.search(err.message):
                return False
            raise
        return True

    async def play(self, to: To, way: Way) -> Found | None:
        return Found(way, await self.now(to)) if await self.start(to, way) else None

    async def now(self, to: To) -> Song | None:
        """What the player plays now that something else was asked of it."""
        now = None
        for _ in range(int(SETTLE_S / ASK_S)):
            found, _next = await self._players.queue(to.player)
            if found is not None and (to.before is None or found.queue_id != to.before.queue_id):
                now = found
                # Who wrote a book is known a moment later.
                if now.kind != "audiobook" or now.artists:
                    break
            await asyncio.sleep(ASK_S)
        return now

    async def play_first(self, to: To, asked: Asked) -> Found | None:
        """Play what was asked for, the first way that finds it. "By" is its artist where that
        finds something of theirs, and else part of its name: "Stand by Me"."""
        second: Found | None = None
        async for way in self.ways(to, asked):
            found = await self.play(to, way)
            if found is None:
                continue
            now = found.now
            to = replace(to, before=now or to.before)
            if now is None or not now.artists or asked.similar:
                return found
            theirs = way.artist or (way.name if way.kind is None else None)
            by_them = theirs is not None and any(alike(theirs, artist) for artist in now.artists)
            if way.artist is not None and not by_them:
                second = second or found  # another of that name, if nothing else is found
                continue
            itself = same(way.name, now.title) or same(way.name, now.album)
            if way.artist is None and by_them and not itself:
                # A song by somebody of that name: their music was asked for.
                found = await self.play(to, Way(way.name, way.name, "artist")) or found
            return found
        return second

    async def ways(self, to: To, asked: Asked) -> AsyncIterator[Way]:
        """The ways to find what was asked for, the likeliest first. A name alone is first one of
        the library's artists, playlists or stations, for which Music Assistant would look last."""
        said, kind = asked.said, asked.kind
        parts = BY.split(said)
        alone = len(parts) == 1
        sort = _SORT.match(said) if kind is None and alone else None
        looked: list[tuple[str, str]] = []
        if alone:
            if kind == "radio" or (kind is None and _STATION.search(said)):
                looked.append(("radio", said))
            if kind is None:
                kinds = ("playlist", "artist") if asked.mine else ("artist", "playlist")
                if asked.similar:
                    kinds = ("artist", "track")
                names = (said, sort.group(1)) if sort else (said,)
                looked += [(each, name) for name in names for each in kinds]
        for way in await asyncio.gather(*(self._in_library(to, *look) for look in looked)):
            if way is not None:
                yield way
        if asked.mine:
            yield Way(f"{asked.mine} {said}", f"{asked.mine} {said}", kind)
        if kind in _MADE and not alone:
            name = " by ".join(parts[:-1])
            yield Way(name, name, "track" if asked.similar else kind, parts[-1])
        if kind is None and alone and (asked.some or sort or asked.similar):
            for each in ("artist", "track") if asked.similar else ("playlist", "artist"):
                yield Way(said, said, each)
        if not asked.similar or kind is not None:
            yield Way(said, said, kind)

    async def _in_library(self, to: To, kind: str, said: str) -> Way | None:
        """What the library has of that name. A station needs only what was said of it: "Radio 4"
        is "BBC Radio 4"."""
        try:
            items = await self.library(
                to.player, to.context, kind, {"search": said, "limit": _LOOKED_AT}
            )
        except HomeAssistantError as err:
            self._host.logger.info("the library cannot be searched: %s", err)
            return None
        if found := next((item for item in items if same(said, item.name)), None):
            return found
        if kind == "artist":
            return next((item for item in items if alike(said, item.name)), None)
        if kind == "radio":
            with_it = [item for item in items if set(words(said)) <= set(words(item.name))]
            return min(with_it, key=lambda item: len(item.name), default=None)
        return None
