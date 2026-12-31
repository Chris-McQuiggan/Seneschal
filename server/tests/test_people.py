"""People, voice profiles and identification (design 7.3, 13): matching, the encrypted store,
enrolment, and a voice recognised end to end through a character endpoint."""

import asyncio
import json
import math
import struct
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, cast

import aiohttp
import pytest
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.handle import Handled

import seneschal_wire as wire
from seneschal.api import AudioFormat, PersonRef, Voice
from seneschal.core import app as core_app
from seneschal.core.app import Core
from seneschal.core.characters import Character, CharacterStore
from seneschal.core.config import CoreConfig, Seed
from seneschal.core.conversation import PENDING_S
from seneschal.core.identity import (
    MIN_SAMPLES,
    PROMPTS,
    SATELLITE_SAMPLES,
    EnrolmentError,
    Identity,
)
from seneschal.core.ledger import UtteranceLedger
from seneschal.core.metrics import Metrics, MetricsProcessor
from seneschal.core.people import (
    IdentitySettings,
    People,
    PeopleError,
    Profile,
    best_match,
    centroid,
    normalised,
)
from seneschal.core.schema import MIGRATIONS
from seneschal.core.storage import Database
from seneschal.core.tracing import Tracing
from seneschal.core.vault import Secrets, SecretsLocked
from seneschal.transports.companion import CompanionInfo, CompanionUnavailable
from seneschal_speaker_id.config import ServiceConfig
from seneschal_speaker_id.service import SpeakerIdService
from tests.fakes.home_assistant import TOKEN, FakeHomeAssistant
from tests.fakes.wyoming_servers import FakeStt, FakeTts
from tests.test_admin_api import PASSWORD, Api
from tests.test_core_wyoming import exchange, free_port

SETTINGS = IdentitySettings()

# Matching.


def test_a_centroid_is_the_normalised_mean() -> None:
    assert centroid([(2.0, 0.0), (0.0, 3.0)]) == pytest.approx((math.sqrt(0.5), math.sqrt(0.5)))
    with pytest.raises(ValueError, match="one size"):
        centroid([(1.0,), (1.0, 0.0)])
    with pytest.raises(ValueError, match="length"):
        normalised((0.0, 0.0))


def profile(person_id: str, *vector: float) -> Profile:
    return Profile(person_id, person_id.title(), "m", normalised(vector))


def test_a_match_needs_the_threshold_and_the_margin() -> None:
    people = [profile("sam", 1, 0, 0), profile("alex", 0, 1, 0)]
    clear = best_match((1, 0.1, 0), people, SETTINGS)
    assert (clear.person_id, clear.best_id) == ("sam", "sam")
    assert clear.score > 0.99
    # Between the two: neither is far enough ahead.
    between = best_match((1, 0.9, 0), people, SETTINGS)
    assert (between.person_id, between.best_id) == (None, "sam")
    # Like nobody.
    stranger = best_match((0, 0, 1), people, SETTINGS)
    assert stranger.person_id is None
    # One person: the margin is over nobody.
    alone = best_match((1, 0, 0), people[:1], SETTINGS)
    assert alone.person_id == "sam"
    # A profile of another size cannot be compared.
    assert best_match((1, 0), people, SETTINGS).best_id is None
    strict = IdentitySettings(threshold=0.999, margin=0.0)
    assert best_match((1, 0.1, 0), people, strict).person_id is None


# The store.


@pytest.fixture
async def store(tmp_path: Path) -> AsyncIterator[tuple[People, Secrets, Database]]:
    db = Database(tmp_path / "db.sqlite", MIGRATIONS)
    await db.open()
    vault = Secrets(db)
    await vault.unlock(tmp_path / "keys" / "key")
    yield People(db, vault), vault, db
    await db.close()


async def test_people_are_added_renamed_and_removed(
    store: tuple[People, Secrets, Database],
) -> None:
    people, _, db = store
    sam = await people.add(" Sam ")
    assert sam.name == "Sam"
    assert sam.id.startswith("p")
    assert len(sam.id) == 13
    with pytest.raises(PeopleError) as taken:
        await people.add("sam")
    assert taken.value.code == "name_taken"
    alex = await people.add("Alex")
    with pytest.raises(PeopleError):
        await people.rename(alex.id, "SAM")
    assert (await people.rename(alex.id, "Robin")).name == "Robin"
    assert [p.name for p in await people.all()] == ["Robin", "Sam"]
    await people.set_profile(sam.id, "m", (1.0, 0.0), 3)
    match = best_match((1.0, 0.0), await people.profiles("m"), SETTINGS)
    await people.record_score(match)
    assert len(await people.scores(sam.id)) == 1
    await people.delete(sam.id)
    assert await db.query("SELECT * FROM voice_profiles") == []
    assert await db.query("SELECT * FROM match_scores") == []
    for missing in (people.get, people.delete, people.forget_profile, people.scores):
        with pytest.raises(PeopleError) as caught:
            await missing(sam.id)
        assert caught.value.code == "not_found"
    with pytest.raises(PeopleError):
        await people.rename(sam.id, "Sam")


