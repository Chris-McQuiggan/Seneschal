"""Set up in Home Assistant: entries, pipelines and the revoked sign-in (design 5.3, ADR-004)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from aiohttp import web
from pydantic import BaseModel

from seneschal.core.characters import Character
from seneschal.core.ha_setup import (
    HA_SETUP_SETTINGS,
    CalendarResult,
    HaSetup,
    HaSetupError,
    HaSetupState,
)
from tests.fakes.home_assistant import FakeHomeAssistant

ALPHA = Character(id="alpha", name="Alpha", port=10700)
BRAVO = Character(id="bravo", name="Bravo", port=10701, language="de")
CHARLIE = Character(id="charlie", name="Charlie", port=10702)
ADMIN = "admin-access"
REFRESH = "admin-refresh"
ORIGIN = "https://panel.example:8765"


def entities(c: Character) -> list[dict[str, object]]:
    base = f"Seneschal - {c.name}"
    entry = f"e-{c.id}"
    return [
        {"entity_id": f"stt.{c.id}_renamed", "original_name": base, "config_entry_id": entry},
        {"entity_id": f"tts.{c.id}", "original_name": f"{base} voice", "config_entry_id": entry},
        {
            "entity_id": f"conversation.{c.id}",
            "original_name": f"{base} agent",
            "config_entry_id": entry,
        },
    ]


class Settings:
    def __init__(self) -> None:
        self.values: dict[str, BaseModel] = {}
        self.actors: list[str] = []

    async def get[M: BaseModel](self, key: str, model: type[M]) -> M:
        value = self.values.get(key)
        return value if isinstance(value, model) else model()

    async def set(self, key: str, value: BaseModel, actor: str) -> None:
        self.values[key] = value
        self.actors.append(actor)


class Home:
    """A fake Home Assistant that knows Alpha, has Bravo discovered and has never seen Charlie."""

    def __init__(self, fake: FakeHomeAssistant) -> None:
        self.fake = fake
        self.registry: list[dict[str, object]] = [
            *entities(ALPHA),
            {"entity_id": "stt.other", "original_name": "Other"},
            {"entity_id": "assist_satellite.box", "original_name": None},
            {"entity_id": "tts.disabled", "original_name": "x", "disabled_by": "user"},
            "junk",  # type: ignore[list-item]
        ]
        self.entries: list[dict[str, object]] = []
        self.flows: list[dict[str, object]] = [
            {"flow_id": "f-other", "handler": "esphome", "context": {}},
            {
                "flow_id": "f-bravo",
                "handler": "wyoming",
                "context": {"title_placeholders": {"name": "Seneschal - Bravo"}},
            },
        ]
        self.pipelines: list[dict[str, object]] = [
            {"id": "hand-made", "name": "Mine", "conversation_engine": "conversation.alpha"}
        ]
        self.made = 0
        self.origin = ORIGIN
        self.revoked: list[str] = []
        self.token_status = 200
        self.revoke_status = 200
        h = fake.handlers
        h["config/entity_registry/list"] = lambda _m: self.registry
        h["config_entries/get"] = lambda _m: self.entries
        h["config_entries/flow/progress"] = lambda _m: self.flows
        h["assist_pipeline/pipeline/list"] = lambda _m: {"pipelines": self.pipelines}
        h["assist_pipeline/pipeline/create"] = self._create
        h["assist_pipeline/pipeline/update"] = self._update
        h["assist_pipeline/pipeline/delete"] = self._delete
        r = fake.rest
        r["POST /auth/token"] = self._token
        r["POST /auth/revoke"] = self._revoke
        r["POST /api/config/config_entries/flow/f-bravo"] = self._confirm
        r["POST /api/config/config_entries/flow"] = lambda _r, d: (
            200,
            {
                "type": "form",
                "flow_id": "f-new" if d["handler"] == "wyoming" else "f-calendar",
                "step_id": "user",
            },
        )
        r["POST /api/config/config_entries/flow/f-calendar"] = self._calendar
        r["POST /api/config/config_entries/flow/f-new"] = self._user_step

    def _token(self, _r: web.Request, form: dict[str, object]) -> tuple[int, object]:
        if self.token_status != 200 or form.get("code") != "good-code":
            return 400, {"error": "invalid_request"}
        assert form["client_id"] == f"{self.origin}/"
        assert form["grant_type"] == "authorization_code"
        self.fake.tokens.add(ADMIN)
        return 200, {"access_token": ADMIN, "refresh_token": REFRESH, "token_type": "Bearer"}

    def _revoke(self, _r: web.Request, form: dict[str, object]) -> tuple[int, object]:
        self.revoked.append(str(form.get("token")))
        self.fake.tokens.discard(ADMIN)
        return self.revoke_status, {}

    def _confirm(self, request: web.Request, _d: dict[str, object]) -> tuple[int, object]:
        assert request.headers["Authorization"] == f"Bearer {ADMIN}"
        self.flows = [f for f in self.flows if f["flow_id"] != "f-bravo"]
        self.registry.extend(entities(BRAVO))
        return 200, {"type": "create_entry", "title": "Seneschal - Bravo"}

    def _user_step(self, _r: web.Request, data: dict[str, object]) -> tuple[int, object]:
        assert data == {"host": "seneschal.example", "port": CHARLIE.port}
        self.registry.extend(entities(CHARLIE))
        return 200, {"type": "create_entry", "title": "Seneschal - Charlie"}

    def _calendar(self, _r: web.Request, data: dict[str, object]) -> tuple[int, object]:
        assert data == {"calendar_name": "Alarms and reminders"}
        title = {"title": "Alarms and reminders", "entry_id": "e-cal"}
        self.entries.append({**title, "domain": "local_calendar", "state": "loaded"})
        self.registry.append(
            {"entity_id": "calendar.alarms_and_reminders", "config_entry_id": "e-cal"}
        )
        return 200, {"type": "create_entry", "title": "Alarms and reminders"}

    def _create(self, msg: dict[str, object]) -> object:
        new = {k: v for k, v in msg.items() if k not in {"id", "type", "_token"}}
        self.made += 1
        new["id"] = f"p-{self.made}"
        self.pipelines.append(new)
        return new

    def _delete(self, msg: dict[str, object]) -> object:
        self.pipelines = [p for p in self.pipelines if p["id"] != msg["pipeline_id"]]
        return None

    def _update(self, msg: dict[str, object]) -> object:
        for p in self.pipelines:
            if p["id"] == msg["pipeline_id"]:
                p.update({k: v for k, v in msg.items() if k not in {"id", "type", "_token"}})
                return p
        raise PermissionError


@pytest.fixture
async def home() -> AsyncIterator[Home]:
    fake = FakeHomeAssistant()
    await fake.start()
    yield Home(fake)
    await fake.close()


def begin(setup: HaSetup, host: str = "seneschal.example", remove: tuple[str, ...] = ()) -> str:
    url = setup.start(1, ORIGIN, "http://ha.example:8123/", host, remove=remove)
    parsed = urlparse(url)
    assert url.startswith("http://ha.example:8123/auth/authorize?")
    query = parse_qs(parsed.query)
    assert query["client_id"] == [f"{ORIGIN}/"]
    assert query["redirect_uri"] == [f"{ORIGIN}/setup"]
    return query["state"][0]


def make(home: Home, settings: Settings, **kw: Any) -> HaSetup:
    return HaSetup(settings, lambda: home.fake.url, entities_s=kw.pop("entities_s", 1.0), **kw)


async def test_sets_up_every_character_then_revokes(home: Home) -> None:
    settings = Settings()
    setup = make(home, settings)
    report = await setup.finish(
        1, begin(setup), "good-code", [ALPHA, BRAVO, CHARLIE], actor="admin"
    )
    assert report.revoked
    assert home.revoked == [REFRESH]
    assert ADMIN not in home.fake.tokens
    by_id = {r.character_id: r for r in report.characters}
    assert (by_id["alpha"].entry, by_id["alpha"].pipeline) == ("existing", "created")
    assert (by_id["bravo"].entry, by_id["bravo"].pipeline) == ("confirmed", "created")
    assert (by_id["charlie"].entry, by_id["charlie"].pipeline) == ("added", "created")
    alpha = next(p for p in home.pipelines if p.get("name") == "Seneschal - Alpha")
    assert alpha == {
        "id": "p-1",
        "name": "Seneschal - Alpha",
        "language": "en",
        "conversation_engine": "conversation.alpha",
        "conversation_language": "en",
        "stt_engine": "stt.alpha_renamed",
        "stt_language": "en",
        "tts_engine": "tts.alpha",
        "tts_language": "en",
        "tts_voice": "alpha",
        "wake_word_entity": None,
        "wake_word_id": None,
        "prefer_local_intents": False,
    }
    bravo = next(p for p in home.pipelines if p.get("name") == "Seneschal - Bravo")
    assert bravo["language"] == "de"
    state = settings.values[HA_SETUP_SETTINGS]
    assert state == HaSetupState(pipelines={"alpha": "p-1", "bravo": "p-2", "charlie": "p-3"})
    assert settings.actors == ["admin"]
    commands = [m for m in home.fake.received if m["type"].startswith("assist_pipeline")]  # type: ignore[union-attr]
    assert all(m["_token"] == ADMIN for m in commands)

    # A second run updates what it created, and leaves the hand-made pipeline alone.
    home.pipelines[0]["prefer_local_intents"] = True
    alpha["prefer_local_intents"] = True
    report = await setup.finish(1, begin(setup), "good-code", [ALPHA], actor="admin")
    assert [(r.entry, r.pipeline) for r in report.characters] == [("existing", "updated")]
    assert alpha["prefer_local_intents"] is False
    assert home.pipelines[0]["prefer_local_intents"] is True
    assert len(home.pipelines) == 4
    assert settings.actors == ["admin"]  # nothing new to record

    # A created pipeline someone deleted is created again.
    home.pipelines.remove(alpha)
    report = await setup.finish(1, begin(setup), "good-code", [ALPHA], actor="admin")
    assert report.characters[0].pipeline == "created"
    assert settings.values[HA_SETUP_SETTINGS] == HaSetupState(
        pipelines={"alpha": "p-4", "bravo": "p-2", "charlie": "p-3"}
    )


async def test_the_sign_in_must_be_ours_and_recent(home: Home) -> None:
    now = [1_000]
    setup = make(home, Settings(), now_ms=lambda: now[0])
    with pytest.raises(HaSetupError) as unknown:
        await setup.finish(1, "made-up", "good-code", [ALPHA], actor="admin")
    assert unknown.value.code == "state_unknown"
    state = begin(setup)
    with pytest.raises(HaSetupError) as other:
        await setup.finish(2, state, "good-code", [ALPHA], actor="admin")
    assert other.value.code == "state_unknown"
    with pytest.raises(HaSetupError):  # a state works once
        await setup.finish(1, state, "good-code", [ALPHA], actor="admin")
    state = begin(setup)
    now[0] += 11 * 60 * 1000
    begin(setup)  # starting again forgets expired sign-ins
    with pytest.raises(HaSetupError) as gone:
        await setup.finish(1, state, "good-code", [ALPHA], actor="admin")
    assert gone.value.code == "state_unknown"
    state = begin(setup)
    now[0] += 11 * 60 * 1000
    with pytest.raises(HaSetupError) as expired:
        await setup.finish(1, state, "good-code", [ALPHA], actor="admin")
    assert expired.value.code == "state_expired"
    assert home.fake.rest_received == []


async def test_refused_sign_in_and_unreachable_home_assistant(home: Home) -> None:
    setup = make(home, Settings())
    with pytest.raises(HaSetupError) as refused:
        await setup.finish(1, begin(setup), "bad-code", [ALPHA], actor="admin")
    assert refused.value.code == "ha_sign_in_failed"
    blank = HaSetup(Settings(), lambda: "")
    with pytest.raises(HaSetupError) as unset:
        await blank.finish(1, begin(blank), "good-code", [ALPHA], actor="admin")
    assert unset.value.code == "ha_not_set_up"
    away = HaSetup(Settings(), lambda: "http://127.0.0.1:9")
    with pytest.raises(HaSetupError) as unreachable:
        await away.finish(1, begin(away), "good-code", [ALPHA], actor="admin")
    assert unreachable.value.code == "ha_unreachable"


async def test_revokes_even_when_setup_fails(home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("seneschal.core.ha_setup.CONNECT_S", 0.3)
    home.fake.rest["POST /auth/token"] = lambda _r, _f: (
        200,
        {"access_token": "not-accepted", "refresh_token": REFRESH},
    )
    setup = make(home, Settings())
    with pytest.raises(HaSetupError) as err:
        await setup.finish(1, begin(setup), "good-code", [ALPHA], actor="admin")
    assert err.value.code == "ha_unreachable"
    assert home.revoked == [REFRESH]


async def test_reports_what_could_not_be_done(home: Home) -> None:
    home.revoke_status = 400
    home.entries = [{"title": "Seneschal - Charlie", "state": "setup_retry"}]
    home.fake.handlers["assist_pipeline/pipeline/create"] = lambda _m: {}
    setup = make(home, Settings(), entities_s=0.1)
    report = await setup.finish(
        1, begin(setup, host=""), "good-code", [ALPHA, CHARLIE], actor="admin"
    )
    assert not report.revoked
    alpha, charlie = report.characters
    assert (alpha.entry, alpha.pipeline) == ("existing", "failed")
    assert alpha.problem == "Home Assistant created no pipeline."
    assert (charlie.entry, charlie.pipeline) == ("failed", "skipped")
    assert charlie.problem is not None
    assert "setup_retry" in charlie.problem


async def test_entry_problems(home: Home) -> None:
    setup = make(home, Settings(), entities_s=0.1)
    delta = Character(id="delta", name="Delta", port=10703)
    report = await setup.finish(1, begin(setup, host=""), "good-code", [delta], actor="admin")
    assert report.characters[0].entry == "failed"
    assert "no address" in (report.characters[0].problem or "")

    home.fake.rest["POST /api/config/config_entries/flow/f-new"] = lambda _r, _d: (
        200,
        {"type": "form", "step_id": "user", "errors": {"base": "cannot_connect"}},
    )
    report = await setup.finish(1, begin(setup), "good-code", [delta], actor="admin")
    assert "cannot_connect" in (report.characters[0].problem or "")

    home.fake.rest["POST /api/config/config_entries/flow/f-new"] = lambda _r, _d: (
        200,
        {"type": "abort", "reason": "no_services"},
    )
    report = await setup.finish(1, begin(setup), "good-code", [delta], actor="admin")
    assert "no_services" in (report.characters[0].problem or "")

    home.fake.rest["POST /api/config/config_entries/flow"] = lambda _r, _d: (500, {})
    report = await setup.finish(1, begin(setup), "good-code", [delta], actor="admin")
    assert "500" in (report.characters[0].problem or "")

    home.fake.rest["POST /api/config/config_entries/flow"] = lambda _r, _d: (200, {})
    report = await setup.finish(1, begin(setup), "good-code", [delta], actor="admin")
    assert "did not start" in (report.characters[0].problem or "")

    # Added, but its entities never come: nothing to make a pipeline from.
    home.fake.rest["POST /api/config/config_entries/flow"] = lambda _r, _d: (
        200,
        {"type": "form", "flow_id": "f-quiet"},
    )
    home.fake.rest["POST /api/config/config_entries/flow/f-quiet"] = lambda _r, _d: (
        200,
        {"type": "create_entry"},
    )
    report = await setup.finish(1, begin(setup), "good-code", [delta], actor="admin")
    assert (report.characters[0].entry, report.characters[0].pipeline) == ("added", "skipped")

    home.entries = [{"title": "Other"}, {"title": "Seneschal - Delta", "state": "loaded"}]
    report = await setup.finish(1, begin(setup), "good-code", [delta], actor="admin")
    assert "enable any that are disabled" in (report.characters[0].problem or "")

    del home.fake.handlers["config_entries/get"]
    report = await setup.finish(1, begin(setup), "good-code", [delta], actor="admin")
    assert report.characters[0].pipeline == "failed"
    assert (report.characters[0].problem or "").startswith("Home Assistant:")


async def test_a_renamed_character_gets_its_entry_reloaded(home: Home) -> None:
    prime = ALPHA.model_copy(update={"name": "Alpha Prime"})
    reloads: list[str] = []

    def reload(_r: web.Request, _d: dict[str, object]) -> tuple[int, object]:
        reloads.append("e-alpha")
        for row in home.registry:
            if isinstance(row, dict) and row.get("config_entry_id") == "e-alpha":  # pyright: ignore[reportUnnecessaryIsInstance] - the registry holds junk too
                row["original_name"] = str(row["original_name"]).replace("Alpha", "Alpha Prime")
        return 200, {"require_restart": False}

    home.fake.rest["POST /api/config/config_entries/entry/e-alpha/reload"] = reload
    settings = Settings()
    setup = make(home, settings)
    await setup.load()
    await setup.renamed(ALPHA, ALPHA, actor="admin")  # not a rename
    assert setup.former("alpha") == []
    await setup.renamed(ALPHA, prime, actor="admin")
    assert setup.former("alpha") == ["Alpha"]
    report = await setup.finish(1, begin(setup), "good-code", [prime], actor="admin")
    (result,) = report.characters
    assert (result.entry, result.pipeline, result.problem) == ("existing", "created", None)
    assert result.pipeline_name == "Seneschal - Alpha Prime"
    assert reloads == ["e-alpha"]
    assert setup.former("alpha") == []


async def test_a_reload_that_keeps_the_old_name_is_reported(home: Home) -> None:
    prime = ALPHA.model_copy(update={"name": "Alpha Prime"})
    home.fake.rest["POST /api/config/config_entries/entry/e-alpha/reload"] = lambda _r, _d: (
        200,
        {},
    )
    setup = make(home, Settings(), entities_s=0.1)
    await setup.renamed(ALPHA, prime, actor="admin")
    report = await setup.finish(1, begin(setup), "good-code", [prime], actor="admin")
    assert "still shows the old name" in (report.characters[0].problem or "")
    assert report.characters[0].pipeline == "created"
    assert setup.former("alpha") == ["Alpha"]


async def test_changes_made_while_setup_runs_are_kept(home: Home) -> None:
    setup = make(home, Settings())
    await setup.renamed(CHARLIE.model_copy(update={"name": "Chuck"}), CHARLIE, actor="admin")
    code = begin(setup)
    create = home.fake.handlers["assist_pipeline/pipeline/create"]
    changes: list[asyncio.Task[None]] = []

    def meanwhile(msg: dict[str, object]) -> object:
        if not changes:
            prime = BRAVO.model_copy(update={"name": "Bravo Prime"})
            changes.append(asyncio.ensure_future(setup.deleted(ALPHA, actor="admin")))
            changes.append(asyncio.ensure_future(setup.renamed(BRAVO, prime, actor="admin")))
        return create(msg)

    home.fake.handlers["assist_pipeline/pipeline/create"] = meanwhile
    await setup.finish(1, code, "good-code", [ALPHA, BRAVO, CHARLIE], actor="admin")
    await asyncio.gather(*changes)
    assert set(setup.state.pipelines) == {"bravo", "charlie"}
    # The pipeline setup made for the deleted character can still be removed.
    assert setup.state.deleted["alpha"].pipeline_id == "p-1"
    assert setup.reserved_ports() == {ALPHA.port}
    assert setup.former("bravo") == ["Bravo"]


async def test_removes_a_deleted_characters_entry_and_pipeline(home: Home) -> None:
    removed_entries: list[str] = []

    def delete_entry(request: web.Request, _d: dict[str, object]) -> tuple[int, object]:
        removed_entries.append(request.path.rsplit("/", 1)[-1])
        return 200, {"require_restart": False}

    for entry in ("e-alpha", "e-title"):
        home.fake.rest[f"DELETE /api/config/config_entries/entry/{entry}"] = delete_entry
    home.entries = [{"title": "Seneschal - Alpha", "entry_id": "e-title"}]
    settings = Settings()
    setup = make(home, settings)
    await setup.finish(1, begin(setup), "good-code", [ALPHA], actor="admin")
    created = setup.state.pipelines["alpha"]
    await setup.deleted(ALPHA, actor="admin")
    assert setup.reserved_ports() == {ALPHA.port}
    assert setup.state.deleted["alpha"].pipeline_id == created
    assert "alpha" not in setup.state.pipelines

    # Not confirmed: nothing removed.
    report = await setup.finish(1, begin(setup), "good-code", [], actor="admin")
    assert report.removed == []
    assert removed_entries == []

    report = await setup.finish(1, begin(setup, remove=("alpha", "ghost")), "good-code", [], "a")
    (removal,) = report.removed
    assert (removal.entry, removal.pipeline, removal.problem) == ("removed", "removed", None)
    assert removed_entries == ["e-alpha", "e-title"]
    assert created not in [p["id"] for p in home.pipelines]
    assert "hand-made" in [p["id"] for p in home.pipelines]
    assert setup.state.deleted == {}


async def test_a_failed_removal_is_kept_for_next_time(home: Home) -> None:
    home.fake.rest["DELETE /api/config/config_entries/entry/e-alpha"] = lambda _r, _d: (500, {})
    setup = make(home, Settings())
    await setup.finish(1, begin(setup), "good-code", [ALPHA], actor="admin")
    await setup.deleted(ALPHA, actor="admin")
    del home.fake.handlers["assist_pipeline/pipeline/delete"]
    report = await setup.finish(1, begin(setup, remove=("alpha",)), "good-code", [], "admin")
    (removal,) = report.removed
    assert (removal.entry, removal.pipeline) == ("failed", "failed")
    assert "500" in (removal.problem or "")
    assert "alpha" in setup.state.deleted

    del home.fake.handlers["config/entity_registry/list"]
    report = await setup.finish(1, begin(setup, remove=("alpha",)), "good-code", [], "admin")
    assert report.removed[0].entry == "failed"
    assert (report.removed[0].problem or "").startswith("Home Assistant:")


async def test_a_new_character_may_take_a_deleted_ones_name(home: Home) -> None:
    """Such as a shipped character deleted and then added again."""

    def delete_entry(_r: web.Request, _d: dict[str, object]) -> tuple[int, object]:
        home.registry = [
            r
            for r in home.registry
            if not isinstance(r, dict) or r.get("config_entry_id") != "e-alpha"  # pyright: ignore[reportUnnecessaryIsInstance]
        ]
        return 200, {}

    def add_again(_r: web.Request, data: dict[str, object]) -> tuple[int, object]:
        assert data["port"] == again.port
        home.registry.extend(entities(again))
        return 200, {"type": "create_entry", "title": "Seneschal - Alpha"}

    again = Character(id="alpha-2", name="Alpha", port=10705)
    home.fake.rest["DELETE /api/config/config_entries/entry/e-alpha"] = delete_entry
    home.fake.rest["POST /api/config/config_entries/flow/f-new"] = add_again
    setup = make(home, Settings())
    await setup.finish(1, begin(setup), "good-code", [ALPHA], actor="admin")
    await setup.deleted(ALPHA, actor="admin")

    # The old one is still there: its entry must not be taken for the new character's.
    report = await setup.finish(1, begin(setup), "good-code", [again], actor="admin")
    [result] = report.characters
    assert (result.entry, result.pipeline) == ("failed", "skipped")
    assert "deleted character with this name" in (result.problem or "")

    report = await setup.finish(1, begin(setup, remove=("alpha",)), "good-code", [again], "admin")
    [result] = report.characters
    assert (result.entry, result.pipeline, result.problem) == ("added", "created", None)
    assert report.removed[0].entry == "removed"
    assert [r["config_entry_id"] for r in home.registry if "config_entry_id" in r] == [
        "e-alpha-2"
    ] * 3


async def test_a_calendar_for_alarms_and_reminders(home: Home) -> None:
    setup = make(home, Settings(), entities_s=0.0)

    async def made() -> CalendarResult | None:
        url = setup.start(1, ORIGIN, "http://ha.example:8123", "", calendar=True)
        [state] = parse_qs(urlparse(url).query)["state"]
        return (await setup.finish(1, state, "good-code", [ALPHA], actor="admin")).calendar

    calendar = "calendar.alarms_and_reminders"
    assert await made() == CalendarResult(calendar="made", entity_id=calendar)
    # The one that is there is used, also when it was made by hand.
    assert await made() == CalendarResult(calendar="existing", entity_id=calendar)
    home.registry.pop()
    failed = await made()
    assert failed is not None
    assert (failed.calendar, failed.entity_id) == ("failed", None)
    home.entries.clear()
    home.fake.rest["POST /api/config/config_entries/flow"] = lambda _r, _d: (404, {})
    failed = await made()
    assert failed is not None
    assert "404" in str(failed.problem)
    assert (await setup.finish(1, begin(setup), "good-code", [ALPHA], actor="a")).calendar is None
