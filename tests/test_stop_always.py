"""Nova's own words picked up by the mic are left out of what the user said, so it never answers itself."""
from novakit.voice.listen import own_voice

SAID = ["The kettle timer has four minutes left.", "Say the word when the oven is ready and I will start the next step."]


def test_own_sentences_are_left_out_and_the_users_words_stay():
    left = own_voice.without_own("Leave the menu alone. Stop. The kettle timer has four minutes left. Say the word when "
                                 "the oven is ready and I will start the next step. Go to sleep.", SAID)
    assert "next step" not in left and "Leave the menu alone" in left and "Go to sleep" in left
    assert own_voice.without_own("What about the other game?", SAID) == "What about the other game?"


def test_a_paraphrase_of_its_own_words_is_its_own():
    assert own_voice.own_share("I've stopped.", ["I've stopped, as you asked."]) == 1.0
    assert own_voice.own_share("open the second one", ["Do you want the first one or the second one?"]) < 0.8
