"""`core.skill.timers`: what comes of the ways people ask for timers, with the ones there are, in a
home whose Home Assistant finds and changes them as the real one does
(docs/modules/skill-timers.md)."""

from __future__ import annotations

import random
from collections.abc import Iterable, Iterator

import pytest

from seneschal.api import Outcome, RequestContext, TextFact
from seneschal.core.characters import Permissions
from seneschal.core.conversation import AFTER_S, Reply
from seneschal.core.rooms import RoomSettings
from seneschal.modules.skill_homeassistant import HomeAssistantSkill
from tests.fakes.timers import PLACES, HaTimer, TimersHa, registries
from tests.test_admin_api import Api

MINUTE = 60


class Home:
    def __init__(self, api: Api) -> None:
        self.api, self.ha = api, TimersHa()
        self.now = 1000.0
        api.ha.handlers.update({**registries(), **self.ha.handlers})

    async def say(self, text: str, place: str | None = "study") -> Reply:
        """What comes of something said to a satellite, or typed in a chat."""
        return await self.api.core.conversation.handle(
            self.api.core.known["isabeau"],
            text,
            language="en",
            conversation_id=f"c-{place}",
            device_id=f"dev-{place}" if place else None,
            satellite_id=f"assist_satellite.{place}" if place else None,
        )

    async def goes(self, *turns: tuple[str, str], place: str | None = "study") -> Reply:
        """A conversation: what is said, and what comes of each. The last reply."""
        reply = None
        for said, outcome in turns:
            reply = await self.say(said, place)
            assert (said, short(reply)) == (said, outcome), reply.text
        assert reply is not None
        return reply

    def listens(self, place: str = "study") -> None:
        """The satellite listens for more after its reply, without its wake word."""
        listening = self.api.core.conversation._listening  # pyright: ignore[reportPrivateUsage]
        listening.tell(f"c-{place}", "isabeau", None, "asked")

    @property
    def running(self) -> list[str]:
        return self.ha.running

    def each[T](self, cases: Iterable[T]) -> Iterator[T]:
        """The cases one after another, each with no timers and nothing said before it."""
        for case in cases:
            self.ha.timers.clear()
            self.now += 1000
            yield case


def short(reply: Reply) -> str:
    """A reply's outcome without what is always there: `timer_started`, `timer.which`."""
    return (reply.outcome_key or "").removeprefix("core.").removeprefix("ha.done.")


@pytest.fixture
async def home(api: Api, monkeypatch: pytest.MonkeyPatch) -> Home:
    home = Home(api)
    assert await api.core.rooms.refresh()
    monkeypatch.setattr(api.core.conversation, "_clock", lambda: home.now)
    return home


# Starting one.


async def test_what_home_assistant_does_later_is_not_said_to_be_taken_back(home: Home) -> None:
    for words in home.each(("cancel that", "undo that", "Don't do that!", "stop it")):
        await home.goes(("turn off the study light in five minutes", "later"))
        reply = await home.goes((words, "ha.error.on_its_way"), (words, "ha.error.on_its_way"))
        assert not reply.continue_conversation
    # Only that, only right after it, and not what merely ends a conversation.
    await home.goes(("turn off the study light in five minutes", "later"))
    home.listens()
    assert short(await home.say("never mind")) != "ha.error.on_its_way"
    await home.goes(("set a ten minute timer", "timer_started"), ("cancel that", "timer_cancelled"))
    await home.goes(("turn off the study light in five minutes", "later"))
    home.now += 1000
    assert short(await home.say("cancel that")) != "ha.error.on_its_way"


async def test_a_timer_may_be_stopped_by_its_name_alone(home: Home) -> None:
    await home.goes(("set a pasta timer for nine minutes", "timer_started"))
    assert short(await home.say("stop the washing")) != "timer_cancelled"
    assert len(home.running) == 1
    await home.goes(("stop the pasta", "timer_cancelled"))
    assert home.running == []


async def test_quiet_is_never_not_understood(home: Home) -> None:
    for words in home.each(("be quiet", "shut up", "stop talking")):
        assert short(await home.say(words)) == "ask.cancelled"


async def test_only_a_timer_is_the_ten_minute_one(home: Home) -> None:
    await home.goes(("set a ten minute timer", "timer_started"))
    await home.goes(("turn on the study light", "turned_on"))
    await home.goes(("cancel the ten minute one", "timer_cancelled"))
    assert home.running == []


async def test_one_is_started_and_that_is_taken_back(home: Home) -> None:
    await home.goes(("set a ten minute timer", "timer_started"))
    assert home.running == ["timer 10:00 at study"]
    assert home.ha.asked == ["set a timer for 10 minutes"]
    await home.goes(("cancel that", "timer_cancelled"))
    assert home.running == []
    # That is no other timer, nor the cancelling, unless it is said so.
    home.ha.start("study", 5 * MINUTE, "rice")
    await home.goes(("cancel that", "ha.no_match"))
    home.ha.timers.clear()
    await home.goes(("cancel the timer", "timer.not_found"))


async def test_one_that_was_cancelled_comes_back(home: Home) -> None:
    home.ha.start("study", 10 * MINUTE, "pasta", left=4 * MINUTE)
    await home.goes(("cancel the timer", "timer_cancelled"), ("bring it back", "timer_started"))
    assert home.running == ["pasta 4:00 at study"]
    await home.goes(("cancel it", "timer_cancelled"), ("undo that", "timer_started"))
    assert home.running == ["pasta 4:00 at study"]


