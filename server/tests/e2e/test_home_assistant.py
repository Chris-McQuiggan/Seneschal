"""The core against a real Home Assistant (ADR-021 point 3): set up as an administrator would,
then asked through its pipelines, by text, by audio and through a satellite.

Skipped unless `SENESCHAL_E2E_HA_URL` names a throwaway Home Assistant running
`home-assistant/configuration.yaml`; `scripts/ha_test.sh` starts one in a container. Never give it
a Home Assistant in use: the tests remove its Wyoming entries and its pipelines.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import aiohttp
import pytest
import pytest_asyncio

from seneschal.core.app import Core
from seneschal.core.config import CoreConfig, Seed
from tests.e2e.owner import Owner
from tests.e2e.satellite import FakeSatellite
from tests.fakes.wyoming_servers import FakeStt, FakeTts, tone
from tests.ports import free_port
from tests.test_admin_api import Api

HA_URL = os.environ.get("SENESCHAL_E2E_HA_URL", "").rstrip("/")
pytestmark = [
    pytest.mark.skipif(not HA_URL, reason="no throwaway Home Assistant in SENESCHAL_E2E_HA_URL"),
    pytest.mark.asyncio(loop_scope="module"),
]
LIGHT = "light.kitchen_lights"
BED = "light.bed_light"
PLAYER = "media_player.parlour_speaker"
BRAMBLEWICK_VOICE = "en_GB-vctk-medium"


@dataclass
class Home:
    core: Core
    api: Api
    owner: Owner
    satellite: FakeSatellite
    stt: FakeStt
    tts: FakeTts
    pipeline: str
    device: str

    async def outcome(self) -> str | None:
        """The last request's outcome key, from its trace."""
        await self.core.tracing.flush()
        return next(t for t in await self.core.tracing.recent() if t.name == "conversation").outcome

    async def ask(self, text: str, device: bool = False) -> tuple[str, str | None]:
        run = await self.owner.run(self.pipeline, text, self.device if device else None)
        return run.said, await self.outcome()

    async def home_assistant_says(self, text: str) -> str:
        """Home Assistant's own agent's words for the same request."""
        result = await self.owner.command(
            "conversation/process",
            text=text,
            agent_id="conversation.home_assistant",
            language="en-GB",
        )
        return str(result["response"]["speech"]["plain"]["speech"])


async def until[T](what: Callable[[], Awaitable[T]], seconds: float = 15) -> T:
    """The first true answer of `what`, asked again until then."""
    for _ in range(int(seconds / 0.1)):
        if found := await what():
            return found
        await asyncio.sleep(0.1)
    raise AssertionError(f"not in {seconds} s: {what}")


