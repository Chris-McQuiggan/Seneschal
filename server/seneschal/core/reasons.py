"""What people say beside a request to explain it: "it's dark in here, turn on the lights", "close
the blinds, the sun's in my eyes", or who they are, when nobody by that name is known here.

No tool's sentence allows for that, so a request that nothing took is tried once more without it.
What would change the request is no explanation: a condition, a correction after it ("I mean the
lamp"), or the name of a room. Where it is dark is where the light is wanted, though: "it's dark in
the kitchen, turn on the lights". And "it" is what the reason is about: "the garage door is open,
close it", "we're out of milk, add it to the shopping list".
"""

from __future__ import annotations

import re
from collections.abc import Iterable

# English, like v1.

#: More words than this explain nothing: it is a story.
_MOST_WORDS = 12
#: How many explanations a request may have: "it's late. I'm tired. Turn off the lights."
_MOST = 3

#: How a statement begins.
_WHO = (
    r"(?:i|it|we|you|he|she|they|this|that|there|nobody|no one|somebody|someone|everybody"
    r"|everyone|everything|something)(?:'\w+)? \w"
)
_THING = r"(?:the|my|our|your|his|her|their) (?:[\w']+ ){0,2}?[\w]+"
_IS = (
    r"(?:'s| (?:is|are|was|were|has|have|had|can|will|\w+n't|cannot|keeps?|needs?|wants?|looks?"
    r"|feels?|sounds?|seems?|smells?|went|goes|got|gets))\b"
)
_STATEMENT = re.compile(
    rf"(?:(?:because|since|seeing (?:as|that)) )?(?:{_WHO}|(?P<thing>{_THING}){_IS})",
    re.IGNORECASE,
)
#: What there is none of.
_LACKING = re.compile(
    r"(?:we|i)(?:'\w+| are| am| have)? (?:(?:all|nearly|almost|just|completely|running|run) )*"
    r"(?:out of|low on|need) (?:some |any |more |another |an? )*(?P<thing>.+)",
    re.IGNORECASE,
)
#: Who is no "it": "the baby is asleep, turn it down".
_SOMEBODY = re.compile(
    r"\b(?:bab(?:y|ies)|kids?|child|children|boys?|girls?|dogs?|cats?|neighbou?rs?|guests?|family"
    r"|wife|husband|partner|mum|mom|mother|dad|father|parents?|sons?|daughters?|brothers?|sisters?"
    r"|friends?|grand\w+|hands?|head|eyes|ears|phone|film|movie|sun|rain|wind)$",
    re.IGNORECASE,
)
#: "Some" stands for it in "add some to the list", not in "add some milk to the list".
_IT = (
    r"(?:it|them|(?:that|those|these|this|some|one)(?= (?:on|off|up|down|to|onto|in|into|for|from"
    r"|at|back|again|now|too|as|open|closed|shut)\b|$))\b"
)
_DO_IT = re.compile(
    r"^((?:turn|switch|open|close|shut|lock|unlock|dim|raise|lower|set|put|make|start|stop|pause"
    rf"|resume|mute|skip|add|order|buy|get)(?: (?:on|off|up|down))?) {_IT}",
    re.IGNORECASE,
)
#: Nothing called "it" goes on a list.
_ADD_IT = re.compile(rf"^(?:add|order|buy|get) {_IT}", re.IGNORECASE)
#: What sets a condition, names what is meant ("it's the one in the hall") or only a time ("this
#: evening"), or is somebody else's.
_NO_REASON = re.compile(
    r"\b(?:if|when|whenever|unless|until|till|except)\b"
    r"|^(?:this|that) (?:morning|afternoon|evening|night|week(?:end)?|month|year|time|one)$"
    r"|^(?:it|this|that)(?:'s| is| was) (?:not )?(?:the|that|this|those|these|one)\b"
    r"|^(?!i\b).*\b(?:said|says|told|asked)\b",
    re.IGNORECASE,
)
#: What takes back what was just said, or puts it another way.
_TAKES_BACK = re.compile(
    r"\b(?:mean|meant|said|told|asked|joking|kidding|serious|wrong|mistake|sorry|instead|but)\b",
    re.IGNORECASE,
)
#: What somebody wants, or lets one do, may be a request: "I want some music".
_WANTED = re.compile(
    r"^(?:(?:i|we) (?:(?:really|just|also|do) )*(?:want|need)\b(?! to\b)"
    r"|(?:i|we)(?:'d| would) (?:(?:really|also) )*(?:like|love|prefer)\b(?! to\b)"
    r"|you(?:'d| can| could| may| might| must| should| would| will| have| need)\b)",
    re.IGNORECASE,
)
#: Who does or wants something: more may come after it that is about them too.
_DOES = re.compile(
    r"\b(?:to|can|could|will|would|shall|should|may|might|must|wants?|needs?|lets?|\w+'(?:ll|d))\b",
    re.IGNORECASE,
)
#: What a statement does not end with, so that more of it follows: "I can't, open the door".
_UNFINISHED = re.compile(
    r"(?:\b(?:to|i|we|he|she|they|not|never|always|can|could|will|would|shall|should|may|might"
    r"|must)|n't|'(?:ll|d|ve|re|m))$",
    re.IGNORECASE,
)
#: What "on" and "in" are complete after: "the light is still on", but not "the cat sleeps on".
_THERE = "".join(
    rf"(?<!\b{word} )"
    for word in (
        "is",
        "are",
        "was",
        "were",
        "been",
        "still",
        "already",
        "all",
        "both",
        "left",
        "not",
    )
)
#: Nor, where nothing sets it apart from the rest, with these.
_GOES_ON = re.compile(
    r"(?:\b(?:is|are|was|were|be|been|am|do|does|did|have|has|had|just|also|only|still|at|for"
    r"|from|with|by|about|into|like|very|too|so|because|since|this|these|those|your|his|her|its"
    rf"|their)|'s|(?<!'s )(?<!'re )(?<!n't ){_THERE}\b(?:in|on))$",
    re.IGNORECASE,
)
#: What a request does not end with: "turn on the lights when" was cut off.
_CUT_OFF = re.compile(
    r"\b(?:when|whenever|if|until|till|unless|while|before|after|once|that|whether|and|or|but|to"
    r"|as|than|how|why|where|the|my|our|a|an|of)$",
    re.IGNORECASE,
)
_APART = re.compile(r"[,.;:!]\s+")
_BECAUSE = re.compile(
    r"^(?P<request>.+?),? (?:(?:because|'?cause|cuz|since) (?P<why>.+)"
    r"|so (?:that )?(?P<so>(?:i|we|he|she|they|you|nobody|everyone|everybody|(?:the|my|our) \w+)"
    r" (?:can|could|can't|cannot|don't|doesn't|won't)\b.*))$",
    re.IGNORECASE,
)
#: How it is, which needs no comma to be told from a request: "it's cold in here turn up the
#: heating", "the kitchen's dark turn on the lights".
_IT_IS = r"it's|its|it is|i'm|im|i am|we're|we are"
_SO = (
    r"(?:(?:a (?:bit|little|tad)|far|much|way|too|so|very|really|quite|rather|pretty|getting|still"
    r"|already|absolutely) )*"
    r"(?:cold|colder|warm|warmer|hot|hotter|chilly|freezing|boiling|dark|darker|bright|brighter"
    r"|light|sunny|loud|louder|noisy|quiet|late|early|stuffy|humid|raining|pouring|snowing|windy"
    r"|tired|exhausted|bored|hungry|awake|up|home|back|leaving"
    r"|(?:going|heading|off) (?:out|home|away|to (?:bed|sleep|work)))"
)
_ABOUT_NOW = (
    r"in here|in there|out there|out here|outside|inside|here|now|today|already|again|tonight"
)
_LEVELS = r"upstairs|downstairs"


