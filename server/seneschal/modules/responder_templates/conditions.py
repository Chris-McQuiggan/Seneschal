"""The `when` language of response packs (design 6.2): a safe expression over `facts`,
`context`, `person` and `world`.

Comparisons, `and`, `or`, `not`, `in`, `not in`, attribute access, parentheses and literals
(strings, numbers, `true`, `false`, `none`, lists). There are no calls, no indexing, no
loops and no assignment: an expression is parsed into a small tree when the pack loads and
evaluated by walking it, never by Python's `eval`.

In a comparison a fact stands for its value: text, count and number facts for their value,
a duration for its length in seconds, an instant for its epoch milliseconds, a date for its
ISO text, a room for its area ID, a list for its items, and the weather for its skies and what
falls ("cloudy", "rain"). Attribute access reaches a fact's fields (`facts.room.name`). A name that
is not there is `none`; ordering against `none` is false.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from seneschal.api import (
    AgendaFact,
    CountFact,
    DateFact,
    DurationFact,
    Fact,
    InstantFact,
    ListFact,
    NumberFact,
    RequestContext,
    RoomFact,
    TextFact,
    TimersFact,
    WeatherFact,
)

MAX_LENGTH = 500
MAX_DEPTH = 32
ROOTS = ("facts", "context", "person", "world")

type Value = str | int | float | Decimal | bool | tuple[Value, ...] | None


class ConditionError(ValueError):
    """An expression that does not parse."""


_TOKEN = re.compile(
    r"""\s*(?:
        (?P<number>\d+(?:\.\d+)?)
      | (?P<string>'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")
      | (?P<op>==|!=|<=|>=|<|>|\(|\)|\[|\]|,|\.)
      | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
    )""",
    re.VERBOSE,
)

_KEYWORDS = {"and", "or", "not", "in", "true", "false", "none", "True", "False", "None"}


@dataclass(frozen=True)
class _Tok:
    kind: str
    text: str


def _tokens(source: str) -> list[_Tok]:
    out: list[_Tok] = []
    pos = 0
    while pos < len(source):
        if source[pos:].strip() == "":
            break
        m = _TOKEN.match(source, pos)
        if m is None or m.end() == pos:
            raise ConditionError(f"unexpected character at {pos}: {source[pos]!r}")
        kind = m.lastgroup or ""
        text = m.group(kind)
        if kind == "name" and text in _KEYWORDS:
            kind = "kw"
        out.append(_Tok(kind, text))
        pos = m.end()
    return out


@dataclass(frozen=True)
class Lit:
    value: Value


@dataclass(frozen=True)
class Path:
    names: tuple[str, ...]


@dataclass(frozen=True)
class Seq:
    items: tuple[Node, ...]


@dataclass(frozen=True)
class And:
    items: tuple[Node, ...]


@dataclass(frozen=True)
class Or:
    items: tuple[Node, ...]


@dataclass(frozen=True)
class Not:
    item: Node


@dataclass(frozen=True)
class Cmp:
    op: str
    left: Node
    right: Node


type Node = Lit | Path | Seq | And | Or | Not | Cmp


class _Parser:
    def __init__(self, tokens: list[_Tok]) -> None:
        self.t = tokens
        self.i = 0
        self.depth = 0

    def peek(self) -> _Tok | None:
        return self.t[self.i] if self.i < len(self.t) else None

    def take(self, text: str | None = None) -> _Tok:
        tok = self.peek()
        if tok is None or (text is not None and tok.text != text):
            want = text or "more input"
            raise ConditionError(f"expected {want}, found {tok.text if tok else 'the end'}")
        self.i += 1
        return tok

    def at(self, text: str) -> bool:
        tok = self.peek()
        return tok is not None and tok.kind in {"op", "kw"} and tok.text == text

    def nest(self) -> None:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise ConditionError("expression is nested too deeply")

    def parse(self) -> Node:
        node = self.or_()
        if self.peek() is not None:
            raise ConditionError(f"unexpected {self.take().text!r}")
        return node

    def or_(self) -> Node:
        items = [self.and_()]
        while self.at("or"):
            self.take()
            items.append(self.and_())
        return items[0] if len(items) == 1 else Or(tuple(items))

    def and_(self) -> Node:
        items = [self.not_()]
        while self.at("and"):
            self.take()
            items.append(self.not_())
        return items[0] if len(items) == 1 else And(tuple(items))

    def not_(self) -> Node:
        if self.at("not"):
            self.take()
            self.nest()
            node: Node = Not(self.not_())
            self.depth -= 1
            return node
        return self.cmp()

    def cmp(self) -> Node:
        left = self.atom()
        tok = self.peek()
        if tok is None:
            return left
        if tok.text in {"==", "!=", "<", "<=", ">", ">="} and tok.kind == "op":
            self.take()
            return Cmp(tok.text, left, self.atom())
        if self.at("in"):
            self.take()
            return Cmp("in", left, self.atom())
        if self.at("not"):
            self.take()
            self.take("in")
            return Cmp("not in", left, self.atom())
        return left

    def atom(self) -> Node:
        tok = self.take()
        if tok.kind == "number":
            return Lit(Decimal(tok.text))
        if tok.kind == "string":
            return Lit(_unquote(tok.text))
        if tok.kind == "kw" and tok.text in {"true", "True"}:
            return Lit(True)
        if tok.kind == "kw" and tok.text in {"false", "False"}:
            return Lit(False)
        if tok.kind == "kw" and tok.text in {"none", "None"}:
            return Lit(None)
        if tok.text == "(":
            self.nest()
            node = self.or_()
            self.take(")")
            self.depth -= 1
            return node
        if tok.text == "[":
            items: list[Node] = []
            while not self.at("]"):
                items.append(self.atom())
                if not self.at("]"):
                    self.take(",")
            self.take("]")
            return Seq(tuple(items))
        if tok.kind == "name":
            if tok.text not in ROOTS:
                raise ConditionError(
                    f"unknown name {tok.text!r}: use facts, context, person or world"
                )
            names = [tok.text]
            while self.at("."):
                self.take()
                part = self.take()
                if part.kind != "name" or part.text.startswith("_"):
                    raise ConditionError(f"bad attribute {part.text!r}")
                names.append(part.text)
            return Path(tuple(names))
        raise ConditionError(f"unexpected {tok.text!r}")


def _unquote(text: str) -> str:
    body = text[1:-1]
    return re.sub(r"\\(.)", r"\1", body)


@dataclass(frozen=True)
class Condition:
    """A parsed `when` expression."""

    source: str
    tree: Node

    def __call__(self, facts: Mapping[str, Fact], context: RequestContext) -> bool:
        return _truthy(_eval(self.tree, facts, context))


def parse(source: str) -> Condition:
    if len(source) > MAX_LENGTH:
        raise ConditionError(f"expression is longer than {MAX_LENGTH} characters")
    return Condition(source, _Parser(_tokens(source)).parse())


def _truthy(value: Value) -> bool:
    return bool(value)


def _fact_value(fact: Fact) -> Value:
    match fact:
        case TextFact(value=v):
            return v
        case CountFact(value=v):
            return v
        case NumberFact(value=v):
            try:
                return Decimal(v)
            except InvalidOperation:
                return v
        case DurationFact(ms=ms):
            return Decimal(ms) / 1000
        case InstantFact(epoch_ms=ms):
            return ms
        case DateFact(iso=iso):
            return iso
        case RoomFact(area_id=a):
            return a
        case ListFact(items=items):
            return items
        case AgendaFact(items=items) | TimersFact(items=items):
            return tuple(item.name for item in items)
        case WeatherFact(items=items):
            skies = (item.sky for item in items)
            falls = (s.what for item in items for s in item.spells if s.amount != "none")
            return tuple(dict.fromkeys(name for name in (*skies, *falls) if name))


def _fact_field(fact: Fact, name: str) -> Value:
    if name not in type(fact).model_fields or name == "type":
        return None
    if name == "items":  # their names
        return _fact_value(fact)
    value: object = getattr(fact, name)
    return value if isinstance(value, str | int | bool) else None


def _context_value(context: RequestContext, names: tuple[str, ...]) -> Value:
    allowed: dict[str, Callable[[], Value]] = {
        "room": lambda: context.area_id,
        "language": lambda: context.language,
        "character": lambda: context.character_id,
        "satellite": lambda: context.satellite_id,
        "device": lambda: context.device_id,
    }
    if len(names) != 1 or names[0] not in allowed:
        return None
    return allowed[names[0]]()


def _world_value(context: RequestContext, names: tuple[str, ...]) -> Value:
    """`world.days`, `world.days_off`, `world.events` (tuples of IDs), `world.date`,
    `world.sunrise` and `world.sunset` (the next ones, in epoch milliseconds), `world.day.<id>`
    (an entry's day number) and `world.<fact>` (a bridged fact)."""
    world = context.world
    if world is None or not names:
        return None
    first, rest = names[0], names[1:]
    if first in WORLD_LISTS and not rest:
        return tuple(getattr(world, first))
    if first == "date" and not rest:
        return world.date
    if first in WORLD_TIMES and not rest:
        return getattr(world, f"{first}_ms")
    if first == "day":
        return world.event_day.get(".".join(rest)) if rest else None
    if not rest:
        return world.facts.get(first)
    return None


def _person_value(context: RequestContext, names: tuple[str, ...]) -> Value:
    person = context.person
    if not names:
        return person.id if person else None
    if person is None or len(names) != 1:
        return None
    return {"id": person.id, "name": person.name, "source": person.source}.get(names[0])


def _path(names: tuple[str, ...], facts: Mapping[str, Fact], context: RequestContext) -> Value:
    root, rest = names[0], names[1:]
    if root == "facts":
        if not rest:
            return tuple(sorted(facts))
        fact = facts.get(rest[0])
        if fact is None:
            return None
        if len(rest) == 1:
            return _fact_value(fact)
        if len(rest) == 2:
            return _fact_field(fact, rest[1])
        return None
    if root == "context":
        return _context_value(context, rest)
    if root == "world":
        return _world_value(context, rest)
    return _person_value(context, rest)


def _num(value: Value) -> Decimal | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float | Decimal):
        return Decimal(value)
    return None


def _compare(op: str, a: Value, b: Value) -> bool:
    na, nb = _num(a), _num(b)
    if na is not None and nb is not None:
        a, b = na, nb
    if op == "==":
        return a == b
    if op == "!=":
        return a != b
    if op in {"in", "not in"}:
        if isinstance(b, tuple):
            found = a in b or (na is not None and any(_num(x) == na for x in b))
        elif isinstance(b, str) and isinstance(a, str):
            found = a in b
        else:
            found = False
        return found if op == "in" else not found
    if a is None or b is None:
        return False
    if isinstance(a, Decimal) and isinstance(b, Decimal):  # noqa: SIM114 - keeps each pair typed
        order = (a > b) - (a < b)
    elif isinstance(a, str) and isinstance(b, str):
        order = (a > b) - (a < b)
    else:
        return False
    return {"<": order < 0, "<=": order <= 0, ">": order > 0, ">=": order >= 0}[op]


def _eval(node: Node, facts: Mapping[str, Fact], context: RequestContext) -> Value:
    match node:
        case Lit(value=v):
            return v
        case Path(names=names):
            return _path(names, facts, context)
        case Seq(items=items):
            return tuple(_eval(n, facts, context) for n in items)
        case And(items=items):
            return all(_truthy(_eval(n, facts, context)) for n in items)
        case Or(items=items):
            return any(_truthy(_eval(n, facts, context)) for n in items)
        case Not(item=item):
            return not _truthy(_eval(item, facts, context))
        case Cmp(op=op, left=left, right=right):
            return _compare(op, _eval(left, facts, context), _eval(right, facts, context))


#: The names `context.` offers, and the fields `person.` offers.
CONTEXT_NAMES = ("room", "language", "character", "satellite", "device")
PERSON_FIELDS = ("id", "name", "source")
#: The lists `world.` offers; `world.date`, `world.day.<id>` and `world.<fact>` too.
WORLD_LISTS = ("days", "days_off", "events")
#: The instants `world.` offers, in epoch milliseconds, and as `{sunrise}` and `{sunset}` in lines.
WORLD_TIMES = ("sunrise", "sunset")


def literal(value: Value) -> str:
    """A value as a condition writes it: `"text"`, `2.5`, `true`, `none`, `["a", "b"]`."""
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, tuple):
        return "[" + ", ".join(literal(v) for v in value) + "]"
    return str(value)


def value_of(names: tuple[str, ...], facts: Mapping[str, Fact], context: RequestContext) -> Value:
    """What a name such as `facts.room.name` or `context.room` gives with these facts."""
    return _path(names, facts, context)


def fact_fields(fact: Fact) -> tuple[str, ...]:
    """The fields `facts.<name>.<field>` reaches that say more than the fact's own value: a
    room's `name`, a duration's `ms`, a number's `unit`."""
    main = _fact_value(fact)
    return tuple(
        name
        for name in type(fact).model_fields
        if name != "type" and (v := _fact_field(fact, name)) is not None and v != main
    )


def paths(condition: Condition) -> tuple[tuple[str, ...], ...]:
    """Every name the condition reads, such as `("facts", "room", "name")`, in order."""
    found: list[tuple[str, ...]] = []

    def walk(node: Node) -> None:
        match node:
            case Path(names=names):
                found.append(names)
            case Seq(items=items) | And(items=items) | Or(items=items):
                for n in items:
                    walk(n)
            case Not(item=item):
                walk(item)
            case Cmp(left=left, right=right):
                walk(left)
                walk(right)
            case Lit():
                pass

    walk(condition.tree)
    return tuple(found)
