"""Hearing that someone wants to end a conversation (design 6.5)."""

import pytest

from seneschal.core.ending import ends


@pytest.mark.parametrize(
    "text",
    [
        "Never mind.",
        "nevermind",
        "Oh, never mind, Isabeau",
        "Isabeau, forget it please",
        "It doesn\u2019t matter now",
        "Actually, I've changed my mind",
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


@pytest.mark.parametrize(
    "text",
    ["", "stop the music", "cancel the pasta timer", "Isabeau", "please", "no lights in the hall"],
)
def test_other_requests_do_not(text: str) -> None:
    assert not ends(text, "Isabeau", listening=True)
