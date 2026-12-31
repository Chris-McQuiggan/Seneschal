"""core.intent.templates and core.skill.clock (design 3.3 step 5, 9.1)."""

from __future__ import annotations

import json
from importlib import resources
from typing import Any

import pytest
from hassil.parse_expression import parse_sentence
from whenever import Instant

from seneschal.api import (
    DateFact,
    InstantFact,
    IntentMatch,
    IntentRecognizer,
    LastResortRecognizer,
    NoSettings,
    Outcome,
    RequestContext,
    Skill,
    SlotList,
    TextFact,
    ToolSpec,
    formatting,
)
from seneschal.core.responder import plain_reply
from seneschal.modules.intent_templates import (
    IntentTemplatesSettings,
    TemplateIntents,
    coerce,
    find_claim,
    fit_arguments,
)
from seneschal.modules.skill_clock import ClockSkill
from tests.fakes.host import FakeHost

CTX = RequestContext(character_id="alpha", language="en", text="", timezone="Europe/London")

CLOCK_SENTENCES = (
    resources.files("seneschal.modules.skill_clock") / "sentences" / "en.json"
).read_text(encoding="utf-8")
CLOCK_TOOLS = {s.id: s for s in ClockSkill.manifest().tools}

EXTRA = json.dumps(
    {
        "intents": {
            "test.convert": {
                "data": [{"sentences": ["convert {n} {unit} [please]"]}],
            },
            "test.say": {"data": [{"sentences": ["say {words}"]}]},
        },
        "lists": {
            "n": {"range": {"from": 0, "to": 1000}},
            "unit": {"values": ["grams", "ounces"]},
            "words": {"wildcard": True},
        },
    }
)
EXTRA_TOOLS = {
    "test.convert": ToolSpec(id="test.convert", arguments={"n": "integer", "unit": "string"}),
    "test.say": ToolSpec(id="test.say", arguments={"words": "string", "loud": "boolean?"}),
}


def said_with(*sentences: str) -> str:
    """A file with these sentences for `test.say`."""
    intents = {"test.say": {"data": [{"sentences": sentences}]}}
    return json.dumps({"intents": intents, "lists": {"words": {"wildcard": True}}})


def recognizer(
    sources: dict[str, dict[str, str]] | None = None,
    tools: dict[str, ToolSpec] | None = None,
    **settings: object,
) -> tuple[TemplateIntents, tuple[str, ...]]:
    r = TemplateIntents(FakeHost(), IntentTemplatesSettings.model_validate(settings))
    problems = r.load_sentences(
        sources if sources is not None else {"clock": {"en": CLOCK_SENTENCES}, "x": {"en": EXTRA}},
        tools if tools is not None else {**CLOCK_TOOLS, **EXTRA_TOOLS},
    )
    return r, problems


@pytest.mark.parametrize(
    ("text", "tool"),
    [
        ("what time is it", "core.clock.time"),
        ("What time is it?", "core.clock.time"),
        ("What's the time?", "core.clock.time"),
        ("can you tell me what time it is", "core.clock.time"),
        ("what's the date today", "core.clock.date"),
        ("What is today's date?", "core.clock.date"),
        ("what day is it", "core.clock.day_of_week"),
        ("what day of the week is it today", "core.clock.day_of_week"),
        ("turn on the kitchen light", None),
        ("", None),
    ],
)
def test_clock_sentences(text: str, tool: str | None) -> None:
    r, problems = recognizer()
    assert problems == ()
    matches = r.recognize(text, CTX.model_copy(update={"text": text}))
    assert [m.tool_id for m in matches] == ([] if tool is None else [tool])


def test_slots_become_validated_arguments() -> None:
    r, _ = recognizer()
    assert isinstance(r, IntentRecognizer)
    m, *_ = r.recognize("convert 200 grams", CTX)
    assert m.arguments == {"n": 200, "unit": "grams"}
    m, *_ = r.recognize("convert two hundred grams please", CTX)
    assert m.arguments == {"n": 200, "unit": "grams"}
    w, *_ = r.recognize("say the pancake recipe", CTX)
    assert w.arguments == {"words": "the pancake recipe"}