async def set_up_in_home_assistant(api: Api, owner: Owner) -> dict[str, Any]:
    """Run the panel's Set up in Home Assistant; its report."""
    status, started = await api.call(
        "POST", "/api/admin/ha-setup/start", {"ha_url": HA_URL, "wyoming_host": "127.0.0.1"}
    )
    assert status == 200, started
    state, code = await owner.approve(started["authorize_url"])
    status, report = await api.call(
        "POST", "/api/admin/ha-setup/finish", {"state": state, "code": code}
    )
    assert status == 200, report
    return report


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def home(tmp_path_factory: pytest.TempPathFactory) -> AsyncIterator[Home]:
    root: Path = tmp_path_factory.mktemp("e2e")
    async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as http:
        owner = Owner(http, HA_URL)
        await owner.open()
        await owner.clear()
        kitchen = await owner.area("Kitchen")
        light = await owner.command("config/entity_registry/get", entity_id=LIGHT)
        await owner.command(
            "config/device_registry/update", device_id=light["device_id"], area_id=kitchen
        )
        satellite = await FakeSatellite().start()
        port = int(satellite.uri.rsplit(":", 1)[1])
        entry = await owner.add_wyoming(port)
        devices = await owner.command("config/device_registry/list")
        device = next(str(d["id"]) for d in devices if entry in d["config_entries"])
        await owner.command("config/device_registry/update", device_id=device, area_id=kitchen)

        stt = await FakeStt().start()
        tts = await FakeTts(voices=("en_GB-cori-medium", BRAMBLEWICK_VOICE)).start()
        core = Core(
            CoreConfig(
                data_dir=root / "data",
                http_host="127.0.0.1",
                http_port=free_port(),
                key_file=root / "keys" / "seneschal.key",
                seed=Seed(
                    ha_url=HA_URL,
                    ha_token=await owner.seneschal_token(),
                    announce=False,
                    stt_servers=(stt.uri,),
                    tts_servers=(tts.uri,),
                ),
            )
        )
        await core.start()
        assert await core.ha.wait_connected(30), core.ha.last_error
        api = Api(core, None, http)  # pyright: ignore[reportArgumentType]
        await api.set_up()
        report = await set_up_in_home_assistant(api, owner)
        [character] = report["characters"]
        assert (character["entry"], character["pipeline"]) == ("added", "created"), report
        assert report["revoked"]
        pipeline = core.ha_setup.state.pipelines[character["character_id"]]
        await owner.command("assist_pipeline/pipeline/set_preferred", pipeline_id=pipeline)
        yield Home(core, api, owner, satellite, stt, tts, pipeline, device)
        await core.stop()
        await owner.clear()
        await owner.close()
        await satellite.close()
        await stt.close()
        await tts.close()


async def test_the_character_words_a_command_home_assistant_carries_out(home: Home) -> None:
    await home.owner.act("light", "turn_on", LIGHT)
    plain = await home.home_assistant_says("turn on the kitchen lights")
    said, outcome = await home.ask("turn off the kitchen lights")
    assert (await home.owner.state(LIGHT))["state"] == "off"
    assert outcome == "core.ha.done.turned_off"
    assert said != await home.home_assistant_says("turn off the kitchen lights")
    said, outcome = await home.ask("turn on the kitchen lights")
    assert (await home.owner.state(LIGHT))["state"] == "on"
    assert (outcome, said != plain) == ("core.ha.done.turned_on", True)


async def test_what_home_assistant_did_without_naming_it_is_said_in_a_line(home: Home) -> None:
    # A name that was heard wrongly is for its looser matching, which does not say what it did.
    said, outcome = await home.ask("dim the kitchin lights to 20 percent")
    assert outcome == "core.ha.done.other", said
    assert said.startswith("Brightness set")
    assert said != "Brightness set"


async def test_it_is_what_home_assistant_acted_on(home: Home) -> None:
    first = await home.owner.run(home.pipeline, "turn on the bed light")
    before = (await home.owner.state(BED))["attributes"]["brightness"]
    for text, outcome, state in (
        ("a bit dimmer", "core.devices.dimmer", "on"),
        ("undo that", "core.devices.undone", "on"),
        ("turn it off", "core.devices.off", "off"),
    ):
        said = await home.owner.run(home.pipeline, text, conversation=first.conversation)
        assert await home.outcome() == outcome, said.said
        light = await home.owner.state(BED)
        assert light["state"] == state
        if outcome == "core.devices.dimmer":
            assert light["attributes"]["brightness"] < before
        elif state == "on":
            assert light["attributes"]["brightness"] == before


async def test_what_home_assistant_could_misread_does_nothing(home: Home) -> None:
    await home.owner.act("light", "turn_off", BED)
    for text, key in (
        ("don't turn on the bed light", "core.ha.left_alone"),
        ("turn on the bed light at seven", "core.ha.no_match.later"),
        ("turn on the bed light when I get home", "core.ha.no_match.rule"),
        ("who turned on the bed light", "core.ha.no_match.question"),
    ):
        said, outcome = await home.ask(text)
        assert outcome == key, (text, said)
        assert (await home.owner.state(BED))["state"] == "off", text
    # Its own agent passes over the word that matters. Should it learn better, this can go.
    await home.home_assistant_says("don't turn on the bed light")
    assert (await home.owner.state(BED))["state"] == "on"


