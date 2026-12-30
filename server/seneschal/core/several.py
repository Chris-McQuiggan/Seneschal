"""Several requests in one sentence: "turn off the lights and play some jazz" (design 6.6).

A sentence is taken apart only when all of it is understood: each part is for a tool here, for Home
Assistant, or small talk. Each is then answered as if it had been said alone. What a part leaves
out is in the one before: "turn off the music and the lights".

"And" is also in names, numbers and messages. As many parts as one request of a tool can be are one,
so "an hour and ten minutes" and "Simon and Garfunkel" stay whole. A name that could be anything
ends where another request begins. A message does not: "tell everyone that dinner is ready and to
wash their hands".
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Awaitable, Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from seneschal.api import Standing, without_politeness
from seneschal.api.politeness import politeness_before
from seneschal.core.ending import is_all, takes_back
from seneschal.core.reasons import explains, is_so, is_unfinished

#: With more parts than this, it is no request.
MOST_PARTS = 6

type Span = tuple[int, int]

# English, like v1.

#: What stands between two requests. "But" and "or" change what is wanted, and "plus" is for sums.
_BETWEEN = re.compile(
    r"[,;.!?]*\s+(?:and|then|also|after that|afterwards)"
    r"(?:,?\s+(?:and|then|also|after that|afterwards))?,?\s+"
    r"|[,;.!?]+\s+",
    re.IGNORECASE,
)
#: Where one sentence ends and the next begins. A short word with a full stop is rather a part of a
#: name, as in "Mr. Blue Sky", and "!" and "?" are in names too: "Help! I need somebody".
_NEW_SENTENCE = re.compile(
    r"\b(?!(?:feat|prof)\b)[^\W\d_]{4,}\.\s+(?:(?:and|then|also),?\s+)*$", re.IGNORECASE
)
_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)*|%")
#: What a part begins with that names a thing, and leaves out what to do with it.
_THING = re.compile(
    r"the|an?|my|our|your|his|her|their|another|some|any|all|both|every|each|this|that|these|those"
)
#: Those that make no difference to a name: "the eggs and the rice".
_SMALL = re.compile(r"the|an?|my|our|some")
_NUMBER = re.compile(
    r"\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen"
    r"|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety"
    r"|hundred"
)
_SCALE = r"(?:hundred|thousand|million|billion)"
#: One number with an "and" in it: "a hundred and five", "two and a half".
_ONE_NUMBER = re.compile(
    rf"\b{_SCALE}\s+and\s+(?!hundred)(?:{_NUMBER.pattern})\b(?!\s+{_SCALE})"
    rf"|\b(?:{_NUMBER.pattern})\s+and\s+(?:an?|one|two|three)\s+(?:half|thirds?|quarters?)\b",
    re.IGNORECASE,
)
#: What goes on with a sum after a number, and is not what there are so many of.
_SUM = re.compile(r"plus|minus|times|x|divided|multiplied|over|of|to|point|squared|cubed")
#: Those that belong to the verb before them: "turn off".
_PARTICLE = re.compile(r"on|off|up|down|out|in|back|over")
#: What says where, or begins with that: "how warm is it *outside* and *in* the kitchen".
_WHERE = re.compile(r"in|at|outside|inside|outdoors|indoors|upstairs|downstairs|here|there")
#: What a question begins with, and leaves out before a word that takes the place of its last one:
#: "when does the sun rise and set", "when is sunrise and sunset".
_ASKS = re.compile(r"what|when|where|who|how|is|are|will|does|do|did|was|were|can|should")
#: What no name ends with.
_GOES_ON = re.compile(rf"and|then|also|{_SMALL.pattern}")
#: How many of something there are, as far as a sentence has parts.
_COUNTS = {
    word: count
    for count, words in enumerate(("two 2", "three 3", "four 4", "five 5", "six 6"), 2)
    for word in words.split()
}
#: "Set two timers", with what each is to be like after it.
_SOME = re.compile(
    rf"(\w+(?:\s+(?:me|us))?)\s+(?:({'|'.join(_COUNTS)})\s+)?([^\W\d_]{{2,}})s"
    r"(?:\s*[,:;.]?\s+one)?(?=\s)",
    re.IGNORECASE,
)
#: One more of what the request before is about: "another for ten".
_ONE_MORE = re.compile(
    r"(?:another|one|a second|a third)(?:\s+(?:one|more)$|(?:\s+(?:one|more))?(?=\s))|another$",
    re.IGNORECASE,
)
_WITH = r"\s+(?:for|of|to|at|in|on|by|with|called|named)\b"
#: What a request is about, without what tells it from others: "timer" of "a five minute timer for".
_ITS_THING = re.compile(
    rf"\b(?:an?|the|my|our|one|another)\s+(?:\S+\s+)*?(\S+)(?={_WITH}|$)", re.IGNORECASE
)
#: The same said as "one" after that: "a ten minute one for the rice".
_ITS_ONE = re.compile(
    rf"((?:an?|the|my|our|another)\s+(?:\S+\s+)*?(\S+)\s+)one(?={_WITH}|\s+and\b|[,;.!?]|$)",
    re.IGNORECASE,
)
#: And after what is to be done: "set one for the rice".
_DO_ONE = re.compile(
    rf"(?!(?:{_THING.pattern})\b)(\w+\s+(?:(?:me|us|up)\s+)?)"
    rf"(?:one\s+more|one|another(?:\s+one)?)(?={_WITH}|\s+and\b|[,;.!?]|$)",
    re.IGNORECASE,
)
#: A part that is about what comes after it, set apart: when to do that, whether to, who says so or
#: is to do it. "In half an hour, turn off the lights", "if it rains, …", "he said, …", "let him, …"
#: and "did you, …".
_FOR_THE_NEXT = re.compile(
    r"(?:in|at|on|by|when|whenever|if|unless|until|till|after|before|once|while|as|during|from|or"
    r"|every|each|next|tomorrow|tonight|today|later|maybe|perhaps|instead"
    r"|this (?:morning|afternoon|evening|week(?:end)?|month|time))\b.*"
    r"|.*\b(?:says?|said|saying|asks?|asked|tells?|told|thinks?|thought|means?|meant|for|dare"
    r"|after me)"
    r"|(?:let|make|have|get|ask|tell|help|show|teach|say|sing|write|spell|repeat) [\w']+"
    r"|(?:do|does|did|has|had|is|are|was|were) [\w']+",
    re.IGNORECASE,
)
#: What a question, a statement or a request begins with, and hardly a name.
_NO_NAME = re.compile(
    r"what|whats|when|where|who|whose|which|why|how|is|are|was|were|do|does|did|can|could|will"
    r"|would|should|shall|may|has|have|had|don't|let|please"
    r"|(?:what|when|where|who|how|it|he|she|there|that|let)'s"
    r"|i|it|you|we|he|she|they|there|(?:i|you|we|they)'(?:m|re|ve|d|ll)"
)
#: What asks leave for all that comes after it: "can I play some jazz and open the garage door".
_LEAVE = re.compile(r"\b(?:can|could|may) (?:i|we)\b", re.IGNORECASE)
#: What makes a request again of what comes after that: "and could you turn off the lights".
_ORDERS = re.compile(r"\byou\b", re.IGNORECASE)


@dataclass(frozen=True)
class Call:
    """What a tool here makes of a text."""

    tool: str
    arguments: Mapping[str, object]
    #: The arguments that are somebody's own words (`ToolSpec.verbatim`).
    verbatim: Collection[str] = ()


class Reading:
    """What the core and its modules make of a text. None of it runs anything, and each is asked
    once."""

    def __init__(
        self,
        *,
        calls: Callable[[str, bool], Sequence[Call]],
        meaning: Callable[[str], str | None],
        plain: Callable[[str], str],
        called: Callable[[str], bool],
        standing: Callable[[str], Awaitable[Standing]],
        followed: Callable[[str], Awaitable[bool]],
    ) -> None:
        self._find = calls
        self._ask = standing
        self._calls: dict[tuple[str, bool], Sequence[Call]] = {}
        self._standing: dict[str, Standing] = {}
        #: What one of the administrator's phrases is treated as; None for anything else.
        self.meaning = meaning
        #: A text without the reason that comes with it, but with what that says of the request.
        self.plain = plain
        #: Whether a text is only a name of whoever it is said to.
        self.called = called
        #: Whether Home Assistant follows all that a text wants of it.
        self.followed = followed

    def calls(self, text: str, *, last: bool = False) -> Sequence[Call]:
        """The tool calls that a text matches, best first; with `last`, those of the sentences that
        are tried last, such as small talk."""
        if (text, last) not in self._calls:
            self._calls[text, last] = self._find(text, last)
        return self._calls[text, last]

    async def standing(self, text: str) -> Standing:
        """Whether a text is a request to Home Assistant as it stands."""
        if text not in self._standing:
            self._standing[text] = await self._ask(text)
        return self._standing[text]


@dataclass(frozen=True)
class _Step:
    """One of the requests in a sentence."""

    #: The parts of the sentence that it is.
    first: int
    end: int
    #: All of it, with what these parts left out: what stands before them.
    text: str
    lead: str
    #: The last of these parts in full, for what the next one leaves out.
    full: str
    #: What the one before is about, where this says "one" or "another": "timer".
    thing: str = ""
    #: The tool here that takes it, if one does.
    tool: str | None = None
    home: bool = False


def without_end(text: str) -> str | None:
    """A text without the "and that's all" that it ends with; None when it does not."""
    plain = without_politeness(text, "en")
    *before, last = _spans(plain)
    return plain[: before[-1][1]] if before and is_all(plain[slice(*last)]) else None


def taken_back(text: str, by: Reading) -> bool:
    """Whether a request ends with words that take it back: "turn off the lights, never mind". Not
    a message, whose own words they are."""
    *before, last = _spans(text)
    if not before or not takes_back(text[slice(*last)]):
        return False
    calls = by.calls(text)
    return not (calls and _running_on(text, [*before, last], len(before), calls[0], own=True))


async def requests(text: str, by: Reading, *, polite: str = "") -> tuple[str, ...]:
    """The requests in a text, in turn, each in full; `polite` are the words of politeness that it
    was said with. Empty when it is only one, when part of it is not understood, and when all of
    it is for Home Assistant, which takes several itself."""
    spans, said = _spans(text), text
    if len(spans) > 1:
        for start, end in reversed(spans):
            if (meant := by.meaning(text[start:end])) is not None:
                said = said[:start] + meant + said[end:]
        spans = _spans(said)
    if not 1 < len(spans) <= MOST_PARTS:
        return ()
    steps = await _Sentence(said, spans, by, polite=polite, changed=said != text).steps()
    return tuple(step.text for step in steps or await _one_each(said, by))


async def after_answer(text: str, by: Reading) -> tuple[str, tuple[str, ...]] | None:
    """What a text begins with that may be an answer, and the requests that come after it: "ten
    minutes, and turn off the lights". None when nothing that is understood does, and when it
    begins with a request of its own."""
    spans = _spans(text)
    if not 1 < len(spans) <= MOST_PARTS:
        return None

    async def asked(said: str) -> tuple[str, ...]:
        steps = await _Sentence(said, _spans(said), by, changed=True).steps()
        return tuple(step.text for step in steps)

    if not _NUMBER.fullmatch(_first(text)) and await asked(text[: spans[0][1]]):
        return None
    for (_, end), (start, _) in itertools.pairwise(spans):
        rest = text[start:]  # "thirty seconds" is more of the answer
        if not _NUMBER.fullmatch(_first(rest)) and (more := await asked(rest)):
            return text[:end], more
    return None


async def understood(text: str, by: Reading) -> tuple[str, ...]:
    """The same, passing over what is not understood: what an emergency leaves no time to ask
    about. Empty when that is all of it."""
    steps = await _Sentence(
        text, _spans(text)[:MOST_PARTS], by, changed=True, all_of_it=False
    ).steps()
    return tuple(step.text for step in steps)


async def _one_each(text: str, by: Reading) -> Sequence[_Step]:
    """The requests in a text that is for several of the same thing at once: "set two timers for
    five and ten minutes", "set two timers, one for five minutes and one for ten"."""
    if (some := _SOME.match(text)) is None:
        return ()
    verb, count, thing = some.groups()
    said = f"{verb} a {thing}{text[some.end() :]}"
    steps = await _Sentence(said, _spans(said), by, changed=True).steps()
    wanted = len(steps) if count is None else _COUNTS[count.casefold()]
    same = len(steps) > 1 and len({step.tool for step in steps}) == 1 and not steps[0].home
    return steps if same and len(steps) == wanted else ()