def test_unfit_arguments_are_not_matched() -> None:
    tools = {**EXTRA_TOOLS, "test.convert": ToolSpec(id="test.convert", arguments={"n": "string"})}
    r, _ = recognizer({"x": {"en": EXTRA}}, tools)
    assert not r.recognize("convert 200 grams", CTX)


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("say H. G. Wells", "H. G. Wells"),
        ("say milk, eggs,  and bread, please.", "milk, eggs, and bread"),
        ("say it's time \u2014 at last!", "it's time \u2014 at last"),
        ("say don\u2019t stop the music", "don't stop the music"),
    ],
)
def test_a_wildcard_has_the_words_as_they_were_said(text: str, words: str) -> None:
    r, _ = recognizer({"more": {"en": said_with("say {words}")}})
    [match] = r.recognize(text, CTX)
    assert match.arguments == {"words": words}


@pytest.mark.parametrize(
    "sentence",
    [
        "[hello] add {words} to the list",
        # Each of these can be read in two ways, or in four, when it ends in "to the list".
        "[hello] add {words} to (the|[the] [our]) list",
        "[hello] add {words} to (the|[the] [our]) (list|[our] list)",
    ],
)
@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("add milk to the list", "milk"),
        ("Add milk, eggs, butter and bread to the list.", "milk, eggs, butter and bread"),
        ("Hello! Add milk, eggs and tea to the list", "milk, eggs and tea"),
        (
            "hello, add H. G. Wells, tea \u2014 and jam \u2014 to the list",
            "H. G. Wells, tea \u2014 and jam",
        ),
        ("add milk , eggs , tea , to the list", "milk , eggs , tea"),
    ],
)
def test_what_comes_after_a_wildcard_is_never_in_it(sentence: str, text: str, words: str) -> None:
    r, problems = recognizer({"more": {"en": said_with(sentence)}})
    assert problems == ()
    [match] = r.recognize(text, CTX)
    assert match.arguments == {"words": words}


def test_a_number_may_be_joined_to_the_word_after_it() -> None:
    """As speech is often written down: "a 10-minute timer"."""
    more = {
        "intents": {
            "test.convert": {"data": [{"sentences": ["a {n} {unit} bag"]}]},
            "test.say": {"data": [{"sentences": ["say {words}", "a 7-seat {words}"]}]},
        },
        "lists": {
            "n": {"range": {"from": 0, "to": 1000}},
            "unit": {"values": ["gram", "ounce"]},
            "words": {"wildcard": True},
        },
    }
    r, problems = recognizer({"more": {"en": json.dumps(more)}})
    assert problems == ()
    heard: dict[str, dict[str, object]] = {
        "a 200-gram bag": {"n": 200, "unit": "gram"},
        "A 5-ounce bag, please.": {"n": 5, "unit": "ounce"},
        "a 200 gram bag": {"n": 200, "unit": "gram"},
        "a two-gram bag": {"n": 2, "unit": "gram"},
        # A sentence that has one is still matched, and a name keeps its own.
        "a 7-seat car": {"words": "car"},
        "say 7-up": {"words": "7-up"},
        "say it is a 10-minute walk": {"words": "it is a 10-minute walk"},
    }
    for text, arguments in heard.items():
        assert [m.arguments for m in r.recognize(text, CTX)] == [arguments], text
    # No other hyphen is one.
    for text in ("a 200 - gram bag", "a 200--gram bag"):
        assert r.recognize(text, CTX) == (), text