async def test_a_voice_profile_is_encrypted_and_bound_to_its_person(
    store: tuple[People, Secrets, Database], tmp_path: Path
) -> None:
    people, vault, db = store
    sam = await people.add("Sam")
    alex = await people.add("Alex")
    vector = (0.6, 0.8, 0.0)
    enrolled = await people.set_profile(sam.id, "m", vector, 4)
    assert (enrolled.model, enrolled.samples) == ("m", 4)
    assert enrolled.enrolled_ms is not None
    packed = struct.pack("<3f", *vector)
    assert packed not in (tmp_path / "db.sqlite").read_bytes()
    [found] = await people.profiles("m")
    assert found.centroid == pytest.approx(vector)
    assert found.name == "Sam"
    assert await people.profiles("another model") == []
    # Moved to another person's row, it no longer opens.
    await db.execute(
        "INSERT INTO voice_profiles SELECT ?, model, samples, sealed, updated_ms "
        "FROM voice_profiles WHERE person_id = ?",
        (alex.id, sam.id),
    )
    await people.rename(alex.id, "Alex")  # drops the cached profiles
    with pytest.raises(SecretsLocked):
        await people.profiles("m")
    await people.forget_profile(alex.id)
    assert (await people.forget_profile(sam.id)).model is None
    assert await people.profiles("m") == []
    vault._data_key = None  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(SecretsLocked):
        await people.set_profile(sam.id, "m", vector, 3)


async def test_scores_are_kept_for_30_days(store: tuple[People, Secrets, Database]) -> None:
    people, _, db = store
    sam = await people.add("Sam")
    await people.set_profile(sam.id, "m", (1.0, 0.0), 3)
    profiles = await people.profiles("m")
    await people.record_score(best_match((1.0, 0.0), profiles, SETTINGS))
    await people.record_score(best_match((0.2, 1.0), profiles, SETTINGS))
    await people.record_score(best_match((1.0, 0.0), [], SETTINGS))  # nobody to score
    scores = await people.scores(sam.id)
    assert sorted(s.accepted for s in scores) == [False, True]
    await db.execute("UPDATE match_scores SET at_ms = 0 WHERE accepted = 0")
    assert [s.accepted for s in await people.scores(sam.id)] == [True]
    await people.prune_scores()
    assert len(await db.query("SELECT * FROM match_scores")) == 1


# Identity, with a stand-in speaker ID service.


class Stream:
    def __init__(self, vector: tuple[float, ...] | None, fail: bool = False) -> None:
        self.vector = vector
        self.fail = fail
        self.fed = b""
        self.cancelled = False

    async def feed(self, pcm: bytes) -> None:
        if self.fail:
            raise CompanionUnavailable("gone")
        self.fed += pcm

    async def close(self) -> wire.Embedding:
        if self.vector is None:
            return wire.Embedding(too_short=True, speech_ms=100)
        return wire.Embedding(vector=self.vector, speech_ms=1500)

    async def cancel(self) -> None:
        self.cancelled = True


class Companions:
    def __init__(self) -> None:
        self.state: wire.State = "ok"
        self.model = "m"
        self.connected = True
        self.vectors: list[tuple[float, ...] | None] = []
        self.streams: list[Stream] = []
        self.fail_open = False

    def info(self, _kind: str) -> CompanionInfo | None:
        if not self.connected:
            return None
        status = wire.Status(state=self.state, model=self.model)
        return CompanionInfo("speaker_id", 1, "0", "x", 0, status)

    async def open_stream(
        self, _rate: int, _width: int, _channels: int, timeout_s: float = 5.0
    ) -> Stream:
        if self.fail_open:
            raise CompanionUnavailable("not ready")
        stream = Stream(self.vectors.pop(0) if self.vectors else (1.0, 0.0))
        self.streams.append(stream)
        return stream


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
async def identity(
    store: tuple[People, Secrets, Database],
) -> AsyncIterator[tuple[Identity, Companions, Clock]]:
    people, _, _ = store
    companions = Companions()
    clock = Clock()
    tasks: set[asyncio.Task[None]] = set()

    def spawn(work: Any) -> None:
        tasks.add(asyncio.create_task(work))

    found = Identity(
        people,
        cast(Any, companions),
        lambda: SETTINGS,
        spawn,
        ledger=UtteranceLedger(clock),
        clock=clock,
    )
    yield found, companions, clock
    await asyncio.gather(*tasks)


FMT = AudioFormat(rate=16000, width=2, channels=1)


async def enrol(identity: Identity, person_id: str, count: int = MIN_SAMPLES) -> None:
    for _ in range(count):
        assert (await identity.enrol_sample(person_id, b"\x01\x00" * 100, 16000, 1)).accepted
    await identity.finish_enrolment(person_id)


async def test_a_request_is_matched_and_joined_through_the_ledger(
    identity: tuple[Identity, Companions, Clock],
) -> None:
    found, companions, _ = identity
    sam = await found.people.add("Sam")
    await enrol(found, sam.id)
    companions.vectors = [(0.99, 0.05)]
    utterance = await found.listen("alpha", FMT)
    await utterance.feed(b"\x00\x01")
    utterance.heard("Turn on the light.")
    person = await found.person_for("alpha", "turn on the light", None)
    assert person == PersonRef(id=sam.id, name="Sam", source="voice")
    assert companions.streams[-1].fed == b"\x00\x01"
    [score] = await found.people.scores(sam.id)
    assert score.accepted


