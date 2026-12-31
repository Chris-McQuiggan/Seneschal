"""Hearing that someone wants to end a conversation, or answers yes or no (design 6.5)."""

import pytest

from seneschal.core.ending import agrees, ends, is_all, refuses, takes_back, undoes


@pytest.mark.parametrize(
    "text",
    [
        "Never mind.",
        "nevermind",
        "Oh, never mind, Isabeau",
        "Isabeau, forget it please",
        "It doesn\u2019t matter now",
        "Actually, I've changed my mind",
        "stop talking",
        "Isabeau, stop listening",
    ],
)
def test_ends_at_any_time(text: str) -> None:
    assert ends(text, "Isabeau", listening=False)
    assert ends(text, "Isabeau", listening=True)


@pytest.mark.parametrize(
    "text", ["Stop", "stop, Isabeau", "Cancel that, thanks", "No", "No, thank you", "That's all."]
)
def test_ends_only_while_listening(text: str) -> None:
    assert ends(text, "Isabeau", listening=True)
    assert not ends(text, "Isabeau", listening=False)


@pytest.mark.parametrize("text", ["Cancel that, thanks", "stop that", "cancel", "Cancel it!"])
def test_what_may_be_for_what_was_just_done(text: str) -> None:
    assert undoes(text, "Isabeau")
    assert ends(text, "Isabeau", listening=True)


def test_the_end_of_a_request() -> None:
    """After "turn off the lights": that it is not to be done after all, or that it is all."""
    for text in ("never mind", "oh, forget it", "actually, I've changed my mind", "Nevermind."):
        assert (takes_back(text), is_all(text)) == (True, False), text
    for text in ("that's all", "that's it, thanks", "that will be all please", "I'm done"):
        assert (takes_back(text), is_all(text)) == (False, True), text
    # These are about something else, or an answer.
    for text in ("no", "stop", "cancel that", "that's all of them", "don't worry", "please", ""):
        assert (takes_back(text), is_all(text)) == (False, False), text


@pytest.mark.parametrize("text", ["undo that", "Undo it, please", "Don't do that!"])
def test_what_is_only_for_what_was_just_done(text: str) -> None:
    assert undoes(text, "Isabeau")
    assert not ends(text, "Isabeau", listening=True)


@pytest.mark.parametrize("text", ["stop", "No", "never mind", "stop talking", "that's all", ""])
def test_what_is_only_for_the_conversation(text: str) -> None:
    assert not undoes(text, "Isabeau")


@pytest.mark.parametrize(
    "text",
    ["", "stop the music", "cancel the pasta timer", "Isabeau", "please", "no lights in the hall"],
)
def test_other_requests_do_not(text: str) -> None:
    assert not ends(text, "Isabeau", listening=True)


@pytest.mark.parametrize(
    "text",
    [
        "Yes",
        "yes please, Isabeau",
        "Yeah, go on then",
        "please do",
        "Oh yes, do that please",
        "OK, sure",
        "I do",
        "Of course!",
        "Yes, quickly, hurry up",
    ],
)
def test_a_yes(text: str) -> None:
    assert agrees(text, "Isabeau")
    assert not refuses(text, "Isabeau")


@pytest.mark.parametrize(
    "text",
    [
        "No",
        "no thanks",
        "Nah, not now",
        "No, I'm fine",
        "I'm all right, thank you",
        "It's OK, don't worry",
        "No, please don't do that",
        "No, I don't need any help",
        "Of course not",
        "Sorry, it was nothing",
        "False alarm",
        "Never mind, Isabeau",
    ],
)
def test_a_no(text: str) -> None:
    assert refuses(text, "Isabeau")
    assert not agrees(text, "Isabeau")


@pytest.mark.parametrize(
    "text",
    ["", "fine", "all right", "Isabeau", "yes, the kitchen", "no lights", "do the hoovering"],
)
def test_what_is_neither(text: str) -> None:
    assert not agrees(text, "Isabeau")
    assert not refuses(text, "Isabeau")