def urgent(text: str, by: Reading, tools: Collection[str]) -> tuple[Span, ...]:
    """Where the parts of a text are that one of these `tools` takes, each as much as it takes. A
    message that mentions an emergency has none."""
    spans = _spans(text)[: 2 * MOST_PARTS]
    if len(spans) < 2:
        return ()
    whole = by.calls(text)
    if whole and any(_running_on(text, spans, n, whole[0], own=True) for n in range(1, len(spans))):
        return ()
    found: list[Span] = []
    at = 0
    while at < len(spans):
        ends = range(min(len(spans), at + MOST_PARTS), at, -1)
        taken = (n for n in ends if _takes(by.calls(text[spans[at][0] : spans[n - 1][1]]), tools))
        if end := next(taken, 0):
            found.append((spans[at][0], spans[end - 1][1]))
        at = end or at + 1
    return tuple(found)


def without(text: str, taken: Iterable[Span]) -> str:
    """What is left of a text once these parts of it are done."""
    left: list[str] = []
    at = 0
    for start, end in (*taken, (len(text), len(text))):
        between = _spans(text[at:start])
        if between:
            left.append(text[at + between[0][0] : at + between[-1][1]])
        at = end
    return ", ".join(left)


class _Sentence:
    """A text, and what its parts mean."""

    def __init__(
        self,
        text: str,
        spans: Sequence[Span],
        by: Reading,
        *,
        changed: bool,
        polite: str = "",
        all_of_it: bool = True,
    ) -> None:
        self._whole = self._text = text
        self._spans = [*spans]
        self._by = by
        self._polite = polite
        #: Whether it is not as it was said any more, and so cannot be left to anyone else.
        self._changed = changed
        #: Whether a reason was left out of it.
        self._explained = False
        #: Whether it is nothing unless all of its parts are understood.
        self._all_of_it = all_of_it

    async def steps(self) -> Sequence[_Step]:
        steps: list[_Step] = []
        at, why = 0, ""
        while at < len(self._spans):
            before = steps[-1] if steps else None
            joins = before is not None and before.home and before.end == at
            if self._is_polite(at) or self._by.called(self._said(at)):
                at += 1
                if self._all_of_it and at == len(self._spans) and _LEAVE.search(self._said(at - 1)):
                    return ()  # it asks leave for what was said before it
                continue
            step = await self._understood(at, before, why)
            if step is None and (end := await self._reason(at)) > at:
                why, self._explained = self._said(at, end), True
                if end == len(self._spans) or _words(self._gap(end)):
                    # It is about what was said before it.
                    if self._all_of_it and before is not None and self._adds(why, before):
                        return ()
                    why = ""
                at = end
                continue
            if step is not None and (about := self._is_said_twice(step, before)):
                why, self._explained = self._said(at, step.end) if about == "next" else "", True
                at = step.end
                continue
            why = ""
            if step is None and joins and not await self._is_for_the_next(at):
                # Home Assistant's skill knows what such a part leaves out.
                step = self._for_home(next(self._ways(at, at + 1, before)))
            if step is not None and step.home and joins and before is not None:
                both = self._for_home(self._step(before.first, step.end, before.lead))
                if self._all_of_it or await self._by.followed(both.text):
                    step = replace(both, full=step.full)
                    steps.pop()
                elif await self._by.standing(step.text) == "no":
                    step = None
            if step is None and self._all_of_it:
                return ()
            if step is None:
                at += 2 if await self._is_for_the_next(at) else 1
                continue
            steps.append(step)
            at = step.end
        if not self._changed and self._is_as_said(steps):
            return ()
        for step in steps:
            several = step.home and step.end - step.first > 1
            if several and not await self._by.followed(step.text):
                return ()
        return steps

    def _is_as_said(self, steps: Sequence[_Step]) -> bool:
        """Whether there is nothing to take apart: it is one request, or all of it is for Home
        Assistant, and what was said comes to the same."""
        if self._explained and steps:
            return len(steps) == 1 and _words(steps[0].text) == _words(self._by.plain(self._whole))
        return len(steps) < 2 or all(step.home for step in steps)

    async def _understood(self, at: int, before: _Step | None, why: str) -> _Step | None:
        """The request that begins with a part, as it was said or without the reason that it came
        with. The reason `why` just before it may say where, and what "it" is: "it's dark in the
        kitchen, turn on the lights"."""
        step = await self._request(at, before)
        if step is not None and (not why or any(c.verbatim for c in self._by.calls(step.text))):
            return step
        end = at + 1 if step is None else step.end
        said = self._said(at, end)
        told = f"{why}, {said}" if why else said
        plain = self._by.plain(told)
        if why and plain == told:
            return None  # it is no mere reason for this
        if _words(plain) == _words(said):
            return step
        self._put(at, end, plain)
        self._explained = True
        return await self._request(at, before)

    async def _reason(self, at: int) -> int:
        """Where the parts end that only explain the rest, beginning with this one: "it's late and
        I'm tired, …". With an "and" after it one may go on: "he wants to play some jazz and open
        the garage door"."""
        for end in range(at + 1, len(self._spans) + 1):
            if not await self._explains(end - 1):
                break
            gap = self._gap(end)
            apart = 0 < at == end - 1 and not (_words(self._gap(at)) or gap[:1].isspace())
            if not _words(gap) or (apart and is_so(self._said(at))):
                return end
        return at

    async def _explains(self, part: int) -> bool:
        """Whether a part is a mere reason. Not when a request seems to stand in it: "this is Robin
        turn on the lights"."""
        if not explains(self._said(part)) or await self._is_for_the_next(part):
            return False
        said = self._said(part).split()
        for n in range(2, len(said) - 1):
            if explains(" ".join(said[:n])) and await self._is_one_alone(" ".join(said[n:])):
                return False
        return True

    async def _is_one_alone(self, text: str) -> bool:
        """Whether a text is a request that a tool here or Home Assistant takes."""
        stands = {"yes", "likely", "open"}
        return bool(self._by.calls(text)) or await self._by.standing(text) in stands

    def _is_said_twice(self, step: _Step, before: _Step | None) -> Literal["next", "last"] | None:
        """Beside which request a statement says nothing new, though a tool takes it for one when
        nobody else does: that after it in "we're out of milk, add it to the shopping list", or that
        `before` it."""
        if step.tool is None or self._by.calls(step.text):
            return None
        had = None if before is None else self._same(before.full, step.tool)
        if self._names_as_much(step, had):
            return "last"
        said = self._said(step.first, step.end)
        for end in range(step.end + 1, len(self._spans) + 1):
            request = self._said(step.end, end)
            plain = self._by.plain(f"{said}, {request}")
            if self._names_as_much(step, self._same(plain, step.tool)):
                return "next"
            if end > step.end + 1 or _words(self._gap(step.end)) or plain.endswith(request):
                continue
            if _words(plain) != _words(f"{said}, {request}"):  # it says what "it" is
                return "next"
        return None

    def _names_as_much(self, step: _Step, other: Mapping[str, object] | None) -> bool:
        """Whether another request of its tool names all that a step does."""
        some = (c for c in self._by.calls(step.text, last=True) if c.tool == step.tool)
        call, said = next(some, None), _words(step.text)
        if call is None or other is None:
            return False
        texts = {n: v for n, v in call.arguments.items() if isinstance(v, str)}
        named = {n: v for n, v in texts.items() if _where(_words(v), said) is not None}
        return bool(named) and all(
            one in _each(other.get(name)) for name, value in named.items() for one in _each(value)
        )

    def _adds(self, why: str, before: _Step) -> bool:
        """Whether a reason says more of the request before it, such as where."""
        return _words(self._by.plain(f"{before.full}, {why}")) != _words(before.full)

    async def _request(self, at: int, before: _Step | None) -> _Step | None:
        """The request that begins with a part: by itself, or with what it leaves to the one
        `before` it to say. None when it is neither."""
        said = self._said(at)
        thing, number = (some.fullmatch(_first(said)) for some in (_THING, _NUMBER))
        orders: tuple[_Step | None, ...] = (None,)
        if before is not None:
            if (step := await self._by_tool(at, before, same=True)) is not None:
                return step
            if number:  # "ten minutes" alone is an answer
                orders = (before, None) if len(_words(said)) > 2 else (before,)
            elif await self._may_lack(at, before):
                orders = (before, None) if thing else (None, before)
        for after in orders:
            step = await self._by_tool(at, after) or await self._by_home(at, after, "yes")
            if step is not None:
                return step
        if (step := await self._by_tool(at, None, last=True)) is not None:
            return step
        for after in orders if thing or number else (None,):
            if (step := await self._by_home(at, after, "perhaps")) is not None:
                return step
        return None

    async def _by_tool(
        self,
        at: int,
        after: _Step | None,
        *,
        last: bool = False,
        same: bool = False,
        beyond: int = 0,
    ) -> _Step | None:
        """The request of a tool here that begins with a part, and is as many parts as it can
        be, `beyond` some; with `same`, for one more of what the request before is about."""
        put = self._one_more if same else self._ways
        for end in range(len(self._spans), max(at, beyond), -1):
            for step in put(at, end, after):
                calls = self._by.calls(step.text, last=last)
                if not calls or _in_a_name(step.thing, _names(calls[0].arguments)):
                    continue
                if self._is_like(step, calls[0], after) and (
                    await self._is_one(step, calls[0], after)
                ):
                    return await self._but_the_next(replace(step, tool=calls[0].tool), after)
        return None

    async def _but_the_next(self, step: _Step, after: _Step | None) -> _Step:
        """A tool's request without the last of its parts when they rather begin the next: "bread"
        in "add milk to the shopping list and bread and jam to the packing list". That names one
        thing or several on both sides of where the request would end."""
        for end in range(step.first + 1, step.end if step.end < len(self._spans) else 0):
            for way in self._ways(step.first, end, after):
                if step.tool is None or self._same(way.text, step.tool) is None:
                    continue
                less = replace(way, tool=step.tool)
                then = await self._by_tool(end, less, beyond=step.end)
                calls = () if then is None else self._by.calls(then.text)
                if calls and _running_on(self._text, self._spans, step.end, calls[0]):
                    return less
        return step

    async def _by_home(self, at: int, after: _Step | None, stands: Standing) -> _Step | None:
        """The request to Home Assistant that begins with a part, and is as few parts as it can
        be. What one leaves out after another to it is for its skill to say."""
        if after is not None and after.home:
            return None
        ends = range(at + 1, (len(self._spans) if after is None else at + 1) + 1)
        # Any words after "turn off" look like a request.
        plainly = after is not None and _THING.fullmatch(_first(self._said(at))) is None
        for way in (way for end in ends for way in self._ways(at, end, after)):
            if self._by.calls(way.text):
                continue
            step = self._for_home(way)
            stood = await self._by.standing(step.text)
            if (stood == "likely" and not plainly) or (
                stood == "open" and step.end == len(self._spans)
            ):
                stood = "yes"
            if stood == stands:
                return step
        return None

    def _for_home(self, step: _Step) -> _Step:
        """A request as Home Assistant's skill is to have it: with the "can I" that is meant for
        it too, since it opens no door for that."""
        text = " ".join(some for some in (self._leave(step.first), step.text) if some)
        return replace(step, text=text, home=True)

    def _leave(self, at: int) -> str:
        """The "can I" from before a part that holds for it: not one of its own, which is in its
        text, nor from another sentence."""
        for part in range(at, -1, -1):
            said = self._said(part)
            polite = said if self._is_polite(part) else politeness_before(said, "en")
            if asks := _LEAVE.search(polite):
                return "" if part == at else asks[0]
            if _ORDERS.search(polite) or self._gap(part).strip() in {".", "!", "?"}:
                return ""
        asks = _LEAVE.search(self._polite)
        return asks[0] if asks else ""

    # How a request may be put.

    def _said(self, first: int, end: int | None = None) -> str:
        """These parts as they were said, with what stands between them; or one of them."""
        return self._text[self._spans[first][0] : self._spans[(end or first + 1) - 1][1]]

    def _gap(self, part: int) -> str:
        """What stands before a part, after the one before it; empty after the last."""
        if not 0 < part < len(self._spans):
            return ""
        return self._text[self._spans[part - 1][1] : self._spans[part][0]]

    def _put(self, first: int, end: int, words: str) -> None:
        """Put these parts in other words, which are one part."""
        start, stop = self._spans[first][0], self._spans[end - 1][1]
        longer = len(words) - (stop - start)
        self._text = f"{self._text[:start]}{words}{self._text[stop:]}"
        later = [(s + longer, e + longer) for s, e in self._spans[end:]]
        self._spans[first:] = [(start, start + len(words)), *later]

    def _step(self, first: int, end: int, lead: str = "") -> _Step:
        text = " ".join(some for some in (lead, self._said(first, end)) if some)
        return _Step(first, end, text, lead, text)

    def _ways(
        self, first: int, end: int, after: _Step | None, *, units: bool = True
    ) -> Iterator[_Step]:
        """How to put these parts in full, the likeliest first: as they are, or `after` another
        request, with what they leave out; that may be the `units` of a number."""
        yield from self._one_more(first, end, after)
        said = self._said(first, end)
        ways, frames = {said: ""}, [("", "")]
        if after is not None:
            frames, thing = _frames(after.full, said, self._names(after)), self._thing(after)
            if thing is not None and (one := _its_one(thing[1], said)):
                ways = {one: _first(thing[1]), said: ""}
        for way, word in ways.items():
            for lead, tail in frames:
                for unit in dict.fromkeys((self._unit(end) if units else "", "")):
                    text = " ".join(some for some in (lead, way, unit, tail) if some)
                    yield _Step(first, end, text, lead, text, word)

    def _one_more(self, first: int, end: int, after: _Step | None) -> Iterator[_Step]:
        """How to put these parts in full when they are for one more of what the request before is
        about: "another for ten", "set one for ten"."""
        if after is None or (thing := self._thing(after)) is None:
            return
        said = self._said(first, end)
        if (one := _ONE_MORE.match(said)) is not None:
            verb = after.full[: thing.start()]
        elif (one := _DO_ONE.match(said)) is not None:
            verb = one[1]
        else:
            return
        for which in ("another", "an" if thing[1][0].casefold() in "aeiou" else "a"):
            text = f"{verb}{which} {thing[1]}{said[one.end() :]}"
            yield _Step(first, end, text, "", text, _first(thing[1]))

    def _thing(self, step: _Step) -> re.Match[str] | None:
        """What a request is about, such as the timer of "set a timer for the eggs"; None when that
        is only in a name."""
        found = _ITS_THING.search(step.full)
        return None if found is None or _in_a_name(_first(found[1]), self._names(step)) else found

    def _names(self, step: _Step) -> list[list[str]]:
        """The words of the names in a request, as far as a tool here takes it."""
        said = self._same(step.full, step.tool) if step.tool is not None else None
        return _names(said or {})

    def _unit(self, end: int) -> str:
        """What a part that ends with a number leaves for one after it to say: "minute timer" of
        "set a five and a ten minute timer"."""
        if not _NUMBER.fullmatch(_words(self._said(end - 1))[-1]):
            return ""
        for later in range(end, len(self._spans)):
            said = _words(self._said(later))
            if _THING.fullmatch(said[0]):
                said = said[1:]
            if not said or not _NUMBER.fullmatch(said[0]):
                break
            if rest := [*itertools.dropwhile(_NUMBER.fullmatch, said)]:
                return "" if _SUM.fullmatch(rest[0]) else " ".join(rest)
        return ""

    # What is one request.

    async def _is_one(self, step: _Step, call: Call, after: _Step | None) -> bool:
        """Whether what a tool takes for one request, `after` another, is one. Not when a name in
        it runs on into another request: "jazz and turn off the lights"."""
        for part in range(step.first + 1, step.end):
            if not (names := _running_on(self._text, self._spans, part, call)):
                continue
            if names & {*call.verbatim}:
                return True
            if _NEW_SENTENCE.search(self._text[: self._spans[part][0]]):
                return False
            if any(self._stops_short(step, call, name) for name in names):
                return False
            if await self._begins(part) or self._repeats(part, step, call, names, after):
                return False
        return step.end - step.first == 1 or not await self._is_for_the_next(step.end - 1)

    def _stops_short(self, step: _Step, call: Call, name: str) -> bool:
        """Whether a name in a request lacks its end, as "music and the" of "pause the music and
        the timer" does. In "here, there and everywhere" that is only taken for the place."""
        words, said = _words(str(call.arguments[name])), _words(step.text)
        at = _where(words, said)
        rest = [] if at is None else said[at + len(words) :]
        return _is_open(words) and rest not in _names(call.arguments)

    async def _is_for_the_next(self, part: int) -> bool:
        """Whether a part says when to do what comes after it, or whether to, and so must not be
        done or left out without that: "if it rains, close the windows". So may "in ten minutes
        turn off the lights"."""
        if part + 1 >= len(self._spans):
            return False
        said = self._said(part)
        if await self._by.standing(said) == "open":
            return True
        about = is_unfinished(said) or _FOR_THE_NEXT.fullmatch(said) is not None
        return about and not _words(self._gap(part + 1)) and await self._begins(part + 1)

    async def _may_lack(self, part: int, before: _Step) -> bool:
        """Whether a part may leave out what is in the request before it: not when it is a
        statement, or a request of its own, though nobody may follow it. A sentence of its own is
        one, but for "the lights"."""
        said = self._said(part)
        first, *others = _words(said)
        if explains(said) or await self._is_for_the_next(part):
            return False
        if _THING.fullmatch(first):
            return True
        if _NO_NAME.fullmatch(first) or (first == "no" and others[:1] == ["don't"]):
            return False
        if first == _first(before.full) or {*self._gap(part)} & {*".!?"}:
            return False
        return await self._by.standing(said) == "no" and not await self._begins(part)

    def _is_like(self, step: _Step, call: Call, after: _Step | None) -> bool:
        """Whether a request with what the one before it says is one like that. A part that begins
        with neither "the", a number nor where it is to be is only one more name, for what was named
        there too: "play Thriller and Beat It", but not "set a timer for ten and tomato soup"."""
        said = _words(self._said(step.first))
        plain = any(some.fullmatch(said[0]) for some in (_THING, _NUMBER, _WHERE))
        if after is None or step.thing or plain:
            return True
        texts = ((name, value) for name, value in call.arguments.items() if isinstance(value, str))
        starts = {name: _where(said[:2], _words(value)) for name, value in texts}
        named = {name for name, start in starts.items() if start is not None}
        had = None if after.tool is None else self._same(after.full, after.tool)
        return not named or (
            had is not None
            and not any(starts[name] for name in named)  # nor the end of a longer one
            and named <= had.keys()
            and len(had) <= len(call.arguments)  # it may say in another way to which list
        )

    async def _begins(self, part: int) -> bool:
        """Whether a request of its own begins with a part. A single word is rather the rest of a
        name: "rock and roll"."""
        first = _first(self._said(part))
        if _NUMBER.fullmatch(first):
            return False
        ways = [self._said(part, end) for end in range(part + 1, len(self._spans) + 1)]
        ways = [way for way in (*ways, self._by.plain(ways[0])) if len(_words(way)) > 1]
        if any(self._by.calls(way) for way in ways):
            return True
        if _THING.fullmatch(first):
            return False
        for way in ways:
            if await self._is_one_alone(way):
                return True
        return False

    def _repeats(
        self, part: int, step: _Step, call: Call, names: Collection[str], after: _Step | None
    ) -> bool:
        """Whether a tool's request is two of the same with what they share said once: "cancel the
        eggs timer and the rice timer". Not when the two together say no more than the one does:
        "Simon and Garfunkel"."""
        ways = self._ways(step.first, part, after, units=False)
        firsts = ((way, self._same(way.text, call.tool)) for way in ways)
        first, one = next(((way, one) for way, one in firsts if one is not None), (None, None))
        if first is None or one is None:
            return False
        # Whether it is a name only with what follows, as when "the hall" is a room that there is.
        known = one.keys().isdisjoint(names)
        gap = _words(self._text[self._spans[part - 1][1] : self._spans[part][0]])
        repeats = False
        for second in self._ways(part, step.end, replace(first, tool=call.tool), units=False):
            two = self._same(second.text, call.tool)
            if two is not None and second.thing and not _in_a_name(second.thing, _names(two)):
                return True
            if two is None or (two.keys() != one.keys() and not known):
                continue
            both = {n: [*_name(one.get(n)), *gap] for n in names}
            whole = {n: _name(call.arguments[n]) for n in names}
            if all(whole[n] in (both[n], [*both[n], *_name(two.get(n))]) for n in names):
                return False
            repeats = True
        return repeats

    def _same(self, text: str, tool: str) -> Mapping[str, object] | None:
        """What a tool would do about a text, if it takes it."""
        return next((c.arguments for c in self._by.calls(text) if c.tool == tool), None)

    def _is_polite(self, at: int) -> bool:
        """Whether a part is nothing but politeness, and none that has an answer: "please", but not
        "thank you"."""
        said = self._said(at)
        alone = any(without_politeness(way, "en") == "go" for way in (f"{said} go", f"go {said}"))
        return alone and not (self._by.calls(said) or self._by.calls(said, last=True))