def without_reason(text: str, places: Iterable[str] = ()) -> str:
    """The request without what explains it, but with what that says of where and what it is for.
    `places` are the names of the rooms and floors."""
    names = "|".join(re.escape(name) for name in sorted(places, key=len, reverse=True) if name)
    for _ in range(_MOST):
        if (rest := _shorter(text, names)) == text:
            break
        text = rest
    return text


def explains(clause: str) -> bool:
    """Whether a part of what was said only explains the rest: "I'm going to bed"."""
    said = _tidied(clause)
    more = (_TAKES_BACK, _WANTED, _GOES_ON, _CUT_OFF)
    return _explains(said) and not any(some.search(said) for some in more)


def is_how_it_is(clause: str, places: Iterable[str] = ()) -> bool:
    """Whether a part of what was said is only how it is in here or in one of these `places`: "it's
    too dark in here". Alone, that may ask for something; beside a request, it is the reason."""
    names = "|".join(re.escape(name) for name in sorted(places, key=len, reverse=True) if name)
    said = _tidied(clause)
    if re.match(r"(?:i'?m|i am|we're|we are)\b", said, re.IGNORECASE):  # which says who, not what
        return False
    return re.fullmatch(_state(names), said, re.IGNORECASE) is not None


def is_unfinished(clause: str) -> bool:
    """Whether more must follow what was said, though it is set apart: "should I", "don't"."""
    return _UNFINISHED.search(_tidied(clause)) is not None