def test_a_wildcard_never_holds_the_words_its_sentences_leave_out() -> None:
    data = [
        {"sentences": ["how much {words}"], "metadata": {"without": {"words": ["is", "do"]}}},
        {"sentences": ["how much {words} do i need"]},
    ]
    more = {"intents": {"test.say": {"data": data}}, "lists": {"words": {"wildcard": True}}}
    r, problems = recognizer({"more": {"en": json.dumps(more)}})
    assert problems == ()
    heard = {
        "How much flour?": "flour",
        "how much flour do I need": "flour",
        # A word only counts whole.
        "how much isinglass": "isinglass",
        "how much flour is it": None,
        # Another group says nothing of it.
        "how much is it do I need": "is it",
    }
    for text, words in heard.items():
        found = r.recognize(text, CTX)
        assert [m.arguments for m in found] == ([] if words is None else [{"words": words}]), text


def test_a_wildcard_ends_where_a_word_does() -> None:
    """Also as the last of a rule or a group, which say nothing of what comes after it."""
    more = {
        "intents": {
            "test.say": {
                "data": [
                    {"sentences": ["news <from> [<when>]", "news of (it|{words}) <when>"]},
                    {"sentences": ["<whose>'s news"]},
                ]
            }
        },
        "expansion_rules": {
            "from": "(in|from) {words}",
            "when": "[on] (monday|friday)",
            "whose": "{words}",
        },
        "lists": {"words": {"wildcard": True}},
    }
    r, problems = recognizer({"more": {"en": json.dumps(more)}})
    assert problems == ()
    heard = {
        "news in London on Monday": "London",
        # Not in "Lond", "on Monday".
        "news in London Monday": "London",
        "news of London Friday": "London",
        "news from New London": "New London",
        # But where letters follow it, that is where it ends.
        "London's news": "London",
    }
    for text, words in heard.items():
        assert [m.arguments for m in r.recognize(text, CTX)] == [{"words": words}], text


def test_the_words_that_a_wildcard_never_holds_can_be_a_list() -> None:
    def loaded(name: str) -> tuple[TemplateIntents, tuple[str, ...]]:
        groups = [
            {"sentences": [f"{verb} {{words}}"], "metadata": {"without": {"words": name}}}
            for verb in ("tell", "say")
        ]
        lists = {"words": {"wildcard": True}, "never": {"values": ["and", "if"]}}
        more = {"intents": {"test.say": {"data": groups}}, "lists": lists}
        return recognizer({"more": {"en": json.dumps(more)}})

    r, problems = loaded("never")
    assert problems == ()
    for verb in ("tell", "say"):
        assert [m.arguments for m in r.recognize(f"{verb} hello", CTX)] == [{"words": "hello"}]
        assert not r.recognize(f"{verb} hello and goodbye", CTX)
    # A name that no list has is said to whoever wrote the file.
    _, problems = loaded("nothing")
    assert problems == ("more (en): KeyError: 'nothing'",)


def test_sentences_that_are_tried_last_are_kept_apart() -> None:
    data = [
        {"sentences": ["say {words}"]},
        {"sentences": ["utter {phrase:words}"], "metadata": {"last": True}},
    ]
    more = {"intents": {"test.say": {"data": data}}, "lists": {"words": {"wildcard": True}}}
    r, problems = recognizer({"clock": {"en": CLOCK_SENTENCES}, "more": {"en": json.dumps(more)}})
    assert problems == ()
    assert isinstance(r, LastResortRecognizer)
    # A list that only they use is known too, before it has anything in it.
    assert not r.recognize_last("utter a word", CTX)
    r.set_slot_lists({"phrase": SlotList(wildcard=True)})
    said = IntentMatch(tool_id="test.say", arguments={"words": "a word"})
    for text, now, last in (
        ("say a word", (said,), ()),
        ("could you utter a word, please", (), (said,)),
    ):
        assert (r.recognize(text, CTX), r.recognize_last(text, CTX)) == (now, last), text
    assert not r.recognize_last("what time is it", CTX)
    r, _ = recognizer({"more": {"en": json.dumps(more)}}, disabled_tools=("test.say",))
    assert not r.recognize_last("utter a word", CTX)


