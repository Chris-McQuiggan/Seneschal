"""What came of a request to Home Assistant, as outcomes that a character words."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import cast

from seneschal.api import Fact, FactSpec, ListFact, Outcome, OutcomeSpec, TextFact
from seneschal.modules.skill_homeassistant.asking import Asking
from seneschal.modules.skill_homeassistant.understood import (
    ANSWERED_AS_DONE,
    LAST,
    Understood,
    action,
    answer,
    answer_outcomes,
    done_outcomes,
    media_facts,
    optional,
)

NO_MATCH = "core.ha.no_match"
_NO_TARGETS = "core.ha.error.no_valid_targets"

#: Home Assistant's intents for things that a character says better itself.
_LEFT_TO_OTHERS = frozenset({"HassRespond"})

#: What to say of a request that is not left to Home Assistant's looser matcher, by the kind of
#: `Doubt`; plain `NO_MATCH` for any other.
_DOUBTED = {
    "later": (
        "Something to do or stop at a time of day, which only an automation can",
        "turn on the lights at seven",
    ),
    "rule": (
        "Something to do whenever it is so, which only an automation can",
        "turn on the lights when it gets dark",
    ),
    "except": ("All but some", "turn off the lights except the hall"),
    "amount": ("An amount with no number", "open the blinds a little"),
    "several": (
        "Several requests in one, and one of them is none to Home Assistant",
        "turn on the lights and tell me a joke",
    ),
    "reminder": ("An alarm or a reminder, which there is nothing for", "remind me at eight"),
    "question": ("A question with no answer here", "who opened the garage door"),
    "now_only": ("A question about another time than now", "how warm will the study be tonight"),
}


# Reading what Home Assistant sends.


def as_dict(value: object) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def as_list(value: object) -> list[object]:
    return cast(list[object], value) if isinstance(value, list) else []


def as_text(value: object) -> str:
    return value if isinstance(value, str) else ""


def fact_text(facts: Mapping[str, Fact], name: str) -> str:
    fact = facts.get(name)
    return fact.value if isinstance(fact, TextFact) else ""


def error_code(result: object) -> str:
    """The code of the error that a `conversation/process` result is, if it is one."""
    return as_text(as_dict(as_dict(as_dict(result).get("response")).get("data")).get("code"))


def key_part(code: str) -> str:
    cleaned = "".join(c if c.isalnum() else "_" for c in code.lower()).strip("_")
    return cleaned if cleaned and cleaned[0].isalpha() else f"code_{cleaned or 'unknown'}"


# What was not sent.


def _nothing_said(**facts: Fact) -> dict[str, Fact]:
    return {"ha_speech": TextFact(value=""), **facts}


def unavailable() -> Outcome:
    return Outcome(key="core.ha.unavailable", severity="error", facts=_nothing_said())


def doubtful(kind: str, asks: bool = False) -> Outcome:
    """What to say of a request that was not sent, for what its words are about, or else for
    whether it `asks` something."""
    if kind == "left_alone":
        return Outcome(key="core.ha.left_alone", like="core.ask.cancelled")
    kind = kind or ("question" if asks else "")
    key = f"{NO_MATCH}.{kind}" if kind in _DOUBTED else NO_MATCH
    return Outcome(key=key, facts=_nothing_said(), severity="warning")


def not_known(name: str) -> Outcome:
    """What to say of a request about something that is not in the home."""
    facts = _nothing_said(unknown=TextFact(value=name))
    return Outcome(key=_NO_TARGETS, facts=facts, severity="error")


def no_list(lists: Sequence[str]) -> Outcome:
    """What to say of the shopping list where there is none, but perhaps other `lists`."""
    facts = _nothing_said(**({"lists": ListFact(items=tuple(lists))} if lists else {}))
    return Outcome(key="core.ha.error.no_list", facts=facts, severity="error")


# What was.


def outcome_from_response(
    result: object, found: Understood | None = None, how: Asking | None = None, said: str = ""
) -> Outcome:
    """What came of a request (`_outcome_of`), with the entities that Home Assistant changed or
    told of, which are "it" in the next one."""
    data = as_dict(as_dict(as_dict(result).get("response")).get("data"))
    outcome = _outcome_of(result, found, how, said)
    return outcome.model_copy(update={"about": tuple(_entities(data))})


def _entities(data: Mapping[str, object]) -> list[str]:
    """The entities that a request was successful with, in Home Assistant's order."""
    success = (as_dict(target) for target in as_list(data.get("success")))
    return [str(t["id"]) for t in success if t.get("type") == "entity" and t.get("id")]


