"""Reply markup: cues leave the text and keep their place (design 6.3)."""

from __future__ import annotations

from seneschal.core.markup import Cue, parse, plain


def test_plain_text_has_no_cues() -> None:
    assert plain("[smile] Very good. [gesture:bow] Five minutes.") == "Very good. Five minutes."
    assert plain("Done [nod].") == "Done."
    assert plain("  No cues here.  ") == "No cues here."
    assert plain("[smile]") == ""


def test_cue_offsets_index_the_plain_text() -> None:
    m = parse("[smile] Very good. [gesture:bow] Five minutes.")
    assert m.text == "Very good. Five minutes."
    assert m.cues == (Cue(offset=0, name="smile"), Cue(offset=11, name="gesture:bow"))
    assert m.text[m.cues[1].offset :].startswith("Five")


def test_square_brackets_that_are_not_cues_stay() -> None:
    assert plain("Item [1] and [Kitchen]") == "Item [1] and [Kitchen]"