async def test_a_request_is_put_in_words_home_assistant_has(home: Home) -> None:
    """And in as many parts as it has."""

    async def lit(*lights: str) -> list[bool]:
        return [(await home.owner.state(light))["state"] == "on" for light in lights]

    await home.owner.act("light", "turn_off", LIGHT)
    await home.owner.act("light", "turn_off", BED)
    said, outcome = await home.ask("put the bed light on right now Isabeau")
    assert (outcome, await lit(BED)) == ("core.ha.done.turned_on", [True]), said
    said, outcome = await home.ask("turn on the kitchen lights and kill the bed light")
    assert (outcome, await lit(LIGHT, BED)) == ("core.ha.done.other", [True, False]), said
    said, outcome = await home.ask("turn off the kitchen lights and the disco ball")
    assert (outcome, await lit(LIGHT)) == ("core.ha.partly_done", [False]), said
    assert "disco ball" in said
    said, outcome = await home.ask("did I leave the kitchen lights on")
    assert outcome is not None
    assert outcome.startswith("core.ha.query_answer"), said
    said, outcome = await home.ask("turn on the bed light in half an hour", device=True)
    assert (outcome, await lit(BED)) == ("core.ha.done.later", [False]), said


async def test_the_character_answers_questions_about_the_home(home: Home) -> None:
    await home.owner.act("light", "turn_on", LIGHT)
    said, outcome = await home.ask("is the kitchen light on")
    assert outcome == "core.ha.query_answer.other", said  # its looser matching answers this one
    assert "Yes, Kitchen Lights" in said
    said, outcome = await home.ask("is the bed light on")
    assert outcome in {"core.ha.query_answer.yes", "core.ha.query_answer.no"}, said
    said, outcome = await home.ask("how many lights are on")
    assert outcome == "core.ha.query_answer.count", said


async def test_what_home_assistant_cannot_find_or_follow_is_said_in_character(home: Home) -> None:
    said, outcome = await home.ask("turn on the attic chandelier")
    assert outcome is not None
    assert outcome.startswith("core.ha.error.no_valid_targets"), (outcome, said)
    said, outcome = await home.ask("colourless green ideas sleep furiously")
    assert outcome == "core.ha.no_match", said


async def test_music_is_found_played_and_paused_in_character(home: Home) -> None:
    """Through the intents that any player able to search answers, Music Assistant's included."""
    said, outcome = await home.ask("play clair de lune on the parlour speaker")
    assert outcome == "core.ha.done.playing", said
    state = await home.owner.state(PLAYER)
    assert (state["state"], state["attributes"]["media_title"]) == ("playing", "Clair de Lune")
    for text, key in (
        ("set the parlour speaker volume to 20 percent", "volume_set"),
        ("skip to the next track on the parlour speaker", "next"),
        ("pause the parlour speaker", "paused"),
        ("resume the parlour speaker", "resumed"),
    ):
        said, outcome = await home.ask(text)
        assert outcome == f"core.ha.done.{key}", (text, said)


async def test_a_speaker_is_asked_for_the_same_as_a_display(home: Home) -> None:
    """In the satellite's room. Home Assistant knows no "a bit louder", and takes "volume five" for
    5 percent; a sentence of the administrator's own there comes first."""
    room = {"entity_id": PLAYER, "area_id": await home.owner.area("Kitchen")}
    await home.owner.command("config/entity_registry/update", **room)
    await home.ask("play clair de lune on the parlour speaker")
    for text, key, volume in (
        ("volume five", "volume_set", 0.5),
        ("a bit louder please", "volume_up", 0.6),
        ("turn the music down by 20 percent", "volume_down", 0.4),
        ("could you set the volume to 7 in the kitchen", "volume_set", 0.7),
    ):
        said, outcome = await home.ask(text, device=True)
        assert outcome == f"core.ha.done.{key}", (text, said)
        level = (await home.owner.state(PLAYER))["attributes"]["volume_level"]
        assert level == pytest.approx(volume), text
    for text, key, state in (
        ("turn off the music", "paused", "paused"),
        ("carry on", "resumed", "playing"),
        ("pause the music", "paused", "paused"),
        ("play the music again", "resumed", "playing"),
    ):
        said, outcome = await home.ask(text, device=True)
        assert outcome == f"core.ha.done.{key}", (text, said)
        assert (await home.owner.state(PLAYER))["state"] == state, text
    await home.owner.act("light", "turn_off", BED)
    said, _ = await home.ask("crank it up", device=True)
    assert (await home.owner.state(BED))["state"] == "on", said
    assert (await home.owner.state(PLAYER))["attributes"]["volume_level"] == pytest.approx(0.7)