def _outcome_of(result: object, found: Understood | None, how: Asking | None, said: str) -> Outcome:
    """Map a `conversation/process` result to an outcome, keeping HA's speech as `ha_speech`.
    `found` is what Home Assistant understood, which names the action or the question; `how` is
    the way it is asked in the language of what was `said`."""
    response = as_dict(as_dict(result).get("response"))
    speech = as_text(as_dict(as_dict(response.get("speech")).get("plain")).get("speech"))
    data = as_dict(response.get("data"))
    facts: dict[str, Fact] = {"ha_speech": TextFact(value=speech)}
    if found and found.intent in _LEFT_TO_OTHERS:
        return Outcome(key=NO_MATCH, facts=facts, severity="warning")
    kind = response.get("response_type")
    if kind == "action_done" and not (found and found.intent in ANSWERED_AS_DONE):
        success = [as_dict(t) for t in as_list(data.get("success"))]
        names = tuple(as_text(t.get("name")) for t in success)
        facts["targets"] = ListFact(items=tuple(n for n in names if n))
        failed = tuple(as_text(as_dict(t).get("name")) for t in as_list(data.get("failed")))
        if failed:
            # Home Assistant's own sentence says what went wrong.
            facts["failed"] = ListFact(items=tuple(n for n in failed if n))
            return Outcome(key="core.ha.done", facts=facts)
        changed = frozenset(_entities(data))
        if found is None:
            return Outcome(key="core.ha.done", facts=facts)
        name = action(found, changed)
        if not found.intent and not success and not speech.strip():
            # Its looser matcher takes "cancel that" for a change of mind, the one thing that it
            # says nothing to and that changes nothing.
            name = "never_mind"
        if name is None:
            if result_said := speech.strip().rstrip(".!"):
                return Outcome(
                    key="core.ha.done.other",
                    facts={**facts, "result": TextFact(value=result_said)},
                )
            return Outcome(key="core.ha.done", facts=facts)
        return Outcome(
            key=f"core.ha.done.{name}",
            facts={**facts, **found.facts, **media_facts(response)},
            ends=name in LAST,
        )
    if kind in {"action_done", "query_answer"}:
        answered = answer(found, speech) if found else None
        if answered is None:
            return Outcome(key="core.ha.query_answer", facts=facts)
        question, more = answered
        return Outcome(key=f"core.ha.query_answer.{question}", facts={**facts, **more})
    return _failed(as_text(data.get("code")) or "unknown", facts, found, how, said)


#: The intents that are for speakers and screens, and do not say so.
_OF_SPEAKERS = ("HassSetVolume", "HassMedia")


def _failed(
    code: str, facts: dict[str, Fact], found: Understood | None, how: Asking | None, said: str
) -> Outcome:
    """What an error of Home Assistant's is, as far as `found` tells more than its sentence."""
    key = f"core.ha.error.{key_part(code)}"
    if code == "no_intent_match":
        return _not_understood(how, said, facts)
    speech = fact_text(facts, "ha_speech").strip(".! ").casefold()
    if how and code == "no_valid_targets" and speech in how.says_which:
        return Outcome(key="core.ha.error.which_one", facts=facts, severity="error")
    if found is None:
        return Outcome(key=key, facts=facts, severity="error")
    if code == "no_valid_targets":
        if found.intent:
            return _no_target(facts, found, how)
        if found.unknown and not (how and how.nameless(found.unknown)):
            facts["unknown"] = TextFact(value=found.unknown)
        elif how:
            return _not_understood(how, said, facts)
    elif found.intent == "HassMediaSearchAndPlay" and code == "failed_to_handle":
        return Outcome(
            key="core.ha.error.nothing_found", facts={**facts, **found.facts}, severity="error"
        )
    if how and speech in how.says_nothing:
        facts["ha_speech"] = TextFact(value="")
    return Outcome(key=key, facts=facts, severity="error")