async def test_each_match_is_a_span_saying_only_its_result(
    store: tuple[People, Secrets, Database],
) -> None:
    people, _, db = store
    tracing = Tracing(db)
    metrics = Metrics(dict)
    tracing.add_processor(MetricsProcessor(lambda: metrics))
    companions = Companions()
    tasks: list[asyncio.Task[None]] = []
    found = Identity(
        people,
        cast(Any, companions),
        lambda: SETTINGS,
        lambda work: tasks.append(asyncio.create_task(work)),
        tracer=tracing.tracer,
    )
    sam = await people.add("Sam")
    await enrol(found, sam.id)
    companions.vectors = [(0.99, 0.05), (-1.0, 0.0), None]
    for _ in range(3):
        utterance = await found.listen("alpha", FMT)
        utterance.heard("Turn on the light.")
    await asyncio.gather(*tasks)
    await tracing.flush()
    outcomes: list[str] = []
    for summary in await tracing.recent():
        outcomes += [
            str(s.attributes["seneschal.outcome"]) for s in await tracing.spans(summary.trace_id)
        ]
    assert sorted(outcomes) == ["speaker.known", "speaker.too_short", "speaker.unknown"]
    text = metrics.exposition().decode()
    for result in ("known", "unknown", "too_short"):
        assert f'seneschal_speaker_results_total{{result="{result}"}} 1.0' in text
    assert "Sam" not in text
    assert sam.id not in text
    metrics.shutdown()
    tracing.shutdown()


async def test_an_unknown_voice_or_a_stalled_service_gives_nobody(
    identity: tuple[Identity, Companions, Clock],
) -> None:
    found, companions, _ = identity
    sam = await found.people.add("Sam")
    await enrol(found, sam.id)
    companions.vectors = [(0.0, 1.0), None]
    for text in ("one", "two"):
        utterance = await found.listen("alpha", FMT)
        utterance.heard(text)
        assert await found.person_for("alpha", text, None) is None
    # A failed feed still records the transcript, as unknown.
    utterance = await found.listen("alpha", FMT)
    companions.streams[-1].fail = True
    await utterance.feed(b"\x00\x00")
    utterance.heard("three")
    assert await found.person_for("alpha", "three", None) is None
    # An aborted utterance cancels its stream.
    utterance = await found.listen("alpha", FMT)
    await utterance.abort()
    assert companions.streams[-1].cancelled
    await utterance.abort()


@pytest.mark.parametrize("problem", ["down", "disconnected", "open fails"])
async def test_no_listening_while_speaker_id_is_not_ready(
    identity: tuple[Identity, Companions, Clock], problem: str
) -> None:
    found, companions, _ = identity
    if problem == "down":
        companions.state = "down"
    elif problem == "disconnected":
        companions.connected = False
    else:
        companions.fail_open = True
    # Its transcript still goes into the ledger, with the person unknown.
    utterance = await found.listen("alpha", FMT)
    await utterance.feed(b"\0\0")
    utterance.heard("what time is it")
    assert len(found.ledger) == 1
    assert await found.person_for("alpha", "what time is it", None) is None


async def test_a_follow_up_keeps_its_person_unless_a_match_replaces_them(
    identity: tuple[Identity, Companions, Clock],
) -> None:
    found, companions, clock = identity
    sam = await found.people.add("Sam")
    alex = await found.people.add("Alex")
    companions.vectors = [(1.0, 0.0)] * MIN_SAMPLES
    await enrol(found, sam.id)
    companions.vectors = [(0.0, 1.0)] * MIN_SAMPLES
    await enrol(found, alex.id)

    async def ask(text: str, vector: tuple[float, ...], conversation: str | None) -> str | None:
        companions.vectors = [vector]
        utterance = await found.listen("alpha", FMT)
        utterance.heard(text)
        person = await found.person_for("alpha", text, conversation)
        return None if person is None else person.name

    assert await ask("set a timer", (1.0, 0.0), "c1") == "Sam"
    assert await ask("yes", (0.7, 0.7), "c1") == "Sam"  # weak: kept
    assert await ask("no", (0.0, 1.0), "c1") == "Alex"  # confident: replaced
    assert await found.person_for("alpha", "never heard", "c1") == PersonRef(
        id=alex.id, name="Alex", source="voice"
    )
    assert await ask("yes", (0.7, 0.7), "c2") is None
    clock.now += 301
    assert await found.person_for("alpha", "later", "c1") is None
    assert await ask("again", (0.0, 1.0), "c3") == "Alex"
    found.forget(alex.id)
    assert await found.person_for("alpha", "after removal", "c3") is None


async def test_enrolment_needs_enough_usable_recordings(
    identity: tuple[Identity, Companions, Clock],
) -> None:
    found, companions, _ = identity
    sam = await found.people.add("Sam")
    companions.vectors = [None]
    short = await found.enrol_sample(sam.id, b"\x00\x00", 16000, 1)
    assert (short.accepted, short.samples) == (False, 0)
    with pytest.raises(EnrolmentError) as caught:
        await found.finish_enrolment(sam.id)
    assert caught.value.code == "not_enough_samples"
    with pytest.raises(EnrolmentError) as too_long:
        await found.enrol_sample(sam.id, bytes(21 * 16000 * 2), 16000, 1)
    assert too_long.value.code == "sample_too_long"
    for n in range(1, 11):
        assert (await found.enrol_sample(sam.id, b"\x01\x00", 16000, 1)).samples == n
    assert found.enrolment(sam.id) == 10
    with pytest.raises(EnrolmentError) as enough:
        await found.enrol_sample(sam.id, b"\x01\x00", 16000, 1)
    assert enough.value.code == "enough_samples"
    found.cancel_enrolment(sam.id)
    assert found.enrolment(sam.id) == 0
    with pytest.raises(PeopleError):
        await found.enrol_sample("pnobody000000", b"\x01\x00", 16000, 1)