def test_what_a_sentence_says_itself_comes_before_what_only_fits() -> None:
    """Any words are "{words}". Whatever a sentence says itself is more likely meant, but for one
    that is marked to come first, though it only fits a request as it was said."""
    lists = {
        "words": {"wildcard": True},
        "n": {"range": {"from": 0, "to": 1000}},
        "unit": {"values": ["grams", "ounces"]},
    }
    says = [
        {"sentences": ["{words}"]},
        {"sentences": ["no {words}", "sorry {words}"], "metadata": {"first": True}},
    ]
    converts = [{"sentences": ["[so] {n} {unit} [is what]"]}]
    more = {
        "intents": {"test.say": {"data": says}, "test.convert": {"data": converts}},
        "lists": lists,
    }
    r, problems = recognizer({"more": {"en": json.dumps(more)}})
    assert problems == ()
    heard = {
        "eggs": [("test.say", {"words": "eggs"})],
        "5 grams is what": [
            ("test.convert", {"n": 5, "unit": "grams"}),
            ("test.say", {"words": "5 grams is what"}),
        ],
        "no eggs": [("test.say", {"words": "eggs"})],
        # Without its politeness it is "eggs", which another sentence of the same tool has.
        "sorry, eggs": [("test.say", {"words": "eggs"})],
        "sorry, 5 grams": [
            ("test.say", {"words": "5 grams"}),
            ("test.convert", {"n": 5, "unit": "grams"}),
        ],
    }
    for text, matches in heard.items():
        assert [(m.tool_id, m.arguments) for m in r.recognize(text, CTX)] == matches, text


def test_disabled_or_missing_tools_are_not_matched() -> None:
    r, _ = recognizer(disabled_tools=("core.clock.time",))
    assert not r.recognize("what time is it", CTX)
    r, _ = recognizer(tools=EXTRA_TOOLS)
    assert not r.recognize("what time is it", CTX)


def test_locales() -> None:
    r, _ = recognizer()
    assert r.recognize("what time is it", CTX.model_copy(update={"language": "en-GB"}))
    assert not r.recognize("what time is it", CTX.model_copy(update={"language": "fr"}))


@pytest.mark.parametrize(
    ("sentence", "more", "why"),
    [
        ("count {1..2000:n} sheep", {}, None),
        ("count {1..2001:n} sheep", {}, "{1..2001} has too many numbers"),
        (
            "count {n} sheep",
            {"lists": {"n": {"range": {"from": 1, "to": 9000}}}},
            "{n} has too many",
        ),
        (
            "count {n} sheep",
            {"lists": {"n": {"range": {"from": 1, "to": 1500, "fractions": "halves"}}}},
            "{n} has too many numbers",
        ),
        (
            "count {n} sheep",
            {"lists": {"n": {"range": {"from": 1, "to": 9000, "words": False}}}},
            None,
        ),
        ("count <n> sheep", {"expansion_rules": {"n": "{1..9000:n}"}}, "{1..9000} has too many"),
        ("count {10..1:n} sheep", {}, "{10..1} has no numbers in it"),
    ],
)
def test_a_range_that_would_hold_everyone_up_is_left_out(
    sentence: str, more: dict[str, object], why: str | None
) -> None:
    """Every number of a range that is said in words is worked out when the range is first used."""
    source = {"intents": {"test.count": {"data": [{"sentences": [sentence]}]}}, **more}
    r, problems = recognizer(
        {"clock": {"en": CLOCK_SENTENCES}, "x": {"en": json.dumps(source)}},
        {**CLOCK_TOOLS, "test.count": ToolSpec(id="test.count", arguments={"n": "integer"})},
    )
    assert [why in p for p in problems if why] == ([True] if why else [])
    assert bool(r.recognize("count 12 sheep", CTX)) == (why is None)
    assert r.recognize("what time is it", CTX)


