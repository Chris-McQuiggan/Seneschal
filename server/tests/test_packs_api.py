"""Response packs through the Admin API (design 6.2)."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import pytest

from seneschal.api import Outcome, TextFact
from seneschal.core import app as core_app
from seneschal.core.responder import GENERIC_ERROR, PLAIN_LINES, plain_reply
from tests.test_admin_api import Api

GOOD = json.dumps(
    {
        "core.clock.time": [{"say": ["[smile] It's {now:time}.", "Time is {nothing}."]}],
        "_default": [{"say": "Done."}],
    },
    indent="\t",
)


async def test_list_edit_and_delete_packs(api: Api) -> None:
    status, out = await api.call("GET", "/api/admin/characters/isabeau/packs")
    assert status == 200
    assert [p["locale"] for p in out["packs"]] == ["en"]
    assert out["packs"][0]["problems"] == []
    assert out["shipped"] == ["en"]
    by_key = {o["key"]: o for o in out["outcomes"]}
    assert by_key["core.clock.time"]["facts"]["now"]["type"] == "instant"
    assert by_key["core.ha.error"]["family"]

    status, err = await api.call(
        "PUT", "/api/admin/characters/isabeau/packs/de", {"text": '{"a.b": [{"say": "{x"}]}'}
    )
    assert (status, err["error"]["code"]) == (422, "invalid_pack")
    assert "brace" in err["error"]["message"]

    status, saved = await api.call("PUT", "/api/admin/characters/isabeau/packs/de", {"text": GOOD})
    assert status == 200
    assert saved["text"] == GOOD + "\n"
    status, out = await api.call("GET", "/api/admin/characters/isabeau/packs")
    assert [p["locale"] for p in out["packs"]] == ["de", "en"]

    status, _ = await api.call("DELETE", "/api/admin/characters/isabeau/packs/de")
    assert status == 204
    status, err = await api.call("DELETE", "/api/admin/characters/isabeau/packs/de")
    assert (status, err["error"]["code"]) == (404, "not_found")
    # With no pack left the character says the plain lines.
    status, _ = await api.call("DELETE", "/api/admin/characters/isabeau/packs/en")
    assert status == 204
    character = api.core.endpoints[0].character
    denied = Outcome(key="core.ha.denied")
    assert api.core.conversation.line(character, denied) == plain_reply(denied)
    status, _ = await api.call("GET", "/api/admin/characters/isabeau/packs/EN")
    assert status == 404

    status, audit = await api.call("GET", "/api/admin/audit")
    actions = [e["action"] for e in audit]
    assert "character.pack.save" in actions
    assert "character.pack.delete" in actions


async def test_a_saved_pack_is_used_at_once(api: Api) -> None:
    character = api.core.endpoints[0].character
    outcome = Outcome(key="nobody.declares_this")
    assert api.core.conversation.line(character, outcome) == "Done."
    text = json.dumps({"_default": [{"say": "[smile] Saved and in use."}]})
    status, _ = await api.call(
        "PUT", f"/api/admin/characters/{character.id}/packs/en", {"text": text}
    )
    assert status == 200
    assert api.core.conversation.line(character, outcome) == "Saved and in use."


@pytest.mark.parametrize(
    ("outcome", "said"),
    [
        (Outcome(key="core.ha.done"), "As you wish."),
        (Outcome(key="core.ha.done.turned_on"), "As you wish."),
        (Outcome(key="nobody.declares_this"), "As you wish."),
        (
            Outcome(key="core.maths.result", facts={"result": TextFact(value="four")}),
            "That's four.",
        ),
        (Outcome(key="core.ha.unavailable", severity="error"), PLAIN_LINES["core.ha.unavailable"]),
        (Outcome(key="nobody.declares_this", severity="error"), GENERIC_ERROR),
        (Outcome(key="nobody.declares_this", severity="warning"), GENERIC_ERROR),
        (
            Outcome(key="core.ha.done", facts={"ha_speech": TextFact(value="It is 3 pm")}),
            "It is 3 pm",
        ),
    ],
)
async def test_the_line_for_anything_stands_only_for_done(
    api: Api, outcome: Outcome, said: str
) -> None:
    """A character with few lines of its own, or none yet for what a new version brings, does not
    answer "Done." when it was asked the time or could not do something."""
    character = api.core.endpoints[0].character
    text = json.dumps({"_default": [{"say": "As you wish."}]})
    path = f"/api/admin/characters/{character.id}/packs/en"
    assert (await api.call("PUT", path, {"text": text}))[0] == 200
    assert api.core.conversation.line(character, outcome) == said


async def test_preview(api: Api) -> None:
    status, out = await api.call(
        "POST",
        "/api/admin/characters/isabeau/packs/en/preview",
        {"key": "core.clock.time", "text": GOOD},
    )
    assert status == 200
    assert out["facts"]["now"]["type"] == "instant"
    assert out["timezone"] == api.core.conversation.timezone
    first, second = out["lines"]
    assert first["text"].startswith("[smile] It's ")
    assert first["spoken"].startswith("It's ")
    assert (second["text"], second["reason"]) == (None, "needs nothing")
    assert second["spoken"] is None

    status, out = await api.call(
        "POST",
        "/api/admin/characters/isabeau/packs/en/preview",
        {"key": "_default", "text": GOOD, "optional": False},
    )
    assert (status, out["facts"], out["lines"][0]["spoken"]) == (200, {}, "Done.")

    # Facts the administrator sets replace the samples; null leaves one out.
    status, out = await api.call(
        "POST",
        "/api/admin/characters/isabeau/packs/en/preview",
        {
            "key": "core.clock.time",
            "text": GOOD,
            "facts": {"now": None, "nothing": {"type": "text", "value": "here"}},
        },
    )
    assert status == 200
    assert "now" not in out["facts"]
    assert out["facts"]["zone"]["value"] == "Europe/London"
    first, second = out["lines"]
    assert (first["text"], first["reason"]) == (None, "needs now")
    assert second["spoken"] == "Time is here."
    status, _ = await api.call(
        "POST",
        "/api/admin/characters/isabeau/packs/en/preview",
        {"key": "core.clock.time", "text": GOOD, "facts": {"Bad-Name": None}},
    )
    assert status == 422
    status, err = await api.call(
        "POST",
        "/api/admin/characters/nobody/packs/en/preview",
        {"key": "_default", "text": GOOD},
    )
    assert (status, err["error"]["code"]) == (404, "not_found")


async def test_shipped_packs(api: Api) -> None:
    status, out = await api.call("GET", "/api/admin/shipped-packs/en")
    assert status == 200
    assert "core.clock.time" in json.loads(out["text"])
    status, err = await api.call("GET", "/api/admin/shipped-packs/fr")
    assert (status, err["error"]["code"]) == (404, "not_found")


async def test_without_the_template_responder(
    api: Api,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def nothing(_kind: str) -> None:
        return None

    monkeypatch.setattr(api.core.modules, "instance", nothing)
    status, out = await api.call("GET", "/api/admin/characters/isabeau/packs")
    assert (status, out["packs"][0]["problems"]) == (200, [])
    status, err = await api.call("PUT", "/api/admin/characters/isabeau/packs/en", {"text": GOOD})
    assert (status, err["error"]["code"]) == (503, "packs_unavailable")


async def sample(api: Api, tool: str, **arguments: str) -> tuple[int, Any]:
    return await api.call(
        "POST",
        "/api/admin/characters/isabeau/packs/en/sample",
        {"tool": tool, "arguments": arguments},
    )


async def test_real_facts_from_read_only_tools(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    status, out = await sample(api, "core.clock.time")
    assert (status, out["key"]) == (200, "core.clock.time")
    assert abs(out["facts"]["now"]["epoch_ms"] - time.time() * 1000) < 60_000

    status, out = await sample(api, "core.maths.calculate", expression="6 * 7", unused="x")
    assert (status, out["key"], out["facts"]["result"]["value"]) == (200, "core.maths.result", "42")

    api.ha.handlers["get_states"] = lambda _msg: [
        {
            "entity_id": "binary_sensor.door",
            "state": "off",
            "attributes": {"friendly_name": "Front door"},
        }
    ]
    status, out = await sample(api, "core.ha.state", entity_id="binary_sensor.door")
    assert (status, out["facts"]["entity"]["value"], out["facts"]["state"]["value"]) == (
        200,
        "Front door",
        "off",
    )
    # The answer may be another outcome, which is what the administrator needs to see.
    status, out = await sample(api, "core.ha.state", entity_id="binary_sensor.dor")
    assert (status, out["key"], out["severity"]) == (200, "core.ha.error.no_such_entity", "error")

    # A tool that changes things never runs, and nothing reaches Home Assistant.
    sent = len(api.ha.received)
    status, err = await sample(api, "core.ha.delegate", text="turn on the light")
    assert (status, err["error"]["code"]) == (409, "not_read_only")
    status, err = await sample(api, "core.ha.call_service", domain="light", action="turn_on")
    assert (status, err["error"]["code"]) == (409, "not_read_only")
    assert len(api.ha.received) == sent

    status, err = await sample(api, "no.such_tool")
    assert (status, err["error"]["code"]) == (404, "not_found")

    async def slow(*_args: object) -> Outcome:
        await asyncio.sleep(1)
        return Outcome(key="core.maths.result")

    maths = api.core.modules.instance("core.skill.maths")
    assert maths is not None
    monkeypatch.setattr(maths, "run", slow)
    monkeypatch.setattr(core_app, "SAMPLE_TIMEOUT_S", 0.05)
    status, err = await sample(api, "core.maths.calculate", expression="1")
    assert (status, err["error"]["code"]) == (504, "sample_failed")


async def test_preview_names_what_the_facts_offer(api: Api) -> None:
    status, out = await api.call(
        "POST",
        "/api/admin/characters/isabeau/packs/en/preview",
        {"key": "core.clock.time", "text": GOOD},
    )
    assert status == 200
    texts = {r["text"] for r in out["references"]}
    assert {"{now}", "{now:time}", "facts.now", "{zone}", "context.room", "person"} <= texts