async def test_ways_to_start_one(home: Home) -> None:
    ways = {
        "set a timer for an hour and a half": "timer 1:30:00 at study",
        "time the eggs for six minutes": "eggs 6:00 at study",
        "let me know in twenty minutes": "timer 20:00 at study",
        "set a 10-minute pasta timer": "pasta 10:00 at study",
        "set another timer for 90 seconds": "timer 1:30 at study",
        "set a timer for 120 minutes": "timer 2:00:00 at study",
        "set a timer for one minute for the soup and bread": "soup and bread 1:00 at study",
    }
    for said, running in home.each(ways.items()):
        home.ha.start("kitchen", 5 * MINUTE)
        await home.goes((said, "timer_started"))
        assert home.running == sorted([running, "timer 5:00 at kitchen"])


async def test_several_in_one_sentence(home: Home) -> None:
    ways = {
        "set timers for five and ten minutes": ["timer 10:00 at study", "timer 5:00 at study"],
        "set a five and a ten minute timer": ["timer 10:00 at study", "timer 5:00 at study"],
        "set a timer for five minutes and another for ten": [
            "timer 10:00 at study",
            "timer 5:00 at study",
        ],
        "set a five minute timer for the eggs and a ten minute timer for the rice": [
            "eggs 5:00 at study",
            "rice 10:00 at study",
        ],
        "set a timer for the eggs for five minutes and the rice for ten minutes": [
            "eggs 5:00 at study",
            "rice 10:00 at study",
        ],
        "set a five minute timer for the eggs and bacon": ["eggs and bacon 5:00 at study"],
        "set a timer for an hour and ten minutes": ["timer 1:10:00 at study"],
    }
    for said, running in home.each(ways.items()):
        await home.goes((said, "timer_started"))
        assert home.running == running, said


async def test_several_things_done_in_one_sentence(home: Home) -> None:
    for minutes, name in ((10, "pasta"), (5, "rice"), (7, "soup")):
        home.ha.start("study", minutes * MINUTE, name)
    await home.goes(("cancel the pasta timer and pause the rice timer", "timer_paused"))
    assert home.running == ["rice 5:00 paused at study", "soup 7:00 at study"]
    said = "add a minute to the rice timer and two minutes to the soup timer"
    await home.goes((said, "timer_changed"))
    assert home.running == ["rice 6:00 paused at study", "soup 9:00 at study"]
    # What puts the first one right is one of them.
    await home.goes(("set a timer for four minutes. No, eight minutes.", "timer_started"))
    assert home.running == [
        "rice 6:00 paused at study",
        "soup 9:00 at study",
        "timer 8:00 at study",
    ]


async def test_what_was_done_in_one_sentence_is_them(home: Home) -> None:
    both = "set a five minute timer for the eggs and a ten minute timer for the rice"
    home.ha.start("study", 20 * MINUTE)
    before = ["timer 20:00 at study"]
    for said, outcome in {
        "cancel them": "timer_cancelled",
        "cancel both of them": "timer_cancelled",
        "cancel that": "timer_cancelled",
        "undo that": "timer_cancelled",
        # It has to ask which of the two.
        "cancel it": "timer.which",
    }.items():
        await home.goes((both, "timer_started"))
        assert home.running == ["eggs 5:00 at study", "rice 10:00 at study", *before]
        await home.goes((said, outcome))
        if outcome == "timer.which":
            await home.goes(("both", "timer_cancelled"))
        assert home.running == before, said
        # What was cancelled together comes back together.
        await home.goes(("undo that", "timer_resumed"))
        assert home.running == ["eggs 5:00 at study", "rice 10:00 at study", *before]
        await home.goes(("cancel them", "timer_cancelled"))
    # Only those that were set along with something else.
    await home.goes(("add a minute to the timer and set a timer for four minutes", "timer_started"))
    assert home.running == ["timer 21:00 at study", "timer 4:00 at study"]
    await home.goes(("cancel that", "timer_cancelled"))
    assert home.running == ["timer 21:00 at study"]


async def test_several_things_done_in_one_sentence_are_taken_back(home: Home) -> None:
    home.ha.start("study", 10 * MINUTE, "pasta")
    home.ha.start("study", 5 * MINUTE, "rice")
    was = ["pasta 10:00 at study", "rice 5:00 at study"]
    said = "add a minute to the pasta timer and two minutes to the rice timer"
    await home.goes((said, "timer_changed"))
    assert home.running == ["pasta 11:00 at study", "rice 7:00 at study"]
    await home.goes(("undo that", "timer_changed"))
    assert home.running == was
    await home.goes(("cancel the pasta timer and the rice timer", "timer_cancelled"))
    assert home.running == []
    await home.goes(("bring them back", "timer_resumed"))
    assert home.running == was
    await home.goes(("pause the pasta timer and pause the rice timer", "timer_paused"))
    await home.goes(("go on", "timer_resumed"))
    assert home.running == was
    # Of different things, the last one is, and the reply says so.
    await home.goes(("pause the pasta timer and cancel the rice timer", "timer_cancelled"))
    reply = await home.goes(("undo that", "timer_started"))
    assert "rice" in reply.text
    assert home.running == ["pasta 10:00 paused at study", "rice 5:00 at study"]