async def test_enrolment_starts_again_when_the_model_changes(
    identity: tuple[Identity, Companions, Clock],
) -> None:
    found, companions, _ = identity
    sam = await found.people.add("Sam")
    for _ in range(MIN_SAMPLES):
        await found.enrol_sample(sam.id, b"\x01\x00", 16000, 1)
    companions.model = "other"
    with pytest.raises(EnrolmentError) as changed:
        await found.finish_enrolment(sam.id)
    assert changed.value.code == "model_changed"
    assert (await found.enrol_sample(sam.id, b"\x01\x00", 16000, 1)).samples == 1
    companions.state = "down"
    with pytest.raises(EnrolmentError) as down:
        await found.enrol_sample(sam.id, b"\x01\x00", 16000, 1)
    assert down.value.code == "speaker_id_unavailable"
    companions.state = "ok"
    companions.fail_open = True
    with pytest.raises(EnrolmentError):
        await found.enrol_sample(sam.id, b"\x01\x00", 16000, 1)


async def test_a_profile_from_another_model_matches_nobody(
    identity: tuple[Identity, Companions, Clock],
) -> None:
    found, companions, _ = identity
    sam = await found.people.add("Sam")
    await enrol(found, sam.id)
    companions.model = "newer"
    assert await found.identify((1.0, 0.0)) is None
    companions.connected = False
    assert await found.identify((1.0, 0.0)) is None


# End to end: a voice enrolled in the panel, recognised through a character endpoint.


class ByteEmbedder:
    """Stands in for the speaker model: audio of one repeated byte is one voice."""

    def embed(self, pcm: bytes, rate: int, channels: int) -> tuple[list[float] | None, int]:
        if len(pcm) < 64:
            return None, 0
        vector = [0.0] * 8
        vector[pcm[0] % 8] = 1.0
        vector[(pcm[0] + 1) % 8] = 0.1
        return vector, len(pcm) * 1000 // (rate * 2 * channels)


class World:
    def __init__(self, api: Api, stt: FakeStt, service: SpeakerIdService) -> None:
        self.api = api
        self.stt = stt
        self.service = service

    @property
    def core(self) -> Core:
        return self.api.core

    @property
    def port(self) -> int:
        return self.core.endpoints[0].port

    async def upload(self, person_id: str, pcm: bytes, rate: int = 16000) -> tuple[int, Any]:
        async with self.api.http.post(
            f"{self.api.base}/api/admin/people/{person_id}/samples?rate={rate}",
            data=pcm,
            headers={"Content-Type": "application/octet-stream", "X-CSRF-Token": self.api.csrf},
            ssl=False,
        ) as r:
            return r.status, await r.json()

    async def say(
        self, voice: int, text: str, conversation: str = "c1", device: str | None = None
    ) -> str:
        self.stt.transcript = text
        audio = bytes([voice]) * 3200
        out = await exchange(
            self.port,
            Transcribe(language="en").event(),
            AudioStart(rate=16000, width=2, channels=1).event(),
            *[
                AudioChunk(rate=16000, width=2, channels=1, audio=audio[i : i + 800]).event()
                for i in range(0, len(audio), 800)
            ],
            AudioStop().event(),
        )
        transcript = Transcript.from_event(out[-1]).text
        conv = Transcript(text=transcript, language="en").event()
        assert conv.data is not None
        conv.data["context"] = {"conversation_id": conversation}
        if device is not None:
            conv.data["context"]["device_id"] = device
        [handled] = await exchange(self.port, conv)
        return Handled.from_event(handled).text or ""


@pytest.fixture
async def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[World]:
    monkeypatch.setattr(core_app, "PANEL_DIR", None)
    ha = FakeHomeAssistant()
    await ha.start()
    ha.handlers["subscribe_events"] = lambda _msg: None
    ha.handlers["conversation/process"] = lambda msg: {
        "response": {
            "response_type": "action_done",
            "speech": {"plain": {"speech": ""}},
            "data": {"success": [], "failed": []},
        },
        "conversation_id": msg["conversation_id"],
    }
    stt = await FakeStt().start()
    tts = await FakeTts(voices=("en_GB-test-medium",)).start()
    store = CharacterStore(tmp_path / "data" / "characters")
    store.save(
        Character(id="alpha", name="Alpha", port=free_port(), voice=Voice(name="en_GB-test-medium"))
    )
    packs = tmp_path / "data" / "characters" / "alpha" / "packs"
    packs.mkdir()
    (packs / "en.json").write_text(
        json.dumps(
            {
                "core.ha.done": [
                    {"say": "Done, {person}."},
                    {"when": "person == none", "say": "Done."},
                ]
            }
        )
    )
    config = CoreConfig(
        data_dir=tmp_path / "data",
        http_host="127.0.0.1",
        http_port=free_port(),
        key_file=tmp_path / "keys" / "seneschal.key",
        pairing_dir=tmp_path / "pairing",
        seed=Seed(
            ha_url=ha.url,
            ha_token=TOKEN,
            stt_servers=(stt.uri,),
            tts_servers=(tts.uri,),
            announce=False,
        ),
    )
    core = Core(config)
    await core.start()
    service = SpeakerIdService(
        ServiceConfig(
            core_url=f"wss://127.0.0.1:{config.http_port}",
            pairing_file=tmp_path / "pairing" / "speaker_id.json",
        ),
        ByteEmbedder,
    )
    await service.set_status(wire.Status(state="ok", model="test-model"))
    task = asyncio.create_task(service.run())
    await asyncio.wait_for(service.connected.wait(), 5)
    jar = aiohttp.CookieJar(unsafe=True)
    async with aiohttp.ClientSession(cookie_jar=jar) as http:
        api = Api(core, ha, http)
        await api.set_up()
        yield World(api, stt, service)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await core.stop()
    await ha.close()
    await stt.close()
    await tts.close()