def _not_understood(how: Asking | None, said: str, facts: Mapping[str, Fact]) -> Outcome:
    key = f"{NO_MATCH}.question" if how and how.asks(said) else NO_MATCH
    return Outcome(key=key, facts=dict(facts), severity="warning")


def _no_target(facts: Mapping[str, Fact], found: Understood, how: Asking | None) -> Outcome:
    """Home Assistant understood a request, but it has nothing that it may use for it."""
    key = _NO_TARGETS
    about = {k: found.facts[k] for k in ("name", "room", "floor") if k in found.facts}
    more: dict[str, Fact] = {}
    if "name" in about:
        if len(found.targets) > 1:
            key = "core.ha.error.several"
        elif "room" in about or "floor" in about:
            more["unknown"] = about["name"]
        elif not found.targets:
            key = "core.ha.error.not_exposed"
    elif found.intent.startswith("HassSetVolume") and len(found.targets) > 1:  # and none plays
        key = "core.ha.error.which_one"
    elif not found.targets:
        kind = fact_text(found.facts, "device_class") or fact_text(found.facts, "domain")
        if not kind and found.intent.startswith(_OF_SPEAKERS):
            kind = "media_player"
        if how and (called := how.kinds.get(kind) or how.kinds.get(kind.removesuffix("s"))):
            more["kind"] = TextFact(value=called)
    return Outcome(key=key, facts={**facts, **about, **more}, severity="error")


def together(outcomes: Sequence[Outcome]) -> Outcome:
    """One outcome for the requests in one: "turn off the kitchen lights and the hall lights". It
    is what they share, with the names and rooms of all."""
    joined = _joined(outcomes)
    about = tuple(dict.fromkeys(entity for o in outcomes for entity in o.about))
    return joined.model_copy(update={"about": about})


def _joined(outcomes: Sequence[Outcome]) -> Outcome:
    first = outcomes[0]
    done = [o for o in outcomes if o.severity == "info"]
    if len(outcomes) == 1 or not done:
        return first
    speech = [s for o in done if (s := fact_text(o.facts, "ha_speech").strip())]
    said = " ".join(s if s.endswith((".", "!", "?")) else f"{s}." for s in speech)
    targets = tuple(
        name
        for o in done
        if isinstance(listed := o.facts.get("targets"), ListFact)
        for name in listed.items
    )
    facts: dict[str, Fact] = {}
    if targets:
        facts["targets"] = ListFact(items=tuple(dict.fromkeys(targets)))
    result = TextFact(value=said.rstrip(".!"))
    if failed := next((o for o in outcomes if o.severity != "info"), None):
        if result.value:
            facts["result"] = result
        about = {k: failed.facts[k] for k in ("unknown", "name") if k in failed.facts}
        return Outcome(key="core.ha.partly_done", facts={**facts, **about}, severity="warning")
    facts["ha_speech"] = TextFact(value=said)
    alike = len({(o.key, "name" in o.facts, "room" in o.facts) for o in outcomes}) == 1
    if not (alike and first.key.startswith("core.ha.done.") and "result" not in first.facts):
        fact, key = (
            ("answer", "core.ha.query_answer.other")
            if all(o.key.startswith("core.ha.query_answer") for o in outcomes)
            else ("result", "core.ha.done.other")
        )
        return Outcome(key=key, facts={**facts, fact: result})
    for name, fact in first.facts.items():
        if name in {"name", "room", "floor"}:
            each = tuple(dict.fromkeys(fact_text(o.facts, name) for o in outcomes))
            facts[name] = TextFact(value=" and ".join(each))
        elif all(o.facts.get(name) == fact for o in outcomes):
            facts.setdefault(name, fact)
    return Outcome(key=first.key, facts=facts, ends=first.ends)


# What there is to say, for the Responses page.

_HA_SPEECH = FactSpec(
    type="text",
    example=TextFact(value="Turned on the lights."),
    description="Home Assistant's own reply",
)


def _speech(example: str) -> FactSpec:
    return _HA_SPEECH.model_copy(update={"example": TextFact(value=example)})


_DONE = {
    "ha_speech": _HA_SPEECH,
    "targets": optional(
        ListFact(items=("the kitchen light", "the hall light")), "What Home Assistant changed"
    ),
    "failed": optional(ListFact(items=("the porch light",)), "What it could not change"),
}

