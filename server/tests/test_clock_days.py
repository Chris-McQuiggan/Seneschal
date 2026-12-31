"""What `core.skill.clock` says of other places and other days: what people ask, and what comes of
it."""

from __future__ import annotations

from functools import cache
from importlib import resources

import pytest
from whenever import Date, Instant

from seneschal.api import (
    DECLINED,
    ArgumentValue,
    CountFact,
    DateFact,
    DurationFact,
    InstantFact,
    NoSettings,
    Outcome,
    RequestContext,
    TextFact,
    formatting,
)
from seneschal.core.responder import plain_reply
from seneschal.modules.intent_templates import IntentTemplatesSettings, TemplateIntents
from seneschal.modules.skill_clock import ClockSkill
from seneschal.modules.skill_clock.feasts import FEASTS, coming, feast
from seneschal.modules.skill_clock.places import place
from tests.fakes.host import FakeHost

LONDON = RequestContext(character_id="a", language="en", text="", timezone="Europe/London")
#: Thursday the 18th of March 2027, at 4:30 pm in London, before the clocks change.
NOW = Instant.from_utc(2027, 3, 18, 16, 30)
HOUR = 3_600_000


@cache
def sentences() -> TemplateIntents:
    text = resources.files("seneschal.modules.skill_clock") / "sentences/en.json"
    matcher = TemplateIntents(FakeHost(), IntentTemplatesSettings())
    tools = {tool.id: tool for tool in ClockSkill.manifest().tools}
    assert matcher.load_sentences({"clock": {"en": text.read_text()}}, tools) == ()
    return matcher


async def ask(
    said: str, now: Instant = NOW, context: RequestContext = LONDON, after: str | None = None
) -> Outcome:
    """What comes of the first tool that takes a sentence."""
    context = context.model_copy(update={"text": said, "after": after})
    skill = ClockSkill(FakeHost(), NoSettings(), now=lambda: now)
    for match in sentences().recognize(said, context):
        outcome = await skill.run(match.tool_id, match.arguments, context)
        if outcome.key != DECLINED:
            return outcome
    return Outcome(key=DECLINED)


def said(outcome: Outcome) -> str:
    return plain_reply(outcome, "Europe/London")


@pytest.mark.parametrize(
    ("request_", "reply"),
    [
        ("what time is it in New York", "It's 12:30 pm in New York."),
        ("what time is it now in new york city", "It's 12:30 pm in New York City."),
        ("tell me the time in the Netherlands", "It's 5:30 pm in the Netherlands."),
        ("what's the time in São Paulo", "It's 1:30 pm in Sao Paulo."),
        ("what's the time in the UK", "It's 4:30 pm in the UK."),
        ("what's the time in Honolulu right now", "It's 6:30 am in Honolulu."),
        ("what's the time difference with New York", "It's four hours earlier in New York."),
        ("how many hours ahead is Tokyo", "It's nine hours later in Tokyo."),
        ("what's the time difference with India", "It's five and a half hours later in India."),
        ("how far behind is Lisbon", "It's the same time in Lisbon."),
        ("how many days until Christmas", "It's 282 days until Christmas Day."),
        ("how many sleeps till Mother's Day", "It's 374 days until Mother's Day."),
        ("how many weeks until Christmas", "That's 40 weeks and 2 days."),
        ("how many weeks until the 1st of April", "That's 2 weeks."),
        ("how many weeks until Saturday", None),
        ("how long is it until Friday", None),
        ("how long until six o'clock", "It's one and a half hours until 6 pm."),
        ("how long until four", None),
        ("how long until quarter to five", "It's fifteen minutes until 4:45 pm."),
        ("how long until 7 am", None),
        ("how long until midnight", None),
        ("when is Easter", "Easter Sunday is Sunday the 28th of March."),
        ("when is Christmas next year", None),
        ("what day is the 5th of March", None),
        ("what's the date on Friday", "That's Friday the 19th of March."),
        ("what day is it the day after tomorrow", "That's Saturday the 20th of March."),
        ("what year is it", "It's 2027."),
        ("what month is it", "It's Thursday the 18th of March."),
        ("what week is it", "It's week 11."),
    ],
)
async def test_what_is_asked_gets_its_answer(request_: str, reply: str | None) -> None:
    outcome = await ask(request_)
    assert outcome.key != DECLINED
    if reply is not None:
        assert said(outcome) == reply


async def test_another_day_there_is_said() -> None:
    outcome = await ask("what's the time in Tokyo?")
    line = "{now:time} {day:relative} in {place}"
    assert (
        formatting.render(line, outcome.facts, "Europe/London", NOW) == "1:30 am tomorrow in Tokyo"
    )