def _spans(text: str) -> list[Span]:
    """Where the parts of a text are."""
    spans: list[Span] = []
    at = 0
    numbers = [number.span() for number in _ONE_NUMBER.finditer(text)]
    for gap in _BETWEEN.finditer(text):
        if any(start < gap.start() < end for start, end in numbers):
            continue
        spans.append((at, gap.start()))
        at = gap.end()
    spans.append((at, len(text)))
    return [span for span in spans if _words(text[slice(*span)])]


def _words(text: str) -> list[str]:
    return [w.casefold() for w in _WORD.findall(text.replace("\u2019", "'"))]


def _first(text: str) -> str:
    return next(iter(_words(text)), "")


def _names(arguments: Mapping[str, object]) -> list[list[str]]:
    """The words of each of a call's arguments that is a text."""
    return [_words(value) for value in arguments.values() if isinstance(value, str)]


def _where(some: Sequence[str], words: Sequence[str]) -> int | None:
    """Where some words stand in others, if they do."""
    ends = range(len(words) - len(some) + 1)
    return next((n for n in ends if [*words[n : n + len(some)]] == [*some]), None)


def _in_a_name(word: str, names: Iterable[Sequence[str]]) -> bool:
    """Whether a word is in one of these: the lamp of "play a lamp for my baby". One that is all of
    it is a kind of thing, such as "album"."""
    return any(len(name) > 1 and word in name for name in names)


