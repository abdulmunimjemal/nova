"""Which part of an unfinished sentence can begin, and what is left of it at the end."""
import pytest
from novakit.voice.listen.clauses import MAX_CUTS, changed, cuts, remainder


def test_cuts_are_at_words_longest_first():
    assert cuts("Open Safari, and then") == ["Open Safari, and then", "Open Safari, and", "Open Safari"]
    assert cuts("Open Safari, and then", after=3) == ["Open Safari, and then"]
    assert cuts("Open") == cuts("") == cuts("Open Safari", after=2) == []
    assert len(cuts("a b c d e f g h i j k l m n")) == MAX_CUTS


@pytest.mark.parametrize("full, begun, rest", [
    ("Open Safari and then check my email.", "Open Safari", "and then check my email."),
    ("Open Safari, and then check my email.", "Open safari", "and then check my email."),
    ("Open the Safari and check my email.", "Open Safari", "and check my email."),
    ("Check my mail and open Notes.", "Check my email", "and open Notes."),
    ("Open Safari.", "Open Safari", ""),
    ("What is the capital of France?", "Open Safari", None),
    ("Play some rock music and open Notes.", "Play some jazz music", "and open Notes."),
])
def test_remainder(full, begun, rest):
    assert remainder(full, begun) == rest


@pytest.mark.parametrize("full, begun, other", [
    ("Play some rock music and open Notes.", "Play some jazz music", True),
    ("Flights to Kenya please.", "Flights to Ken", True),
    ("Check my mail and open Notes.", "Check my email", True),
    ("Open the Safari and check my email.", "Open Safari", False),
    ("What is the capital of France?", "Open Safari", False),
])
def test_changed(full, begun, other):
    assert changed(full, begun) is other
