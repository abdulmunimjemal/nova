"""Numbers are read as words before the voice model speaks (voice models misread digits)."""
import pytest

from novakit.voice.speak.spoken import clean_for_speech, ordinal, say_numbers, words, year


@pytest.mark.parametrize("text, said", [
    ("It's 8:15 pm.", "It's eight fifteen p m."),
    ("Meeting at 9:00.", "Meeting at nine o'clock."),
    ("Leave at 7:05", "Leave at seven oh five"),
    ("Tomorrow is 18°C, tonight 14.", "Tomorrow is eighteen degrees Celsius, tonight fourteen."),
    ("Starts in 10 minutes.", "Starts in ten minutes."),
    ("$12.50, or $1,200 a year", "twelve dollars fifty cents, or one thousand two hundred dollars a year"),
    ("about $3k", "about three thousand dollars"),
    ("Up 3.5% since 2026.", "Up three point five percent since twenty twenty-six."),
    ("The 21st and 2nd floor.", "The twenty-first and second floor."),
    ("Call +971 50 123 4567.", "Call plus nine seven one five zero one two three four five six seven."),
    ("It is -5 outside", "It is minus five outside"),
    ("In 1905 and 2008.", "In nineteen oh five and two thousand eight."),
    ("Code 0042.", "Code zero zero four two."),
    ("at 7am.", "at seven a m."),
    ("1,234,567 rows", "one million two hundred thirty-four thousand five hundred sixty-seven rows"),
    ("No numbers here.", "No numbers here."),
])
def test_say_numbers(text, said):
    assert say_numbers(text) == said


def test_words_and_ordinals():
    assert words(0) == "zero" and words(115) == "one hundred fifteen" and words(2_000_001) == "two million one"
    assert ordinal(3) == "third" and ordinal(40) == "fortieth" and ordinal(112) == "one hundred twelfth"
    assert year(2000) == "two thousand" and year(1900) == "nineteen hundred"


def test_pause_tags_keep_their_digits():
    assert clean_for_speech("Done.<p:500> 3 items") == "Done.<p:500> three items"