def test_problems_leave_the_source_out() -> None:
    sources = {
        "bad json": {"en": "{"},
        "not object": {"en": "[]"},
        "bad template": {
            "en": json.dumps(
                {"intents": {"core.clock.time": {"data": [{"sentences": ["what (time"]}]}}}
            )
        },
        "bad section": {"en": json.dumps({"lists": []})},
        "clash a": {"en": json.dumps({"lists": {"unit": {"values": ["a"]}}})},
        "clash b": {"en": json.dumps({"lists": {"unit": {"values": ["b"]}}})},
        "clock": {"en": CLOCK_SENTENCES},
    }
    r, problems = recognizer(sources)
    assert len(problems) == 5
    assert any(p.startswith("bad json (en): not valid JSON") for p in problems)
    assert any("already defined differently" in p for p in problems)
    assert r.health().state == "degraded"
    assert r.recognize("what time is it", CTX)


def test_intents_from_several_sources_merge() -> None:
    more = json.dumps({"intents": {"core.clock.time": {"data": [{"sentences": ["time check"]}]}}})
    r, problems = recognizer({"clock": {"en": CLOCK_SENTENCES}, "custom": {"en": more}})
    assert problems == ()
    assert r.recognize("time check", CTX)
    assert r.recognize("what time is it", CTX)