def _is_open(name: Sequence[str]) -> bool:
    """Whether a name lacks its end, as "music and the" of "pause the music and the timer" does."""
    return _GOES_ON.fullmatch(name[-1]) is not None and [*name[-3:]] != ["now", "and", "then"]


def _name(value: object) -> list[str]:
    """A name without the words that make no difference to it."""
    return [w for w in _words("" if value is None else str(value)) if not _SMALL.fullmatch(w)]


def _each(value: object) -> list[list[str]]:
    """The names in one that may be several: "milk and eggs"."""
    text = "" if value is None else str(value)
    return [_name(text[start:end]) for start, end in _spans(text)]


def _frames(before: str, said: str, names: Collection[Sequence[str]] = ()) -> list[tuple[str, str]]:
    """What a part may leave out before and after it, of the request before it, which has these
    `names`. That is all before the word that the part begins with too ("turn off the music *in the
    kitchen* and in the study"), what is to be done ("turn off"), or all before a thing or a number
    ("how long is left on") or a name ("find a recipe for"); of a question, all but its last word;
    and the end of "turn the music off", but not of "play shut up". For another place it is all
    before the first: "how warm is it *outside* and in the kitchen"."""
    spoken = before.split()
    low = [_first(word) for word in spoken]
    verb = 1
    while verb < len(low) and _PARTICLE.fullmatch(low[verb]):
        verb += 1
    first = _first(said)
    same = (n for n, word in enumerate(low) if word == first)
    named = [n for name in names for n in range(len(low)) if name == low[n : n + len(name)]]
    named = [n - 1 if _SMALL.fullmatch(low[n - 1]) else n for n in named if n > 0]
    things = (n for n, word in enumerate(low) if _THING.fullmatch(word) or _NUMBER.fullmatch(word))
    places = [n for n, word in enumerate(low) if _WHERE.fullmatch(first) and _WHERE.fullmatch(word)]
    last = len(low) - 1 if _ASKS.fullmatch(low[0]) and len(said.split()) == 1 else 0
    likely = [n for n in reversed(places) if n >= verb]
    cuts = likely or [next(same, 0), verb, *things, *named, last]
    cuts = dict.fromkeys(n for n in cuts if 0 < n < len(spoken))
    separate = _PARTICLE.fullmatch(low[-1]) and not any(low[-1] in name for name in names)
    ends = [spoken[-1], ""] if verb == 1 and separate else [""]
    return [(" ".join(spoken[:n]), end) for end in ends for n in cuts] or [("", "")]