async def test_a_time_is_the_next_one_that_a_clock_shows() -> None:
    async def until(words: str) -> tuple[int, str]:
        facts = (await ask(f"how long until {words}")).facts
        left, at = facts["left"], facts["at"]
        assert isinstance(left, DurationFact)
        assert isinstance(at, InstantFact)
        return left.ms, formatting.instant(at.epoch_ms, "Europe/London", NOW)

    assert await until("four") == (11.5 * HOUR, "tomorrow at 4 am")
    assert await until("7 am") == (14.5 * HOUR, "tomorrow at 7 am")
    assert await until("7 pm") == (2.5 * HOUR, "at 7 pm")
    assert await until("midnight") == (7.5 * HOUR, "tomorrow at midnight")
    assert await until("noon") == (19.5 * HOUR, "tomorrow at noon")
    assert await until("half past four") == (12 * HOUR, "tomorrow at 4:30 am")


async def test_the_clocks_change_before_the_time() -> None:
    """The night of the 27th of March 2027 has an hour less in London."""
    evening = Instant.from_utc(2027, 3, 27, 22)
    outcome = await ask("how long until 7 am", evening)
    assert outcome.facts["left"] == DurationFact(ms=8 * HOUR)


async def test_a_country_with_several_times_asks_for_a_city() -> None:
    outcome = await ask("what's the time in Canada")
    assert outcome.key == "core.clock.which_city"
    assert outcome.ask is not None
    assert (outcome.ask.argument, outcome.ask.words) == ("place", True)
    skill = ClockSkill(FakeHost(), NoSettings(), now=lambda: NOW)
    there = await skill.run("core.clock.elsewhere", {"place": "in Toronto"}, LONDON)
    assert said(there) == "It's 12:30 pm in Toronto."
    other = await skill.run("core.clock.elsewhere", {"place": "turn off the lights"}, LONDON)
    assert other.key == DECLINED


async def test_another_place_can_follow_only_a_place() -> None:
    assert (await ask("and in Paris")).key == DECLINED
    outcome = await ask("and in Paris", after="core.clock.elsewhere")
    assert said(outcome) == "It's 5:30 pm in Paris."


@pytest.mark.parametrize("where", ["the kitchen", "Narnia", "my bedroom", ""])
def test_what_is_no_place_here_is_for_others(where: str) -> None:
    assert place(where) is None


def test_every_place_of_the_file_is_in_a_zone_that_exists() -> None:
    for name in ("the UK", "Beijing", "Mumbai", "the UAE", "St. Louis", "Saint Petersburg", "Rio"):
        found = place(name)
        assert found is not None, name
        assert found.zone is not None


async def test_the_day_itself_is_today() -> None:
    outcome = await ask("how many days until St Patrick's Day", Instant.from_utc(2027, 3, 17, 9))
    assert said(outcome) == "Saint Patrick's Day is today."
    assert (await ask("what day is the 18th of March")).key == "core.clock.is_today"
    # After it, the next one is next year's.
    later = await ask("how many days until St Patrick's Day")
    assert later.facts["days"] == CountFact(value=365, unit="day")


@pytest.mark.parametrize(
    ("name", "days"),
    [
        ("pancake_day", "2027-02-09"),
        ("mothers_day", "2027-03-07"),
        ("good_friday", "2027-03-26"),
        ("easter_monday", "2027-03-29"),
        ("fathers_day", "2027-06-20"),
        ("thanksgiving", "2027-11-25"),
    ],
)
def test_days_that_move(name: str, days: str) -> None:
    assert FEASTS[name].of(2027).format_iso() == days


def test_some_days_are_others_elsewhere() -> None:
    def day(name: str, language: str) -> str:
        found = feast(name, language)
        assert found is not None
        return found.of(2027).format_iso()

    assert day("mothers_day", "en-US") == "2027-05-09"
    assert day("mothers_day", "en_GB") == "2027-03-07"
    assert day("fathers_day", "en-AU") == "2027-09-05"
    assert day("thanksgiving", "en-CA") == "2027-10-11"
    assert feast("nothing", "en") is None


async def test_next_year() -> None:
    outcome = await ask("when is Christmas next year")
    assert outcome.facts == {
        "date": DateFact(iso="2028-12-25"),
        "what": TextFact(value="Christmas Day"),
    }
    assert coming(FEASTS["easter"], Date(2027, 3, 18)).format_iso() == "2027-03-28"


@pytest.mark.parametrize(
    "words",
    ["how long is left on the pasta timer", "what day is the dentist", "how long until my alarm"],
)
async def test_what_is_for_other_skills(words: str) -> None:
    assert (await ask(words)).key == DECLINED


def test_arguments_are_the_tools_own() -> None:
    found: dict[str, ArgumentValue] = {}
    for match in sentences().recognize("how many weeks until Easter", LONDON):
        found |= match.arguments
    assert found == {"feast": "easter", "weeks": "yes"}