async def test_a_person_enrolled_in_the_panel_is_greeted_by_name(world: World) -> None:
    api = world.api
    status, sam = await api.call("POST", "/api/admin/people", {"name": "Sam"})
    assert status == 201
    status, data = await api.call("GET", "/api/admin/people")
    assert data["model"] == "test-model"
    assert data["settings"] == {"threshold": 0.45, "margin": 0.1}
    status, short = await world.upload(sam["id"], b"\x01" * 10)
    assert (status, short["accepted"]) == (200, False)
    status, early = await api.call("POST", f"/api/admin/people/{sam['id']}/enrolment")
    assert (status, early["error"]["code"]) == (409, "not_enough_samples")
    for n in range(1, MIN_SAMPLES + 1):
        status, sample = await world.upload(sam["id"], b"\x01" * 6400)
        assert (status, sample) == (200, {"accepted": True, "speech_ms": 200, "samples": n})
    _, data = await api.call("GET", "/api/admin/people")
    assert data["people"][0]["pending_samples"] == MIN_SAMPLES
    status, enrolled = await api.call("POST", f"/api/admin/people/{sam['id']}/enrolment")
    assert (status, enrolled["model"], enrolled["samples"]) == (200, "test-model", MIN_SAMPLES)

    assert await world.say(1, "turn on the light") == "Done, Sam."
    assert await world.say(5, "turn off the light", "c2") == "Done."
    # A follow-up in Sam's conversation keeps Sam when the voice matches nobody.
    assert await world.say(5, "and the fan") == "Done, Sam."
    _, scores = await api.call("GET", f"/api/admin/people/{sam['id']}/scores")
    assert [s["accepted"] for s in scores][-1] is True
    assert all(set(s) == {"at_ms", "score", "margin", "accepted"} for s in scores)

    _, audit = await api.call("GET", "/api/admin/audit")
    actions = json.dumps(audit)
    assert "person.add" in actions
    assert "person.enrol" in actions
    assert "Sam" not in actions


async def test_people_are_managed_in_the_panel(world: World) -> None:
    api = world.api
    _, sam = await api.call("POST", "/api/admin/people", {"name": "Sam"})
    assert (await api.call("POST", "/api/admin/people", {"name": "sam"}))[0] == 409
    assert (await api.call("POST", "/api/admin/people", {"name": " "}))[0] == 422
    status, renamed = await api.call("PUT", f"/api/admin/people/{sam['id']}", {"name": "Sammy"})
    assert (status, renamed["name"]) == (200, "Sammy")
    for _ in range(MIN_SAMPLES):
        await world.upload(sam["id"], b"\x01" * 6400)
    assert (await api.call("DELETE", f"/api/admin/people/{sam['id']}/enrolment"))[0] == 204
    _, data = await api.call("GET", "/api/admin/people")
    assert data["people"][0]["pending_samples"] == 0
    for _ in range(MIN_SAMPLES):
        await world.upload(sam["id"], b"\x01" * 6400)
    await api.call("POST", f"/api/admin/people/{sam['id']}/enrolment")
    status, forgotten = await api.call("DELETE", f"/api/admin/people/{sam['id']}/profile")
    assert (status, forgotten["model"]) == (200, None)
    assert await world.say(1, "turn on the light") == "Done."
    status, settings = await api.call(
        "PUT", "/api/admin/settings/identity", {"threshold": 0.6, "margin": 0.2}
    )
    assert (status, world.core.identity_settings.threshold) == (200, 0.6)
    assert settings == {"threshold": 0.6, "margin": 0.2}
    assert (await api.call("DELETE", f"/api/admin/people/{sam['id']}"))[0] == 204
    assert (await api.call("GET", f"/api/admin/people/{sam['id']}/scores"))[0] == 404


@pytest.mark.parametrize(
    ("query", "content_type", "status"),
    [
        ("rate=16000", "audio/wav", 415),
        ("rate=fast", "application/octet-stream", 422),
        ("rate=96000", "application/octet-stream", 422),
        ("rate=16000&channels=3", "application/octet-stream", 422),
    ],
)
async def test_an_enrolment_recording_must_be_raw_pcm(
    world: World, query: str, content_type: str, status: int
) -> None:
    _, sam = await world.api.call("POST", "/api/admin/people", {"name": "Sam"})
    async with world.api.http.post(
        f"{world.api.base}/api/admin/people/{sam['id']}/samples?{query}",
        data=b"\x00" * 100,
        headers={"Content-Type": content_type, "X-CSRF-Token": world.api.csrf},
        ssl=False,
    ) as r:
        assert r.status == status


async def test_enrolment_says_when_speaker_id_is_not_ready(world: World) -> None:
    _, sam = await world.api.call("POST", "/api/admin/people", {"name": "Sam"})
    await world.service.set_status(wire.Status(state="down", reason="loading", model="m"))
    for _ in range(100):
        if world.core.identity.current_model() is None:
            break
        await asyncio.sleep(0.02)
    _, data = await world.api.call("GET", "/api/admin/people")
    assert data["model"] is None
    status, body = await world.upload(sam["id"], b"\x01" * 6400)
    assert (status, body["error"]["code"]) == (503, "speaker_id_unavailable")


async def test_a_request_with_no_transcript_leaves_nothing_in_the_ledger(world: World) -> None:
    world.stt.transcript = ""
    out = await exchange(
        world.port,
        Transcribe(language="en").event(),
        AudioStart(rate=16000, width=2, channels=1).event(),
        AudioChunk(rate=16000, width=2, channels=1, audio=b"\x01" * 3200).event(),
        AudioStop().event(),
    )
    assert Transcript.from_event(out[-1]).text == ""
    assert len(world.core.identity.ledger) == 0