async def test_the_answer_to_a_question_belongs_to_its_sentence(home: Home) -> None:
    await home.goes(("set a timer for five minutes and set a pasta timer", "timer.how_long"))
    await home.goes(("ten minutes", "timer_started"))
    assert home.running == ["pasta 10:00 at study", "timer 5:00 at study"]
    await home.goes(("cancel them", "timer_cancelled"))
    assert home.running == []


async def test_it_asks_for_how_long(home: Home) -> None:
    answers = {
        "ten minutes": "timer 10:00 at study",
        "Ten.": "timer 10:00 at study",
        "for an hour and a quarter please": "timer 1:15:00 at study",
        "make it twenty seconds": "timer 0:20 at study",
        "five minutes for the eggs": "eggs 5:00 at study",
        "set a timer for ten minutes": "timer 10:00 at study",
    }
    for answer, running in home.each(answers.items()):
        assert (await home.goes(("set a timer", "timer.how_long"))).continue_conversation
        await home.goes((answer, "timer_started"))
        assert home.running == [running]


async def test_words_that_are_no_length(home: Home) -> None:
    await home.goes(("set a pasta timer", "timer.how_long"), ("what time is it", "clock.time"))
    # The question is gone then.
    await home.goes(("set a pasta timer", "timer.how_long"), ("never mind", "ask.cancelled"))
    assert home.running == []
    reply = await home.goes(("set a pasta timer", "timer.how_long"), ("ten", "timer_started"))
    assert "pasta" in reply.text
    assert home.running == ["pasta 10:00 at study"]


async def test_the_timer_may_be_one_that_is_paused(home: Home) -> None:
    home.ha.start("study", 10 * MINUTE, "pasta").status = "paused"
    await home.goes(("start the timer", "timer_resumed"))
    assert home.running == ["pasta 10:00 at study"]
    await home.goes(("start the timer", "timer.how_long"), ("bananas", "ha.no_match"))
    # One that has a name is no other.
    await home.goes(("start the rice timer", "timer.how_long"), ("twelve", "timer_started"))
    assert home.running == ["pasta 10:00 at study", "rice 12:00 at study"]


async def test_it_was_to_be_another_length(home: Home) -> None:
    corrections = "make it fifteen minutes", "no, fifteen minutes", "I meant fifteen", "no, 15"
    for said in home.each(corrections):
        await home.goes(("set a pasta timer for ten minutes", "timer_started"))
        await home.goes((said, "timer_started"))
        assert home.running == ["pasta 15:00 at study"]


async def test_what_was_said_too_long_ago(home: Home) -> None:
    await home.goes(("set a timer for ten minutes", "timer_started"))
    home.now += AFTER_S
    await home.goes(("no, fifteen minutes", "ha.no_match"))
    await home.goes(("cancel that", "ha.no_match"))
    assert home.running == ["timer 10:00 at study"]


async def test_a_number_alone_is_in_what_it_was_said_in(home: Home) -> None:
    await home.goes(("set a timer for thirty seconds", "timer_started"))
    await home.goes(("no, forty", "timer_started"))
    assert home.running == ["timer 0:40 at study"]
    await home.goes(("make it two hours", "timer_started"), ("I said three", "timer_started"))
    assert home.running == ["timer 3:00:00 at study"]


async def test_while_it_listens_for_more(home: Home) -> None:
    """Such words end the conversation otherwise."""
    for said in home.each(("cancel that", "Stop that.", "cancel it", "cancel")):
        await home.goes(("set a timer for ten minutes", "timer_started"))
        home.listens()
        await home.goes((said, "timer_cancelled"))
        # Now they do: that one is gone, and they are for no other.
        home.ha.start("study", 5 * MINUTE)
        home.listens()
        await home.goes((said, "ask.cancelled"))
        assert home.running == ["timer 5:00 at study"]
    for said in home.each(("never mind", "no thanks", "stop talking")):
        await home.goes(("set a timer for ten minutes", "timer_started"))
        home.listens()
        await home.goes((said, "ask.cancelled"))
        assert home.running == ["timer 10:00 at study"]


async def test_a_question_is_what_is_cancelled(home: Home) -> None:
    await home.goes(("set a timer for ten minutes", "timer_started"))
    await home.goes(("set a timer for twenty minutes", "timer_started"))
    home.now += 2 * AFTER_S
    await home.goes(("pause the timer", "timer.which"))
    home.listens()
    await home.goes(("cancel that", "ask.cancelled"))
    assert home.running == ["timer 10:00 at study", "timer 20:00 at study"]


# Which one is meant.


async def test_it_asks_which(home: Home) -> None:
    answers = {
        "the pasta one": ["rice"],
        "pasta": ["rice"],
        "the rice timer": ["pasta"],
        "the 5 minute one": ["pasta"],
        "five minutes": ["pasta"],
        "the ten minute pasta one": ["rice"],
        # As they are told: what ends first comes first.
        "the first one": ["pasta"],
        "the second": ["rice"],
        "both of them": [],
        "all": [],
        "never mind": ["pasta", "rice"],
    }
    for answer, left in home.each(answers.items()):
        home.ha.start("study", 10 * MINUTE, "pasta")
        home.ha.start("study", 5 * MINUTE, "rice")
        reply = await home.goes(("cancel the timer", "timer.which"))
        assert reply.continue_conversation
        assert reply.text.index("rice") < reply.text.index("pasta")
        await home.goes((answer, "timer_cancelled" if len(left) < 2 else "ask.cancelled"))
        assert [timer.split()[0] for timer in home.running] == left