async def test_a_phrase_of_the_administrators_is_answered_in_character(home: Home) -> None:
    async def check(means: str) -> dict[str, Any]:
        status, out = await home.api.call("POST", "/api/admin/phrases/check", {"means": means})
        assert status == 200, out
        [says] = out["home_assistant"]
        return says

    says = await check("turn off the kitchen lights")
    assert (says["status"], says["source"], says["intent"]) == (
        "understood",
        "builtin",
        "HassTurnOff",
    )
    says = await check("turn on the {name}")
    assert (says["status"], says["intent"]) == ("understood", "HassTurnOn"), says
    says = await check("set the kitchen brightness to {level} percent")
    assert (says["status"], says["intent"]) == ("understood", "HassLightSet"), says
    says = await check("hoover the kitchen")
    assert (says["status"], says["asks"]) == ("understood", "vacuum the kitchen"), says
    says = await check("turn on the attic chandelier")
    assert (says["status"], says["unknown"]) == ("kept", {"name": "attic chandelier"}), says
    says = await check("colourless green ideas sleep furiously")
    assert (says["status"], says["instead"]) == ("kept", "core.ha.no_match"), says

    given = [
        {"says": ["time for bed"], "means": "turn off the kitchen lights"},
        {"says": ["engage the {name}"], "means": "turn on the {name}"},
    ]
    status, out = await home.api.call("PUT", "/api/admin/phrases", {"phrases": given})
    assert status == 200, out
    await home.owner.act("light", "turn_on", LIGHT)
    said, outcome = await home.ask("time for bed")
    assert outcome == "core.ha.done.turned_off", said
    assert (await home.owner.state(LIGHT))["state"] == "off"
    said, outcome = await home.ask("engage the kitchen lights")
    assert outcome == "core.ha.done.turned_on", said
    assert (await home.owner.state(LIGHT))["state"] == "on"
    await home.api.call("PUT", "/api/admin/phrases", {"phrases": []})


async def test_seneschals_own_skills_answer(home: Home) -> None:
    said, outcome = await home.ask("what is two plus two")
    assert outcome == "core.maths.result", said
    assert "four" in said.lower() or "4" in said


async def test_several_requests_in_one_sentence_are_each_answered(home: Home) -> None:
    """By Home Assistant and by Seneschal's own skills, once all of it is understood."""

    async def lit() -> bool:
        return (await home.owner.state(LIGHT))["state"] == "on"

    await home.owner.act("light", "turn_off", LIGHT)
    said, outcome = await home.ask("turn on the kitchen lights and what is two plus two")
    assert (outcome, await lit()) == ("core.maths.result", True), said
    assert "four" in said.lower() or "4" in said
    said, outcome = await home.ask("what is two plus two and turn off the kitchen lights")
    assert (outcome, await lit()) == ("core.ha.done.turned_off", False), said
    assert "four" in said.lower() or "4" in said
    said, outcome = await home.ask(
        "what is two plus two and turn on the kitchen lights, never mind"
    )
    assert (outcome, await lit()) == ("core.ask.cancelled", False), said