def test_only_a_file_that_changed_is_parsed_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nobody is answered while sentences are parsed, and a display declares its own each time it
    connects."""

    def display(sentence: str) -> dict[str, dict[str, str]]:
        own = {"intents": {"test.convert": {"data": [{"sentences": [sentence]}]}}}
        return {"clock": {"en": CLOCK_SENTENCES}, "display": {"en": json.dumps(own)}}

    parsed: list[str] = []

    def parse(text: str, **more: Any) -> Any:
        parsed.append(text)
        return parse_sentence(text, **more)

    monkeypatch.setattr("hassil.intents.parse_sentence", parse)
    tools = {**CLOCK_TOOLS, "test.convert": ToolSpec(id="test.convert")}
    r, _ = recognizer(display("show the first thing"), tools)
    assert r.recognize("show the first thing", CTX)
    parsed.clear()
    assert r.load_sentences(display("show the other thing"), tools) == ()
    assert [m.tool_id for m in r.recognize("show the other thing", CTX)] == ["test.convert"]
    assert [m.tool_id for m in r.recognize("what time is it", CTX)] == ["core.clock.time"]
    assert not r.recognize("show the first thing", CTX)
    assert parsed == ["show the other thing"]


def test_a_sentence_follows_a_rule_of_another_file() -> None:
    """What the rule was before is not kept with the sentence."""

    def sources(**rules: str) -> dict[str, dict[str, str]]:
        return {
            "own": {"en": said_with("<greet> {words}")},
            "rules": {"en": json.dumps({"expansion_rules": rules})},
        }

    r, _ = recognizer(sources(greet="<good> morning", good="good"), EXTRA_TOOLS)
    assert r.recognize("good morning everyone", CTX)
    for rules, said in (
        ({"greet": "<good> evening", "good": "good"}, "good evening everyone"),
        ({"greet": "<good> evening", "good": "lovely"}, "lovely evening everyone"),
        ({"greet": "<good> morning", "good": "good"}, "good morning everyone"),
    ):
        assert r.load_sentences(sources(**rules), EXTRA_TOOLS) == ()
        [match] = r.recognize(said, CTX)
        assert match.arguments == {"words": "everyone"}
    assert not r.recognize("good evening everyone", CTX)


def test_a_rule_that_no_file_has_matches_nothing() -> None:
    """hassil gives up on the whole request over one."""
    own = {"en": said_with("<greeting> {words}", "say {words}")}
    regional = {"en-GB": json.dumps({"expansion_rules": {"other": "what"}})}
    r, problems = recognizer({"clock": {"en": CLOCK_SENTENCES}, "own": own, "more": regional})
    assert problems == ("own (en): there is no rule <greeting>",)
    for language in ("en", "en-GB"):
        ctx = CTX.model_copy(update={"language": language})
        assert not r.recognize("good morning everyone", ctx)
        assert [m.tool_id for m in r.recognize("say good morning", ctx)] == ["test.say"]
        assert [m.tool_id for m in r.recognize("what time is it", ctx)] == ["core.clock.time"]
    # Once a file has it, it is matched.
    rule = {"en": json.dumps({"expansion_rules": {"greeting": "good morning"}})}
    assert r.load_sentences({"own": own, "rule": rule}, EXTRA_TOOLS) == ()
    assert r.recognize("good morning everyone", CTX)


def test_no_sentences_is_down() -> None:
    r, _ = recognizer({}, {})
    assert r.health().state == "down"
    assert not r.recognize("what time is it", CTX)
    assert TemplateIntents.manifest().kinds == ("intent",)


def test_coerce_and_fit() -> None:
    assert coerce("string", " hi ") == "hi"
    assert coerce("string", 5) == "5"
    assert coerce("string", "  ") is None
    assert coerce("string", None) is None
    assert coerce("integer", 3) == 3
    assert coerce("integer", "-4") == -4
    assert coerce("integer", "4.5") is None
    assert coerce("integer", True) is None
    assert coerce("number", 2) == 2
    assert coerce("number", "2.5") == 2.5
    assert coerce("number", "lots") is None
    assert coerce("number", False) is None
    assert coerce("boolean", True) is True
    assert coerce("boolean", "yes") is None
    assert coerce("object", {}) is None
    spec = ToolSpec(id="a.b", arguments={"x": "integer", "y": "string?"})
    assert fit_arguments(spec, {"x": "1"}) == {"x": 1}
    assert fit_arguments(spec, {"x": "1", "y": "z"}) == {"x": 1, "y": "z"}
    assert fit_arguments(spec, {"y": "z"}) is None
    assert fit_arguments(spec, {"x": "1", "other": "z"}) is None
    assert fit_arguments(spec, {"x": "one"}) is None


# core.skill.clock


def clock(now: Instant) -> ClockSkill:
    return ClockSkill(FakeHost(), NoSettings(), now=lambda: now)


async def test_clock_tools() -> None:
    now = Instant.from_utc(2026, 12, 16, 22, 51)
    skill = clock(now)
    assert isinstance(skill, Skill)
    assert skill.health().state == "ok"
    t = await skill.run("core.clock.time", {}, CTX)
    assert t.key == "core.clock.time"
    assert t.facts["now"] == InstantFact.of(now)
    assert t.facts["zone"] == TextFact(value="Europe/London")
    d = await skill.run("core.clock.date", {}, CTX)
    assert d.facts["date"] == DateFact(iso="2026-12-16")
    day = await skill.run("core.clock.day_of_week", {}, CTX)
    assert day.key == "core.clock.day"
    assert (await skill.run("clock.nothing", {}, CTX)).severity == "error"


async def test_clock_date_is_the_households() -> None:
    late = Instant.from_utc(2026, 12, 16, 23, 30)
    tokyo = CTX.model_copy(update={"timezone": "Asia/Tokyo"})
    d = await clock(late).run("core.clock.date", {}, tokyo)
    assert d.facts["date"] == DateFact(iso="2026-12-17")
    bad = CTX.model_copy(update={"timezone": "Not/AZone"})
    t = await clock(late).run("core.clock.time", {}, bad)
    assert t.facts["zone"] == TextFact(value="UTC")


def test_time_across_a_dst_change() -> None:
    # The clocks go back at 02:00 BST on 25 October 2026: 00:30 and 01:30 UTC read 1:30 twice.
    before = Instant.from_utc(2026, 10, 25, 0, 30)
    after = Instant.from_utc(2026, 10, 25, 1, 30)
    zone = "Europe/London"
    fact_before = InstantFact.of(before)
    fact_after = InstantFact.of(after)
    assert formatting.fact(fact_before, zone, before, "time") == "1:30 am"
    assert formatting.fact(fact_after, zone, after, "time") == "1:30 am"
    spring = Instant.from_utc(2026, 3, 29, 1, 0)  # 01:00 GMT becomes 02:00 BST
    assert formatting.fact(InstantFact.of(spring), zone, spring, "time") == "2 am"


def test_date_formatting_and_specs() -> None:
    now = Instant.from_utc(2026, 12, 16, 10, 0)
    zone = "Europe/London"
    assert formatting.ordinal(1) == "1st"
    assert formatting.ordinal(2) == "2nd"
    assert formatting.ordinal(3) == "3rd"
    assert formatting.ordinal(11) == "11th"
    assert formatting.ordinal(22) == "22nd"
    assert (
        formatting.fact(DateFact(iso="2026-12-16"), zone, now) == "Wednesday the 16th of December"
    )
    assert formatting.fact(DateFact(iso="2027-01-01"), zone, now) == "Friday the 1st of January"
    said = formatting.fact(DateFact(iso="2028-01-01"), zone, now)
    assert said == "Saturday the 1st of January 2028"
    assert formatting.fact(DateFact(iso="2026-12-16"), zone, now, "day") == "Wednesday"
    stamp = InstantFact.of(now)
    assert formatting.fact(stamp, zone, now, "date") == "Wednesday the 16th of December"
    assert formatting.fact(stamp, zone, now, "day") == "Wednesday"
    assert (
        formatting.render("{{x}} {d:day}", {"d": DateFact(iso="2026-12-16")}, zone, now)
        == "{x} Wednesday"
    )
    with pytest.raises(KeyError):
        formatting.render("{missing}", {}, zone, now)


def test_plain_responder_says_the_clock() -> None:
    now = Instant.now()
    line = plain_reply(Outcome(key="core.clock.time", facts={"now": InstantFact.of(now)}), "UTC")
    assert line.startswith("It's ")
    assert plain_reply(
        Outcome(key="core.clock.day", facts={"date": DateFact(iso="2026-12-16")})
    ) == ("It's Wednesday.")
    assert plain_reply(Outcome(key="core.clock.date")) == "Done."


PEOPLE = {"p1": "Sam", "p2": "Mary Ann"}


@pytest.mark.parametrize(
    ("text", "answer", "expected"),
    [
        ("it's Sam, set a timer for five minutes", False, ("p1", "set a timer for five minutes")),
        ("Set a timer for 5 minutes, it's Sam.", False, ("p1", "Set a timer for 5 minutes")),
        ("It\u2019s Sam.", False, ("p1", "")),
        ("its sam", False, ("p1", "")),
        ("I'm Mary Ann turn on the lights", False, ("p2", "turn on the lights")),
        ("turn off the lights this is sam", False, ("p1", "turn off the lights")),
        ("It's Sam's turn to cook", False, None),
        ("I'm going to bed", False, None),
        ("Sam", False, None),
        ("Sam", True, ("p1", "")),
        ("It's Robin.", False, None),
        ("It's Robin.", True, (None, "")),
        ("it's raining in the kitchen", True, None),
    ],
)
def test_claims_are_heard_around_a_request(
    text: str, answer: bool, expected: tuple[str | None, str] | None
) -> None:
    found = find_claim(text, "en-GB", PEOPLE, answer=answer)
    assert (None if found is None else (found.person_id, found.text)) == expected


def test_claims_need_a_known_language_and_people() -> None:
    assert find_claim("it's Sam", "fr", PEOPLE) is None
    assert find_claim("it's Sam", "en", {}) is None
    assert find_claim("it's Sam", "en", {"p3": "  "}) is None