async def test_one_that_is_named(home: Home) -> None:
    everything = {"beef lasagne", "eggs", "rice", "timer"}
    requests = {
        "cancel the lasagne timer": {"beef lasagne"},
        "cancel the lasagna timer": {"beef lasagne"},
        "cancel the beef timer": {"beef lasagne"},
        "cancel the egg timer": {"eggs"},
        "cancel the boiled egg timer": {"eggs"},
        "cancel the timer for the rice": {"rice"},
        "cancel the four minute timer": {"timer"},
        "cancel the last timer": {"timer"},
        "cancel both my timers": everything,
        "cancel the timers": everything,
        "cancel all timers": everything,
    }
    for said, cancelled in home.each(requests.items()):
        for minutes, name in ((40, "beef lasagne"), (6, "eggs"), (12, "rice"), (4, None)):
            home.ha.start("study", minutes * MINUTE, name)
        await home.goes((said, "timer_cancelled"))
        assert {t.name or "timer" for t in home.ha.timers if t.running} == everything - cancelled


async def test_the_nearest_is_meant(home: Home) -> None:
    kitchen = home.ha.start("kitchen", 5 * MINUTE)
    home.ha.start("bedroom", 5 * MINUTE)
    # On the same floor.
    reply = await home.goes(("cancel the timer", "timer_cancelled"))
    assert kitchen.status == "cancelled"
    assert "itchen" in reply.text
    # In the same room, on another satellite.
    home.ha.start("kitchen", 5 * MINUTE)
    home.ha.start("desk", 7 * MINUTE)
    await home.goes(("cancel the timer", "timer_cancelled"))
    assert home.running == ["timer 5:00 at bedroom", "timer 5:00 at kitchen"]
    await home.goes(("cancel the bedroom timer", "timer_cancelled"))
    assert home.running == ["timer 5:00 at kitchen"]
    # A name or a room says which it is, wherever.
    home.ha.start("study", 5 * MINUTE)
    home.ha.start("bedroom", 5 * MINUTE, "nap")
    await home.goes(("cancel the nap timer", "timer_cancelled"))
    await home.goes(("cancel the timer in the kitchen", "timer_cancelled"))
    assert home.running == ["timer 5:00 at study"]


async def test_the_one_spoken_of_and_the_other(home: Home) -> None:
    home.ha.start("study", 10 * MINUTE, "pasta")
    home.ha.start("study", 5 * MINUTE, "rice")
    await home.goes(
        ("how long is left on the pasta timer", "ha.query_answer.timer"),
        ("add two minutes to it", "timer_changed"),
        ("pause the other one", "timer_paused"),
        ("cancel that", "timer_resumed"),  # which is what was just done
    )
    assert home.running == ["pasta 12:00 at study", "rice 5:00 at study"]
    await home.goes(
        ("how long is left", "timer.left"), ("cancel the second one", "timer_cancelled")
    )
    assert home.running == ["rice 5:00 at study"]
    # "It" is no other when that one is gone.
    await home.goes(("undo that", "timer_started"), ("cancel it", "timer_cancelled"))
    await home.goes(("pause it", "timer.not_found"))
    assert home.running == ["rice 5:00 at study"]


async def test_it_is_left_open_which(home: Home) -> None:
    for said in home.each(("cancel a timer", "cancel one of my timers", "stop any timer")):
        home.ha.start("study", 10 * MINUTE, "pasta")
        home.ha.start("study", 5 * MINUTE, "rice")
        await home.goes(("how long is left on the pasta timer", "ha.query_answer.timer"))
        await home.goes((said, "timer.which"), ("rice", "timer_cancelled"))
        # With one there is nothing to ask.
        await home.goes(("pause a timer", "timer_paused"), ("cancel a timer", "timer_cancelled"))
    for said in home.each(("cancel one of them", "pause one of those")):
        home.ha.start("study", 10 * MINUTE, "pasta")
        home.ha.start("study", 5 * MINUTE, "rice")
        await home.goes((said, "ha.no_match"))
        await home.goes(("what timers are running", "timer.left"), (said, "timer.which"))


async def test_no_such_timer(home: Home) -> None:
    reply = await home.goes(("cancel the pasta timer", "timer.not_found"))
    assert "pasta" in reply.text
    home.ha.start("study", 5 * MINUTE, "rice")
    reply = await home.goes(("pause the pasta timer", "timer.not_found"))
    assert "rice" in reply.text
    await home.goes(("cancel the ten minute timer", "timer.not_found"))
    await home.goes(("cancel the timer in the bedroom", "timer.not_found"))
    assert home.running == ["rice 5:00 at study"]


async def test_two_that_nothing_tells_apart(home: Home) -> None:
    home.ha.start("study", 5 * MINUTE)
    home.ha.start("study", 5 * MINUTE)
    await home.goes(("pause the timer", "timer.which_alike"), ("no", "ask.cancelled"))
    reply = await home.goes(("cancel the timer", "timer.cancel_alike"), ("no", "ask.cancelled"))
    assert len(home.running) == 2
    await home.goes(("cancel the timer", "timer.cancel_alike"), ("yes please", "timer_cancelled"))
    assert home.running == []
    assert reply.text
    # No other is cancelled with them.
    for place, minutes in (("study", 5), ("study", 5), ("desk", 6)):
        home.ha.start(place, minutes * MINUTE)
    await home.goes(
        ("cancel the five minute timer", "timer.cancel_alike"), ("both", "timer_cancelled")
    )
    assert home.running == ["timer 6:00 at desk"]
    home.ha.start("study", 5 * MINUTE)
    home.ha.start("study", 5 * MINUTE)
    await home.goes(("cancel all timers in the study", "timer_cancelled"))
    assert "timer 5:00 at study" not in home.running