# Enrolment through a satellite, children, and export (design 7.3, 13).


async def test_a_voice_is_enrolled_by_talking_to_a_satellite(world: World) -> None:
    api = world.api
    _, sam = await api.call("POST", "/api/admin/people", {"name": "Sam"})
    status, started = await api.call(
        "POST", f"/api/admin/people/{sam['id']}/enrolment/start", {"satellite": "dev-hall"}
    )
    assert (status, started["enrolling_satellite"], started["prompt"]) == (
        200,
        "dev-hall",
        PROMPTS[0],
    )
    # Another satellite, and another person, are not part of it.
    assert await world.say(2, PROMPTS[0], "c9", device="dev-kitchen") == "Done."
    _, alex = await api.call("POST", "/api/admin/people", {"name": "Alex"})
    status, busy = await api.call(
        "POST", f"/api/admin/people/{alex['id']}/enrolment/start", {"satellite": "dev-hall"}
    )
    assert (status, busy["error"]["code"]) == (409, "satellite_busy")
    # A sentence that is not the prompt is asked for again.
    again = await world.say(1, "what's the weather", "c2", device="dev-hall")
    assert again == f"Sorry, I didn't get that. Please say: {PROMPTS[0]}"
    for n in range(SATELLITE_SAMPLES - 1):
        said = await world.say(1, PROMPTS[n].rstrip("."), "c2", device="dev-hall")
        assert said == f"Thank you. Next, please say: {PROMPTS[n + 1]}"
    _, data = await api.call("GET", "/api/admin/people")
    sams = next(p for p in data["people"] if p["person"]["id"] == sam["id"])
    assert sams["pending_samples"] == SATELLITE_SAMPLES - 1
    assert data["prompts"] == list(PROMPTS)
    assert data["satellite_samples"] == SATELLITE_SAMPLES
    last = PROMPTS[SATELLITE_SAMPLES - 1]
    assert await world.say(1, last, "c2", device="dev-hall") == (
        "Thank you, Sam. I'll know your voice now."
    )
    # Enrolled: the satellite answers requests again, and knows the voice.
    assert await world.say(1, "turn on the light", "c3", device="dev-hall") == "Done, Sam."
    _, data = await api.call("GET", "/api/admin/people")
    sams = next(p for p in data["people"] if p["person"]["id"] == sam["id"])
    assert (sams["person"]["samples"], sams["enrolling_satellite"]) == (SATELLITE_SAMPLES, None)


async def test_enrolment_through_a_satellite_can_be_ended_by_voice(
    identity: tuple[Identity, Companions, Clock],
) -> None:
    found, _, _ = identity
    sam = await found.people.add("Sam")
    await found.start_enrolment(sam.id, satellite="dev-hall")
    turn = await found.turn("alpha", "Stop.", "c1", "dev-hall")
    assert turn.outcome is not None
    assert (turn.outcome.key, turn.outcome.continue_conversation) == ("core.ask.cancelled", False)
    assert found.enrolment_state(sam.id) is None
    assert (await found.turn("alpha", "turn on the light", "c1", "dev-hall")).outcome is None


async def test_a_satellite_sentence_needs_a_voice_to_embed(
    identity: tuple[Identity, Companions, Clock],
) -> None:
    found, companions, _ = identity
    sam = await found.people.add("Sam")
    await found.start_enrolment(sam.id, satellite="dev-hall")
    companions.vectors = [None]  # too short to embed
    utterance = await found.listen("alpha", FMT)
    utterance.heard(PROMPTS[0])
    turn = await found.turn("alpha", PROMPTS[0], "c1", "dev-hall")
    assert turn.outcome is not None
    assert turn.outcome.key == "core.enrolment.again"
    assert turn.outcome.continue_conversation
    # Nothing heard by speech-to-text at all.
    turn = await found.turn("alpha", "never heard", "c1", "dev-hall")
    assert turn.outcome is not None
    assert turn.outcome.key == "core.enrolment.again"
    # Outside satellite enrolment, no embedding is kept on a ledger entry.
    found.cancel_enrolment(sam.id)
    companions.vectors = [(1.0, 0.0)]
    utterance = await found.listen("alpha", FMT)
    utterance.heard("hello")
    entry = await found.ledger.take("alpha", "hello")
    assert entry is not None
    assert entry.embedding is None


async def test_a_child_is_enrolled_only_once_an_administrator_confirms(world: World) -> None:
    api = world.api
    status, kid = await api.call("POST", "/api/admin/people", {"name": "Kit", "child": True})
    assert (status, kid["child"]) == (201, True)
    start = f"/api/admin/people/{kid['id']}/enrolment/start"
    status, refused = await api.call("POST", start, {})
    assert (status, refused["error"]["code"]) == (403, "confirmation_needed")
    status, body = await world.upload(kid["id"], b"\x01" * 6400)
    assert (status, body["error"]["code"]) == (403, "confirmation_needed")
    status, wrong = await api.call("POST", start, {"password": "not it"})
    assert (status, wrong["error"]["code"]) == (403, "password_wrong")
    status, _ = await api.call("POST", start, {"password": PASSWORD})
    assert status == 200
    for _ in range(MIN_SAMPLES):
        assert (await world.upload(kid["id"], b"\x01" * 6400))[0] == 200
    status, enrolled = await api.call("POST", f"/api/admin/people/{kid['id']}/enrolment")
    assert (status, enrolled["samples"]) == (200, MIN_SAMPLES)
    _, audit = await api.call("GET", "/api/admin/audit")
    assert "child_confirmed" in json.dumps(audit)
    # Marking someone as a child, or no longer one, is a rename.
    status, grown = await api.call(
        "PUT", f"/api/admin/people/{kid['id']}", {"name": "Kit", "child": False}
    )
    assert (status, grown["child"]) == (200, False)