async def test_a_spoken_request_goes_from_audio_to_speech(home: Home) -> None:
    home.stt.transcript = "turn off the kitchen lights"
    run = await home.owner.run(home.pipeline, tone(600))
    assert run.heard == home.stt.transcript
    assert (await home.owner.state(LIGHT))["state"] == "off"
    assert await home.owner.speech(run)
    assert run.said in home.tts.texts


async def test_a_satellite_hears_the_character(home: Home) -> None:
    await asyncio.wait_for(home.satellite.ready.wait(), 30)
    home.stt.transcript = "turn on the lights"  # the satellite's room, unnamed
    await home.owner.act("light", "turn_off", LIGHT)
    assert await home.satellite.say(tone(600))
    assert (await home.owner.state(LIGHT))["state"] == "on"
    assert await home.outcome() == "core.ha.done.turned_on"


async def test_timers_live_in_home_assistants_lists(home: Home) -> None:
    said, outcome = await home.ask("set a timer in the kitchen for ten minutes")
    assert outcome == "core.timer.started", said

    async def told() -> bool:
        return bool(home.satellite.timers)

    await until(told)
    assert home.satellite.timers[0].total_seconds == 600
    said, outcome = await home.ask("how long is left on my timer", device=True)
    assert outcome == "core.ha.query_answer.timer", said
    # Another room's, by its name.
    said, outcome = await home.ask("how long is left on the kitchen timer")
    assert outcome == "core.ha.query_answer.timer", said
    # Without a room or a device, the character asks which room, and the answer starts it.
    run = await home.owner.run(home.pipeline, "set a timer for five minutes")
    assert (await home.outcome(), run.listening) == ("core.ask.room", True)


async def test_a_conversation_about_timers(home: Home) -> None:
    """Home Assistant does it all to the timer that is meant, on its satellite's own list."""
    entities = await home.owner.command("config/entity_registry/list")
    [timer_list] = [
        e["entity_id"]
        for e in entities
        if e["device_id"] == home.device and e["entity_id"].startswith("timer_list.")
    ]

    async def running() -> list[str]:
        answer = await home.owner.command("timer_list/item/list", entity_id=timer_list)
        return sorted(
            f"{t['name'] or 'timer'} {round(t['remaining'] / 60)} {t['status']}"
            for t in answer["timers"]
            if t["status"] in {"active", "paused"}
        )

    async def say(text: str) -> str | None:
        await home.owner.run(home.pipeline, text, home.device, "about-timers")
        return await home.outcome()

    await say("cancel all timers")
    assert await running() == []
    done, asked = "core.ha.done.timer_", "core.timer."
    for said, outcome, left in (
        ("set a timer for ten minutes", f"{done}started", ["timer 10 active"]),
        ("no, fifteen", f"{done}started", ["timer 15 active"]),
        ("set a 5-minute pasta timer", f"{done}started", ["pasta 5 active", "timer 15 active"]),
        ("pause it", f"{done}paused", ["pasta 5 paused", "timer 15 active"]),
        ("cancel the other one", f"{done}cancelled", ["pasta 5 paused"]),
        ("undo that", f"{done}started", ["pasta 5 paused", "timer 15 active"]),
        ("resume the pasta timer", f"{done}resumed", ["pasta 5 active", "timer 15 active"]),
        ("add two minutes", f"{done}changed", ["pasta 7 active", "timer 15 active"]),
        ("how long is left", f"{asked}left", ["pasta 7 active", "timer 15 active"]),
        ("is the pasta ready", "core.ha.query_answer.timer", ["pasta 7 active", "timer 15 active"]),
        ("cancel the rice timer", f"{asked}not_found", ["pasta 7 active", "timer 15 active"]),
        ("cancel a timer", f"{asked}which", ["pasta 7 active", "timer 15 active"]),
        ("the pasta one", f"{done}cancelled", ["timer 15 active"]),
        ("cancel all timers", f"{done}cancelled", []),
        # Several in one sentence are "them".
        (
            "set timers for five and ten minutes",
            f"{done}started",
            ["timer 10 active", "timer 5 active"],
        ),
        ("pause them", f"{done}paused", ["timer 10 paused", "timer 5 paused"]),
        ("cancel the five minute timer and the other one", f"{done}cancelled", []),
    ):
        assert (said, await say(said), await running()) == (said, outcome, left)