async def test_one_of_two_that_nothing_tells_apart(home: Home) -> None:
    for answer, ended in (("the first one", 0), ("the second", 1), ("only the first", 0)):
        ids = [home.ha.start("study", 5 * MINUTE).timer_id for _ in range(2)]
        await home.goes(("cancel the timer", "timer.cancel_alike"), (answer, "timer_cancelled"))
        assert home.ha.by_id == [("cancel_timer", ids[ended])]
        assert home.running == ["timer 5:00 at study"]
        await home.goes(("cancel the timer", "timer_cancelled"))
        home.ha.by_id.clear()


async def test_a_list_that_cannot_do_it_by_id(home: Home) -> None:
    """Home Assistant's agent is told in words then, and for two alike there are none."""
    home.ha.fixed.add("timer_list.study")
    home.ha.start("study", 5 * MINUTE)
    home.ha.start("study", 6 * MINUTE)
    await home.goes(("cancel the five minute timer", "timer_cancelled"))
    assert home.running == ["timer 6:00 at study"]
    assert home.ha.asked == ["cancel the 5 minute timer"]
    home.ha.start("study", 6 * MINUTE)
    await home.goes(("cancel the timer", "timer.cancel_alike"), ("the first", "timer.alike"))
    assert len(home.running) == 2
    await home.goes(("cancel all timers", "timer.alike"))
    home.ha.timers.clear()
    # An amount of two units goes in two sentences.
    home.ha.start("study", 5 * MINUTE)
    home.ha.asked.clear()
    await home.goes(("add an hour and ten seconds to the timer", "timer_changed"))
    assert home.running == ["timer 1:05:10 at study"]
    assert len(home.ha.asked) == 2


@pytest.mark.parametrize(
    ("said", "came", "then"),
    [
        ("pause the timer", "timer_paused", "5:00 paused"),
        ("add a minute to the timer", "timer_changed", "6:00"),
        ("take a minute off the timer", "timer_changed", "4:00"),
        ("add an hour and a half to the timer", "timer_changed", "1:35:00"),
        ("add an hour and ten seconds to the timer", "timer_changed", "1:05:10"),
    ],
)
async def test_one_of_two_alike_is_paused_or_changed(
    home: Home, said: str, came: str, then: str
) -> None:
    for answer, changed in (("only the first", 1), ("both", 2)):
        for _ in range(2):
            home.ha.start("study", 5 * MINUTE)
        await home.goes((said, "timer.which_alike"), (answer, came))
        assert home.running == sorted(
            [f"timer {then} at study"] * changed + ["timer 5:00 at study"] * (2 - changed)
        )
        # Those are what is taken back.
        await home.goes(("undo that", "timer_resumed" if "paused" in then else "timer_changed"))
        assert home.running == ["timer 5:00 at study"] * 2
        home.ha.timers.clear()
    assert home.ha.asked == []


async def test_a_timer_that_is_called_like_a_room(home: Home) -> None:
    home.ha.start("study", 5 * MINUTE, "kitchen")
    home.ha.start("study", 10 * MINUTE)
    home.ha.start("kitchen", 5 * MINUTE)
    await home.goes(("add a minute to the kitchen timer", "timer_changed"))
    assert "kitchen 6:00 at study" in home.running
    # Home Assistant would tell of the one in that room.
    await home.goes(("how long is left on the kitchen timer", "timer.left"))
    await home.goes(("cancel the kitchen timer", "timer_cancelled"))
    assert home.running == ["timer 10:00 at study", "timer 5:00 at kitchen"]


async def test_a_satellite_that_home_assistant_has_in_another_room(home: Home) -> None:
    # Here the desk is in the bedroom, and the bedroom's satellite in the study.
    for place, room in (("desk", "bedroom"), ("bedroom", "study")):
        path = f"/api/admin/satellites/dev-{place}/room"
        assert (await home.api.call("PUT", path, {"area_id": room}))[0] == 200
    home.ha.start("desk", 5 * MINUTE)
    home.ha.start("bedroom", 5 * MINUTE)
    home.ha.start("hall", 5 * MINUTE)
    await home.goes(("cancel the timer", "timer_cancelled"))
    assert home.running == ["timer 5:00 at desk", "timer 5:00 at hall"]
    home.ha.start("kitchen", 5 * MINUTE)
    await home.goes(("cancel all timers in the bedroom", "timer_cancelled"))
    assert home.running == ["timer 5:00 at hall", "timer 5:00 at kitchen"]


# More time or less.


async def test_more_time_and_less(home: Home) -> None:
    home.ha.start("study", 10 * MINUTE, "pasta", left=4 * MINUTE)
    reply = await home.goes(("add five minutes", "timer_changed"))
    assert "nine minutes" in reply.text
    await home.goes(("cancel that", "timer_changed"))
    assert home.running == ["pasta 4:00 at study"]
    await home.goes(("give it two and a half minutes more", "timer_changed"))
    assert home.running == ["pasta 6:30 at study"]
    await home.goes(("take a minute off", "timer_changed"), ("undo that", "timer_changed"))
    assert home.running == ["pasta 6:30 at study"]
    # Home Assistant would ring it at once.
    reply = await home.goes(("take ten minutes off the timer", "timer.too_much"))
    assert home.running == ["pasta 6:30 at study"]
    await home.goes(("add two hours and five minutes to the pasta timer", "timer_changed"))
    assert home.running == ["pasta 2:11:30 at study"]