async def test_a_person_can_take_away_what_is_kept_about_them(world: World) -> None:
    api = world.api
    _, sam = await api.call("POST", "/api/admin/people", {"name": "Sam"})
    status, empty = await api.call("GET", f"/api/admin/people/{sam['id']}/export")
    assert (status, empty["voice_profile"], empty["match_scores"]) == (200, None, [])
    for _ in range(MIN_SAMPLES):
        await world.upload(sam["id"], b"\x01" * 6400)
    await api.call("POST", f"/api/admin/people/{sam['id']}/enrolment")
    await world.say(1, "turn on the light")
    async with api.http.get(f"{api.base}/api/admin/people/{sam['id']}/export", ssl=False) as r:
        assert r.headers["Content-Disposition"].startswith("attachment;")
        exported = json.loads(await r.text())
    assert exported["format"] == "seneschal-person"
    assert exported["person"]["name"] == "Sam"
    profile = exported["voice_profile"]
    assert (profile["model"], profile["samples"]) == ("test-model", MIN_SAMPLES)
    assert len(profile["centroid"]) == 8
    assert profile["centroid"][1] == pytest.approx(1 / math.sqrt(1.01), abs=1e-6)
    assert len(exported["match_scores"]) == 1
    _, audit = await api.call("GET", "/api/admin/audit")
    assert "person.export" in json.dumps(audit)


# Saying who you are, and asking (design 6.5, 7.3).


async def enrolled(world: World, name: str, voice: int) -> str:
    status, person = await world.api.call("POST", "/api/admin/people", {"name": name})
    assert status == 201, person
    for _ in range(MIN_SAMPLES):
        await world.upload(person["id"], bytes([voice]) * 6400)
    status, _ = await world.api.call("POST", f"/api/admin/people/{person['id']}/enrolment")
    assert status == 200
    return person["id"]


async def needs(world: World, tool: str, person: str | None) -> int:
    status, _ = await world.api.call("PUT", f"/api/admin/tools/{tool}/person", {"person": person})
    return status


async def test_a_claimed_name_is_used_unless_the_voice_says_otherwise(world: World) -> None:
    await enrolled(world, "Sam", 1)
    status, _ = await world.api.call("POST", "/api/admin/people", {"name": "Alex"})
    assert status == 201

    # An unknown voice may say who it is, before or after the request; follow-ups keep it.
    assert await world.say(5, "it's Alex, turn on the light", "c1") == "Done, Alex."
    assert await world.say(5, "and the fan", "c1") == "Done, Alex."
    assert await world.say(5, "Turn off the light. This is Sam.", "c2") == "Done, Sam."
    # A voice that confidently matched someone else is not overruled, and says so.
    reply = await world.say(1, "I'm Alex, turn on the light", "c3")
    assert reply == "You sound like Sam to me, not Alex. Done, Sam."
    # A claim alone is greeted; a name nobody has is no claim, so the whole request goes on.
    assert await world.say(5, "it's Alex", "c4") == "Hello, Alex."
    assert await world.say(1, "it's Sam", "c5") == "Hello, Sam."
    delegated: list[str] = []
    world.api.ha.handlers["conversation/process"] = lambda msg: (
        delegated.append(str(msg["text"]))
        or {"response": {"response_type": "action_done", "speech": {"plain": {"speech": ""}}}}
    )
    await world.say(5, "it's Robin, open the garage", "c6")
    assert delegated == ["open the garage"]
    await world.say(5, "it's Alex, open the garage", "c7")
    assert delegated[-1] == "open the garage"


async def test_a_tool_that_needs_a_person_asks_who_is_speaking(world: World) -> None:
    await enrolled(world, "Sam", 1)
    assert await needs(world, "nothing.here", "any") == 404
    assert await needs(world, "core.clock.time", "any") == 204
    _, skills = await world.api.call("GET", "/api/admin/skills")
    tools = {t["id"]: t for s in skills for t in s["tools"]}
    assert (tools["core.clock.time"]["person"], tools["core.clock.time"]["person_default"]) == (
        "any",
        "none",
    )

    # A known voice just gets the answer.
    assert (await world.say(1, "what time is it", "c1")).startswith("It's")
    # An unknown voice is asked, and the answer runs the request.
    assert await world.say(5, "what time is it", "c2") == "Who's asking?"
    assert (await world.say(5, "it's Sam", "c2")).startswith("It's")
    # A name alone answers too; a name nobody has gets the usual reply for a missing person.
    assert await world.say(5, "what time is it", "c3") == "Who's asking?"
    assert (await world.say(5, "Sam.", "c3")).startswith("It's")
    assert await world.say(5, "what time is it", "c4") == "Who's asking?"
    assert await world.say(5, "It's Robin.", "c4") == "Sorry, I need to know who you are for that."
    # Anything else drops the question and is a new request; the question is asked once.
    assert await world.say(5, "what time is it", "c5") == "Who's asking?"
    assert await world.say(5, "turn on the light", "c5") == "Done."
    assert await world.say(5, "Sam", "c5") != "Who's asking?"

    assert await needs(world, "core.clock.time", None) == 204
    assert (await world.say(5, "what time is it", "c6")).startswith("It's")


