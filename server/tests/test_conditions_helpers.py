"""The condition helpers the pack editor uses to name what a condition can read."""

from __future__ import annotations

from decimal import Decimal

from seneschal.modules.responder_templates import conditions


def test_literal_writes_values_as_a_condition_would() -> None:
    assert conditions.literal(None) == "none"
    assert conditions.literal(True) == "true"
    assert conditions.literal(False) == "false"
    assert conditions.literal('say "hi"') == '"say \\"hi\\""'
    assert conditions.literal(Decimal("2.5")) == "2.5"
    assert conditions.literal(3) == "3"
    assert conditions.literal(("a", None)) == '["a", none]'


def test_paths_lists_every_name_read() -> None:
    cond = conditions.parse(
        "not (facts.a == 1) and (context.room in [facts.b, 'x'] or person.name)"
    )
    assert conditions.paths(cond) == (
        ("facts", "a"),
        ("context", "room"),
        ("facts", "b"),
        ("person", "name"),
    )