async def test_it_asks_how_much(home: Home) -> None:
    home.ha.start("study", 10 * MINUTE)
    reply = await home.goes(("extend the timer", "timer.how_much"), ("five", "timer_changed"))
    assert home.running == ["timer 15:00 at study"]
    await home.goes(("shorten it", "timer.how_much"), ("two minutes", "timer_changed"))
    assert home.running == ["timer 13:00 at study"]
    await home.goes(("shorten it", "timer.how_much"), ("what time is it", "clock.time"))
    assert reply.text


async def test_starting_one_over(home: Home) -> None:
    home.ha.start("study", 10 * MINUTE, "pasta", left=4 * MINUTE)
    await home.goes(("restart the timer", "timer_started"))
    assert home.running == ["pasta 10:00 at study"]
    await home.goes(("change it to 8 minutes", "timer_started"))
    assert home.running == ["pasta 8:00 at study"]
    # One that is paused goes on.
    await home.goes(("pause it", "timer_paused"), ("restart it", "timer_resumed"))
    await home.goes(("pause it", "timer_paused"), ("start it over", "timer_started"))
    assert home.running == ["pasta 8:00 at study"]


async def test_several_at_once(home: Home) -> None:
    for minutes, name in ((10, "pasta"), (5, "rice")):
        home.ha.start("study", minutes * MINUTE, name)
    home.ha.start("bedroom", 20 * MINUTE)
    await home.goes(("add a minute to both timers", "timer_changed"))
    assert home.running == [
        "pasta 11:00 at study",
        "rice 6:00 at study",
        "timer 20:00 at bedroom",
    ]
    await home.goes(("pause them", "timer_paused"), ("go on", "timer_resumed"))
    await home.goes(("pause all timers", "timer_paused"))
    assert all("paused" in timer for timer in home.running)
    await home.goes(("undo that", "timer_resumed"))
    assert not any("paused" in timer for timer in home.running)
    await home.goes(("cancel all timers", "timer_cancelled"), ("undo that", "timer_resumed"))
    assert len(home.running) == 3
    await home.goes(("make them all three minutes", "timer_changed"))
    assert home.running == [
        "pasta 3:00 at study",
        "rice 3:00 at study",
        "timer 3:00 at bedroom",
    ]


async def test_several_by_their_names(home: Home) -> None:
    for minutes, name in ((10, "pasta"), (5, "rice"), (7, "garlic bread")):
        home.ha.start("study", minutes * MINUTE, name)
    await home.goes(("pause the pasta and rice timers", "timer_paused"))
    assert home.running == [
        "garlic bread 7:00 at study",
        "pasta 10:00 paused at study",
        "rice 5:00 paused at study",
    ]
    # They are what is spoken of from then on.
    await home.goes(("go on", "timer_resumed"), ("add a minute to them", "timer_changed"))
    assert home.running == [
        "garlic bread 7:00 at study",
        "pasta 11:00 at study",
        "rice 6:00 at study",
    ]
    reply = await home.goes(("how long is left on the rice and the garlic bread", "timer.left"))
    assert ("rice" in reply.text, "garlic bread" in reply.text, "pasta" in reply.text) == (
        True,
        True,
        False,
    )
    await home.goes(("cancel the pasta, the rice and the garlic bread timers", "timer_cancelled"))
    assert home.running == []


async def test_a_name_with_more_than_one_thing_in_it(home: Home) -> None:
    home.ha.start("study", 10 * MINUTE, "eggs and bacon")
    home.ha.start("study", 5 * MINUTE, "eggs")
    home.ha.start("study", 4 * MINUTE, "toast")
    await home.goes(("cancel the eggs and bacon timer", "timer_cancelled"))
    assert home.running == ["eggs 5:00 at study", "toast 4:00 at study"]
    # The reply says which it was when there is none of the other name.
    reply = await home.goes(("pause the eggs and bacon timers", "timer_paused"))
    assert "eggs timer" in reply.text
    assert home.running == ["eggs 5:00 paused at study", "toast 4:00 at study"]
    # It is asked which when one of the names is of two, unless both are meant.
    home.ha.start("study", 8 * MINUTE, "eggs")
    await home.goes(
        ("cancel the toast and eggs timer", "timer.which"), ("never mind", "ask.cancelled")
    )
    await home.goes(("cancel the toast and eggs timers", "timer_cancelled"))
    assert home.running == []


async def test_pausing_one_and_going_on(home: Home) -> None:
    home.ha.start("study", 10 * MINUTE, "pasta")
    home.ha.start("study", 5 * MINUTE, "rice").status = "paused"
    # Only one of them runs, and only one is paused.
    await home.goes(("pause the timer", "timer_paused"))
    assert home.running == ["pasta 10:00 paused at study", "rice 5:00 paused at study"]
    await home.goes(("resume the rice timer", "timer_resumed"))
    await home.goes(("resume the rice timer", "timer_resumed"))  # it does already
    assert home.running == ["pasta 10:00 paused at study", "rice 5:00 at study"]
    # "Go on" is for what was just paused.
    await home.goes(("go on", "ha.no_match"))
    await home.goes(("resume the timer", "timer_resumed"))
    assert home.running == ["pasta 10:00 at study", "rice 5:00 at study"]