async def test_who_is_speaking_is_asked_once_for_several_requests(world: World) -> None:
    await enrolled(world, "Sam", 1)
    for tool in ("core.clock.time", "core.clock.date"):
        assert await needs(world, tool, "any") == 204
    both, date = "what time is it and what's the date", await world.say(1, "what's the date", "c0")

    def answers(reply: str) -> bool:
        return reply.startswith("It's") and reply.endswith(f". {date}")

    assert answers(await world.say(1, both, "c1"))
    assert await world.say(5, both, "c2") == "Who's asking?"
    assert answers(await world.say(5, "it's Sam", "c2"))
    # Whoever says so at once is not asked.
    assert answers(await world.say(5, f"it's Sam, {both}", "c3"))
    # What needs nobody is answered before the question, and a name nobody has is told so once.
    assert await needs(world, "core.clock.time", None) == 204
    asked = await world.say(5, both, "c4")
    assert (asked[:4], asked[-13:]) == ("It's", "Who's asking?")
    assert await world.say(5, "it's Sam", "c4") == date
    assert await needs(world, "core.clock.time", "any") == 204
    assert await world.say(5, both, "c5") == "Who's asking?"
    assert await world.say(5, "it's Robin", "c5") == "Sorry, I need to know who you are for that."


async def test_a_voice_between_two_people_is_asked_which(world: World) -> None:
    await enrolled(world, "Sam", 1)
    await enrolled(world, "Alex", 2)
    await needs(world, "core.clock.time", "any")
    status, _ = await world.api.call(
        "PUT", "/api/admin/settings/identity", {"threshold": 0.05, "margin": 0.99}
    )
    assert status == 200
    assert await world.say(1, "what time is it", "c1") == "Is that Sam or Alex?"
    assert (await world.say(1, "Alex", "c1")).startswith("It's")


async def test_a_tool_that_needs_a_voice_takes_no_claim(world: World) -> None:
    await enrolled(world, "Sam", 1)
    await needs(world, "core.clock.time", "voice")
    assert (await world.say(1, "what time is it", "c1")).startswith("It's")
    missing = "Sorry, I need to know who you are for that."
    assert await world.say(5, "what time is it, it's Sam", "c2") == missing
    assert await world.say(5, "what time is it", "c3") == missing
    await world.service.set_status(wire.Status(state="down", reason="loading", model="m"))
    for _ in range(100):
        if world.core.identity.current_model() is None:
            break
        await asyncio.sleep(0.02)
    reply = await world.say(5, "what time is it", "c4")
    assert reply == "Sorry, I can't recognise voices just now."


async def test_a_question_waits_only_so_long_and_needs_somewhere_to_wait(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    await enrolled(world, "Sam", 1)
    await needs(world, "core.clock.time", "any")
    conversation = world.core.conversation
    character = world.core.known["alpha"]
    reply = await conversation.handle(
        character,
        "what time is it",
        language="en",
        conversation_id=None,
        device_id=None,
        satellite_id=None,
    )
    assert reply.outcome_key == "core.person.unknown"

    now = [1000.0]
    monkeypatch.setattr(conversation, "_clock", lambda: now[0])
    assert await world.say(5, "what time is it", "c1") == "Who's asking?"
    now[0] += PENDING_S + 1
    assert await world.say(5, "Sam", "c1") != "Who's asking?"
    assert await world.say(5, "what time is it", "c1") == "Who's asking?"
    assert (await world.say(5, "Sam", "c1")).startswith("It's")


async def test_one_question_may_lead_to_another(world: World) -> None:
    await enrolled(world, "Sam", 1)
    assert await needs(world, "core.timers.start", "any") == 204
    assert await world.say(5, "set a timer for five minutes", "c1") == "Who's asking?"
    assert await world.say(5, "it's Sam", "c1") == "Which room?"
    assert await world.say(5, "in the attic", "c1") == "Sorry, I don't know that room."


async def test_an_enrolment_that_cannot_finish_runs_no_sentence_and_ends(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Some sentences to read are requests too, such as "Play some quiet music"."""
    api = world.api
    _, sam = await api.call("POST", "/api/admin/people", {"name": "Sam"})
    start = f"/api/admin/people/{sam['id']}/enrolment/start"
    assert (await api.call("POST", start, {"satellite": "dev-hall"}))[0] == 200

    async def locked(*_args: object) -> None:
        raise SecretsLocked("no key")

    monkeypatch.setattr(world.core.people, "set_profile", locked)
    for n in range(SATELLITE_SAMPLES - 1):
        await world.say(1, PROMPTS[n], "c1", device="dev-hall")
    sent = len(api.ha.received)
    last = await world.say(1, PROMPTS[SATELLITE_SAMPLES - 1], "c1", device="dev-hall")
    assert last == "Sorry, something went wrong."
    assert not [m for m in api.ha.received[sent:] if m["type"] == "conversation/process"]
    assert await world.say(1, "turn on the light", "c2", device="dev-hall") == "Done."


async def test_displays_are_told_that_a_failed_request_is_over(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    conversation = world.core.conversation
    phases: list[str] = []
    conversation.activity.follow(lambda event: phases.append(event.phase))

    async def fail(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError

    monkeypatch.setattr(conversation, "_handle", fail)
    with pytest.raises(RuntimeError):
        await conversation.handle(
            world.core.known["alpha"],
            "hello",
            language="en",
            conversation_id="c1",
            device_id="dev-hall",
            satellite_id=None,
        )
    assert phases == ["thinking", "answered"]


async def test_a_skill_knows_the_people_of_the_home(world: World) -> None:
    sam = await world.core.people.add("Sam")
    skill = world.core.modules.instance("core.skill.lists")
    assert skill is not None
    assert [(p.id, p.name) for p in await skill.host.people()] == [(sam.id, "Sam")]
