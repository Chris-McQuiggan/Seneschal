"""Characters' IDs, ports and files (design 5.1)."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from seneschal.core.characters import (
    Character,
    CharacterDraft,
    CharacterStore,
    default_character,
    free_port,
    new_id,
)


def test_ids_come_from_names() -> None:
    assert new_id("Alpha", []) == "alpha"
    assert new_id("Alpha", ["alpha", "alpha-2"]) == "alpha-3"
    assert new_id("Zoë the Great!", []) == "zoe-the-great"
    assert new_id("42", []) == "c-42"
    assert new_id("!!!", []) == "character"
    assert len(new_id("x" * 100, [])) <= 32
    Character(id=new_id("9 lives " * 10, []), name="n", port=10700)


def test_free_ports() -> None:
    assert free_port([]) == 10700
    assert free_port([10700, 10701, 10703]) == 10702


def test_new_fields_are_checked() -> None:
    Character(id="a", name="A", port=10700, accent="#3D5A80", pronouns="she/her")
    with pytest.raises(ValidationError):
        Character(id="a", name="A", port=10700, accent="blue")
    with pytest.raises(ValidationError):
        CharacterDraft(name="A", language="english please")
    with pytest.raises(ValidationError):
        CharacterDraft(name="")
    assert CharacterDraft(name="A", language="en_GB").language == "en_GB"


def test_store_deletes_a_character(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "characters")
    assert store.ids() == []
    store.load()
    store.save(Character(id="bravo", name="Bravo", port=10701))
    assert store.ids() == ["bravo", default_character().id]
    store.delete("bravo")
    store.delete("bravo")  # already gone
    for bad in ("..", "../x", ".", ""):
        with pytest.raises(ValueError, match="not a character ID"):
            store.delete(bad)  # never outside the characters directory
    assert store.ids() == [default_character().id]
    assert tmp_path.exists()