# How long is left.


async def test_how_long_is_left(home: Home) -> None:
    await home.goes(("how long is left", "timer.not_found"))
    await home.goes(("how long is left on the timer", "timer.not_found"))
    await home.goes(("what timers are running", "timer.not_found"))
    home.ha.start("study", 10 * MINUTE, "pasta", left=4 * MINUTE)
    for said in ("how long is left", "is the pasta ready", "when does the timer go off"):
        assert "4 minutes left." in (await home.goes((said, "ha.query_answer.timer"))).text
    home.ha.start("kitchen", 5 * MINUTE)
    home.ha.start("study", 5 * MINUTE).status = "paused"
    # Of those at hand, unless it is about all of them.
    reply = await home.goes(("how long is left", "timer.left"))
    assert "itchen" not in reply.text
    reply = await home.goes(("what timers are running", "timer.left"))
    assert ("itchen" in reply.text, "paused" in reply.text) == (True, True), reply


async def test_what_is_asked_may_be_no_timer(home: Home) -> None:
    home.ha.start("study", 10 * MINUTE, "pasta")
    for said in ("is the washing done", "how long until the train is ready", "is the study ready"):
        await home.goes((said, "ha.no_match.question"))
    await home.goes(("add five minutes to the oven", "ha.no_match"))
    assert home.ha.asked == []


# Those that rang.


async def test_one_that_rang(home: Home) -> None:
    pasta = home.ha.start("study", 10 * MINUTE, "pasta")
    home.ha.start("study", 5 * MINUTE, "rice")
    home.ha.rang(pasta, ago=5)
    # It is that which is to stop, and no other.
    await home.goes(("stop the timer", "timer.silenced"))
    assert home.running == ["rice 5:00 at study"]
    reply = await home.goes(("is the pasta ready", "timer.over"))
    assert "pasta" in reply.text
    await home.goes(("five more minutes", "timer_started"))
    assert home.running == ["pasta 5:00 at study", "rice 5:00 at study"]


async def test_snoozing(home: Home) -> None:
    await home.goes(("snooze", "ha.no_match"))
    home.ha.start("study", 5 * MINUTE, "rice")
    await home.goes(("snooze", "ha.no_match"))
    home.ha.rang(home.ha.start("study", 1 * MINUTE, "school alarm"), ago=5)
    await home.goes(("snooze", "timer.snoozed"))
    assert home.running == ["rice 5:00 at study", "school alarm 9:00 at study"]
    await home.goes(("snooze", "ha.no_match"))  # it has been, already
    home.ha.rang(home.ha.start("study", 1 * MINUTE, "alarm"))
    await home.goes(("snooze for five minutes", "timer.snoozed"))
    assert "alarm 5:00 at study" in home.running


async def test_one_that_rang_a_while_ago(home: Home) -> None:
    home.ha.rang(home.ha.start("study", 10 * MINUTE, "pasta"), ago=200)
    # Nothing else runs that could be meant.
    await home.goes(("cancel the timer", "timer.over"), ("add two minutes", "timer_started"))
    assert home.running == ["pasta 2:00 at study"]
    home.ha.rang(home.ha.start("study", 10 * MINUTE, "bread"), ago=200)
    await home.goes(("add two minutes", "timer_changed"))
    assert home.running == ["pasta 4:00 at study"]
    # Its name says that it is meant, for an hour.
    await home.goes(("how long is left on the bread timer", "timer.over"))
    home.ha.rang(home.ha.start("study", 10 * MINUTE, "soup"), ago=4000)
    await home.goes(("how long is left on the soup timer", "timer.not_found"))


async def test_one_that_rang_in_another_room(home: Home) -> None:
    home.ha.rang(home.ha.start("bedroom", 10 * MINUTE), ago=5)
    home.ha.start("study", 5 * MINUTE)
    await home.goes(("cancel the timer", "timer_cancelled"))
    assert home.running == []
    await home.goes(("cancel the timer", "timer.not_found"))


async def test_one_that_was_said_to_ring_here(home: Home) -> None:
    """It is on another satellite, and was to ring in this room too."""
    home.ha.rang(home.ha.start("kitchen", 10 * MINUTE, "pasta"), ago=5)
    home.ha.start("study", 20 * MINUTE)
    told = Outcome(key="core.timer.finished", facts={"name": TextFact(value="pasta")})
    home.api.core.conversation.announced("dev-study", told, "The pasta timer has finished.")
    await home.goes(("five more minutes", "timer.started"))
    assert home.running == ["pasta 5:00 at kitchen", "timer 20:00 at study"]


# What it leaves to others.


async def test_timers_on_no_list(home: Home) -> None:
    """A satellite that keeps its timers itself: Home Assistant's agent knows them."""
    home.ha.unlisted = {"hall"}
    await home.goes(("set a timer for ten minutes", "ask.room"), place="hall")
    home.ha.start("hall", 10 * MINUTE, "pasta")
    await home.goes(
        ("how long is left on the timer", "ha.query_answer.timer"),
        ("add five minutes to the pasta timer", "timer_changed"),
        ("pause the ten minute timer", "timer_paused"),
        ("cancel the rice timer", "timer.not_found"),
        ("cancel the timer", "timer_cancelled"),
        ("cancel the timer", "timer.not_found"),
        ("cancel all timers", "timer.not_found"),
        ("how long is left on the timer", "timer.not_found"),
        place="hall",
    )
    home.ha.start("hall", 10 * MINUTE)
    home.ha.start("hall", 10 * MINUTE)
    await home.goes(("cancel all timers", "timer_cancelled"), place="hall")
    assert home.running == []