async def test_a_message_is_said_on_the_rooms_satellite(home: Home) -> None:
    await asyncio.wait_for(home.satellite.ready.wait(), 30)
    home.satellite.audio.clear()
    home.satellite.played.clear()
    said, outcome = await home.ask("tell the kitchen dinner is ready")
    assert outcome == "core.calls.told", said
    await asyncio.wait_for(home.satellite.played.wait(), 30)
    assert home.satellite.audio
    assert any("dinner is ready" in text for text in home.tts.texts)


async def test_a_timer_also_rings_in_another_room(home: Home) -> None:
    """A Wyoming satellite has no ringing switch, so the words are repeated until someone asks
    for quiet."""
    study = await home.owner.area("Study")
    other = await FakeSatellite(name="Study satellite").start()
    entry = await home.owner.add_wyoming(int(other.uri.rsplit(":", 1)[1]))
    try:
        devices = await home.owner.command("config/device_registry/list")
        device = next(str(d["id"]) for d in devices if entry in d["config_entries"])
        await home.owner.command("config/device_registry/update", device_id=device, area_id=study)
        await asyncio.wait_for(other.ready.wait(), 30)

        async def known() -> bool:
            return any(s.area_id == study for s in home.core.rooms.satellite_places())

        await until(known)
        before = len(home.tts.texts)
        said, outcome = await home.ask(
            "set a five second egg timer in the kitchen and ring it in the study"
        )
        assert outcome == "core.timer.started_ringing", said
        assert "Study" in said

        async def finished() -> bool:  # the first sound is Home Assistant's chime
            # No character answers in the study, so the words are the core's own.
            return "The timer in the Kitchen has finished." in home.tts.texts[before:]

        try:
            await until(finished, 30)
        except AssertionError:
            pytest.fail(f"not said: {home.tts.texts[before:]}, {home.core.health()}")
        await asyncio.wait_for(other.played.wait(), 30)
        assert other.audio
        said, outcome = await home.ask("stop")
        assert outcome == "core.timer.silenced", said
    finally:
        # A server does not close while Home Assistant is connected to it.
        await home.owner.remove(entry)
        await other.close()


async def test_the_core_sees_its_pipeline_and_satellite(home: Home) -> None:
    status, devices = await home.api.call("GET", "/api/admin/satellites")
    assert status == 200, devices
    assert "Kitchen" in str(devices)
    health = str(home.core.health())
    assert "Prefer handling" not in health
    users = await home.owner.command("config/auth/list")
    mine = next(u for u in users if u["name"] == "Seneschal")
    assert mine["group_ids"] == ["system-users"]


async def test_a_second_character_answers_in_its_own_words_and_voice(home: Home) -> None:
    status, out = await home.api.call("POST", "/api/admin/shipped-characters/bramblewick")
    assert status == 201, out
    report = await set_up_in_home_assistant(home.api, home.owner)
    results = {c["character_id"]: c for c in report["characters"]}
    second = results["bramblewick"]
    assert (second["entry"], second["pipeline"]) == ("added", "created"), report
    pipelines = home.core.ha_setup.state.pipelines
    assert pipelines["isabeau"] == home.pipeline  # the first one's is left as it was
    said: dict[str, str] = {}
    for character, voice in (
        ("isabeau", "en_GB-cori-medium"),
        ("bramblewick", BRAMBLEWICK_VOICE),
    ):
        before = len(home.tts.texts)
        # No line of either answer to this is in the other's pack.
        run = await home.owner.run(pipelines[character], "who are you")
        assert await home.owner.speech(run)
        said[character] = run.said
        spoken = zip(home.tts.texts[before:], home.tts.asked[before:], strict=True)
        assert {asked for text, asked in spoken if text in run.said} == {voice}
    assert said["isabeau"] != said["bramblewick"]