def _its_one(thing: str, said: str) -> str | None:
    """A part with what the request before it is about for its "one": "a ten minute one"."""
    one = _ITS_ONE.match(said)
    if one is None or _NUMBER.fullmatch(one[2].casefold()):
        return None
    return f"{one[1]}{thing}{said[one.end() :]}"


def _running_on(
    text: str, spans: Sequence[Span], part: int, call: Call, *, own: bool = False
) -> set[str]:
    """The names of a call's arguments that run on from one part into the next, `part`, or into
    what stands between the two; with `own`, only of those that are somebody's own words."""
    (start, end), (after, stop) = spans[part - 1], spans[part]
    last, first = _words(text[start:end])[-1:], _words(text[after:stop])[:1]
    gap = _words(text[end:after])
    joint = [*last, *gap, *first]

    def runs_on(said: list[str]) -> bool:
        within = any(joint == said[n : n + len(joint)] for n in range(len(said)))
        ends = said[-len(gap) - 1 :] == [*last, *gap] or said[: len(gap) + 1] == [*gap, *first]
        return within or (bool(gap) and ends)

    return {
        name
        for name, value in call.arguments.items()
        if isinstance(value, str) and (not own or name in call.verbatim) and runs_on(_words(value))
    }


def _takes(calls: Iterable[Call], tools: Collection[str]) -> bool:
    return any(call.tool in tools for call in calls)


__all__ = [
    "MOST_PARTS",
    "Call",
    "Reading",
    "after_answer",
    "requests",
    "taken_back",
    "understood",
    "urgent",
    "without",
    "without_end",
]