#: Every outcome of a request to Home Assistant's agent.
DELEGATED: tuple[OutcomeSpec, ...] = (
    OutcomeSpec(
        key="core.ha.done",
        facts=_DONE,
        description="Done, with no key of its own, or with part of it failed",
    ),
    *done_outcomes({k: v for k, v in _DONE.items() if k != "failed"}),
    OutcomeSpec(
        key="core.ha.partly_done",
        facts={
            "targets": _DONE["targets"],
            "result": optional(
                TextFact(value="Turned on the lights"), "What was done, in Home Assistant's words"
            ),
            "unknown": optional(
                TextFact(value="disco ball"), "What it does not know, as it was heard"
            ),
            "name": optional(
                TextFact(value="garage siren"), "What it knows, but may not or could not use"
            ),
        },
        description="Several things in one request, of which one could not be done: “turn on the "
        "lights and the disco ball”",
    ),
    OutcomeSpec(
        key="core.ha.query_answer", facts={"ha_speech": _speech("The kitchen is 21 degrees.")}
    ),
    *answer_outcomes({"ha_speech": _HA_SPEECH}),
    OutcomeSpec(
        key="core.ha.left_alone",
        description="Asked not to do something, such as “don't turn off the lights”: nothing was "
        "changed",
    ),
    OutcomeSpec(
        key=NO_MATCH,
        description="Not understood, by Seneschal or Home Assistant",
        facts={"ha_speech": _HA_SPEECH},
    ),
    *(
        OutcomeSpec(
            key=f"{NO_MATCH}.{kind}",
            description=f"{what}: “{example}”. Nothing was done",
        )
        for kind, (what, example) in _DOUBTED.items()
    ),
    OutcomeSpec(
        key=_NO_TARGETS,
        description="Home Assistant knows no such device, room or floor, or none it may use",
        facts={
            "ha_speech": _speech("Sorry, I am not aware of any device called reeding lamp"),
            "unknown": optional(
                TextFact(value="reeding lamp"), "What it does not know, as it was heard"
            ),
            "kind": optional(
                TextFact(value="lights"), "What there is none of in the room or on the floor"
            ),
            "room": optional(
                TextFact(value="attic"), "The room, when it was named or is the speaker's"
            ),
            "floor": optional(TextFact(value="upstairs"), "The floor, when it was named"),
        },
    ),
    OutcomeSpec(
        key="core.ha.error.not_exposed",
        description="Home Assistant has the device, but it is not exposed to Assist",
        facts={
            "ha_speech": _HA_SPEECH,
            "name": FactSpec(type="text", example=TextFact(value="garage siren")),
        },
    ),
    OutcomeSpec(
        key="core.ha.error.several",
        description="More than one device has that name",
        facts={
            "ha_speech": _HA_SPEECH,
            "name": FactSpec(type="text", example=TextFact(value="reading lamp")),
        },
    ),
    OutcomeSpec(
        key="core.ha.error.which_one",
        description="More than one device would do and none was named, as for music where there "
        "are several speakers",
        facts={"ha_speech": _speech("Sorry, more than one device matched your request")},
    ),
    OutcomeSpec(
        key="core.ha.error.on_its_way",
        description="What Home Assistant was asked to do after a while cannot be taken back",
    ),
    OutcomeSpec(
        key="core.ha.error.nothing_found",
        description="No music or other media by that name",
        facts={
            "ha_speech": _HA_SPEECH,
            "search": optional(TextFact(value="clair de lune"), "What was asked for"),
        },
    ),
    OutcomeSpec(
        key="core.ha.error.no_list",
        description="Home Assistant has no shopping list",
        facts={
            "ha_speech": _HA_SPEECH,
            "lists": optional(ListFact(items=("Jobs", "Party")), "The lists it has"),
        },
    ),
)


__all__ = [
    "DELEGATED",
    "NO_MATCH",
    "as_dict",
    "as_list",
    "as_text",
    "doubtful",
    "error_code",
    "fact_text",
    "key_part",
    "no_list",
    "not_known",
    "outcome_from_response",
    "together",
    "unavailable",
]