async def test_an_administrators_own_sentence(home: Home) -> None:
    home.ha.start("study", 5 * MINUTE)
    home.ha.theirs = {
        "cancel the timer": {"source": "trigger"},
        "pause the timer": {"source": "custom", "match": True, "intent": {"name": "Theirs"}},
    }
    for said in ("cancel the timer", "could you pause the timer please"):
        assert (await home.say(said)).outcome_key == "core.ha.done"
    assert home.ha.asked == ["cancel the timer", "could you pause the timer please"]
    assert home.running == ["timer 5:00 at study"]


async def test_when_nobody_can_tell_whether_there_is_such_a_sentence(
    home: Home, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def broken(*_: object) -> bool:
        raise RuntimeError("cannot tell")

    monkeypatch.setattr(HomeAssistantSkill, "written", broken)
    await home.goes(("set a timer for ten minutes", "timer_started"))
    assert "could not tell whether Home Assistant has a sentence" in caplog.text


async def test_only_a_character_there_is_asks_home_assistant(home: Home) -> None:
    context = RequestContext(character_id="nobody", language="en", text="", timezone="UTC")
    outcome = await home.api.core.conversation.delegate("cancel the timer", context)
    assert (outcome.key, home.ha.asked) == ("core.ha.unavailable", [])
    refused = home.api.core.conversation.refusal(context)
    assert refused is not None
    assert refused.key == "core.ha.unavailable"


async def test_a_character_that_may_not_ask_home_assistant(home: Home) -> None:
    home.ha.start("study", 5 * MINUTE)
    denied = Permissions(denied_tools=("core.ha.delegate",))
    known = home.api.core.known
    known["isabeau"] = known["isabeau"].model_copy(update={"permissions": denied})
    for said in (
        "cancel the timer",
        "cancel all timers",
        "pause the timer",
        "add a minute to the timer",
        "set a timer for ten minutes",
    ):
        await home.goes((said, "character.not_permitted"))
    assert (home.running, home.ha.by_id) == (["timer 5:00 at study"], [])


async def test_two_places_do_not_speak_of_the_same(home: Home) -> None:
    await home.goes(("set a timer for ten minutes", "timer_started"))
    await home.goes(("no, fifteen minutes", "ha.no_match"), place="kitchen")
    await home.goes(("cancel that", "ha.no_match"), place="kitchen")
    await home.goes(("set a timer for five minutes", "timer_started"), place="kitchen")
    await home.goes(("cancel that", "timer_cancelled"))
    assert home.running == ["timer 5:00 at kitchen"]


# Whatever runs, and wherever.

#: What is said about a timer that is called so, and what comes of it.
REQUESTS = {
    "cancel the {} timer": "timer_cancelled",
    "pause the {} timer": "timer_paused",
    "resume the {} timer": "timer_resumed",
    "add a minute to the {} timer": "timer_changed",
    "take a minute off the {} timer": "timer_changed",
}


async def test_no_other_timer_is_ever_changed(home: Home) -> None:
    """What is done is done to one that may be meant, or it is asked which."""
    chance = random.Random(0)
    home.ha.fixed |= {"timer_list.desk", "timer_list.bedroom"}
    names = [None, None, None, None, "pasta", "kitchen", "beef lasagne"]
    came: set[str] = set()
    asks = {"timer.which", "timer.which_alike", "timer.cancel_alike", "timer.alike"}
    for _ in home.each(range(300)):
        for _ in range(chance.randint(2, 6)):
            length = chance.choice([5, 5, 90]) * MINUTE
            timer = home.ha.start(chance.choice(list(PLACES)), length, chance.choice(names))
            timer.status = chance.choice(["active", "active", "paused"])
        # Some satellites are in another room here than Home Assistant has them in.
        rooms = {place: room for place, (room, _) in PLACES.items()}
        moved = {p: chance.choice(list(rooms.values())) for p in rooms if chance.random() < 0.4}
        home.api.core.rooms.set_overrides(
            RoomSettings(overrides={f"dev-{place}": room for place, room in moved.items()})
        )
        one = chance.choice(home.ha.timers)
        called = one.name or f"{one.length // MINUTE} minute"
        request, done = chance.choice(list(REQUESTS.items()))
        said, before = request.format(called), {t.timer_id: str(t) for t in home.ha.timers}
        reply = await home.say(said, chance.choice(list(PLACES)))
        came.add(short(reply))
        now = {t.timer_id: str(t) if t.running else "" for t in home.ha.timers}
        changed = [t for t in home.ha.timers if now[t.timer_id] != before[t.timer_id]]
        what = said, before, moved, reply
        assert short(reply) in {done, *asks}, what
        if short(reply) != done:
            assert changed == [], what
        elif not changed:  # it was so already
            assert done in {"timer_paused", "timer_resumed"}, what
        else:
            assert len(changed) == 1, what
            assert means(called, changed[0], {**rooms, **moved}), what
    assert came == {*REQUESTS.values(), *asks}


def means(called: str, timer: HaTimer, rooms: dict[str, str]) -> bool:
    """Whether somebody may mean a timer by its name, its length or its room."""
    return called in {timer.name, f"{timer.length // MINUTE} minute", rooms[timer.place]}