def is_so(clause: str) -> bool:
    """Whether that says how things are, and not what somebody does: "the baby is asleep"."""
    return explains(clause) and _DOES.search(_tidied(clause)) is None


def _tidied(text: str) -> str:
    return " ".join(text.replace("\u2019", "'").split()).rstrip(" .,;:!")


def _shorter(text: str, names: str) -> str:
    said = _tidied(text)
    for reason, rest in _split(said, names):
        request = _pointed(reason, rest)
        if _CUT_OFF.search(request) or _ADD_IT.match(request):
            continue
        if (placed := _placed(reason, request, names)) is not None:
            return placed
    return text


def _split(said: str, names: str) -> Iterable[tuple[str, str]]:
    """Each way to take what was said for a reason and a request."""
    if found := _BECAUSE.match(said):
        yield found["why"] or found["so"], found["request"]
    if apart := [(m.start(), m.end()) for m in _APART.finditer(said)]:
        (first, after), (last, before) = apart[0], apart[-1]
        if _explains(said[:first]):
            yield said[:first], said[after:]
        if _explains(said[before:]) and _TAKES_BACK.search(said[before:]) is None:
            yield said[before:], said[:last]
    state = rf"({_state(names)})"
    if found := re.match(rf"{state} (.+)$", said, re.IGNORECASE):
        yield found[1], found[2]
    if found := re.match(rf"(.+?) {state}$", said, re.IGNORECASE):
        yield found[2], found[1]


def _state(names: str) -> str:
    """How it is, with all that belongs to it: "it's cold outside" asks for nothing."""
    about = rf"{_ABOUT_NOW}|{_LEVELS}" + (f"|{_in(names)}" if names else "")
    it_is = _IT_IS + (rf"|(?:(?:the|my|our) )?(?:{names})(?:'s| is)" if names else "")
    return rf"(?:{it_is}) {_SO}(?: (?:{about}))*+"


def _explains(clause: str) -> bool:
    return (
        len(clause.split()) <= _MOST_WORDS
        and _STATEMENT.match(clause) is not None
        and _NO_REASON.search(clause) is None
        and _UNFINISHED.search(clause) is None
    )


def _pointed(reason: str, request: str) -> str:
    """The request with the name of what it points at, where the reason has that."""
    last = reason.rpartition(" and ")[2]  # "the fridge is empty and we're out of milk"
    found = _LACKING.match(reason) or _LACKING.match(last) or _STATEMENT.match(reason)
    thing = found["thing"] if found else None
    if thing is None or _SOMEBODY.search(thing):
        return request
    return _DO_IT.sub(lambda said: f"{said[1]} {thing}", request)


def _in(names: str) -> str:
    return rf"(?:in|on|at) (?:the |my |our )?(?:{names})\b"


def _placed(reason: str, request: str, names: str) -> str | None:
    """The request, in the room that the reason names where it names none itself; None when the
    reason names one that need not be the one meant."""
    named = re.compile(rf"\b(?:{names + '|' if names else ''}{_LEVELS})\b", re.IGNORECASE)
    if named.search(request) or not named.search(reason):
        return request
    where = f"{_in(names)}|{_LEVELS}" if names else _LEVELS
    here = r"^(?:it|i|we|this|there)(?:'s|'m|'re| is| am| are)\b"
    if found := re.search(rf"{here}.* ({where})\b", reason, re.IGNORECASE):
        return f"{request} {found[1]}"
    if names and (found := re.match(rf"((?:the |my |our )?(?:{names}))(?:'s| is)\b", reason, re.I)):
        return f"{request} in {found[1]}"
    return None


__all__ = ["explains", "is_how_it_is", "is_so", "is_unfinished", "without_reason"]
