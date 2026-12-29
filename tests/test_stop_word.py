"""The one fixed phrase: stop. It stops Nova, never cuts what the person says, and never stops on a question that only mentions
stopping. Pure functions, no audio."""
import pytest

from novakit.brain.decide import stop_word as sw

STOPS = ["Stop", "Stop.", "stop!", "A stop.", "Oh, stop", "Wait, stop.", "Wait, wait, wait, stop.", "No, Nova, stop",
         "Hey Nova, stop", "Nova stop", "No no stop", "stop it", "Stop that.", "Stop everything.", "stop stop stop",
         "Stop right there.", "Okay, stop now please", "No, stop. Fucking stop."]
QUESTIONS = ["How do I stop a Docker container?", "Why won't the build stop", "Don't stop the build",
             "Is there a bus stop near me", "Start a stopwatch for five minutes", "Find nonstop flights to Cairo",
             "The process stopped again", "It stops after a minute", "git, how do I stop tracking a file",
             "Can you make the service stop restarting on boot"]
LEADING = ["Stop the Docker container from restarting", "Stop words in NLP, what are they?",
           "stop, open my mail instead", "Stop by the office at five"]


@pytest.mark.parametrize("said", STOPS)
def test_a_stop_is_a_stop_alone_and_never_a_request(said):
    assert sw.leads(said) and sw.only(said)
    o = sw.order(said, busy=False)
    assert o.halt == "stop" and not o.goes_on        # nothing of it goes to the model as a request


@pytest.mark.parametrize("said", QUESTIONS)
def test_a_question_about_stopping_never_stops_nova(said):
    assert not sw.leads(said) and not sw.only(said)
    assert sw.order(said, busy=False) is None


@pytest.mark.parametrize("said", QUESTIONS)
def test_while_busy_a_long_sentence_that_mentions_stop_is_no_stop(said):
    if len(said.split()) > sw.SHORT_END:
        assert sw.order(said, busy=True) is None


@pytest.mark.parametrize("said", LEADING)
def test_words_that_begin_with_stop_stop_nova_only_while_busy_and_are_still_heard_whole(said):
    assert sw.order(said, busy=False) is None        # idle: an ordinary request, untouched
    o = sw.order(said, busy=True)
    assert o.halt == "stop" and o.goes_on            # busy: Nova stops, and the whole sentence is the new request


def test_a_short_sentence_ending_in_stop_counts_only_as_a_whole_sentence_while_busy():
    assert sw.during("Hey, uh, shut up, stop.") and sw.order("Hey, uh, shut up, stop.", busy=True).halt == "stop"
    assert sw.order("Hey, uh, shut up, stop.", busy=False) is None
    assert not sw.leads("how do I stop")             # a partial: "how do I stop" may go on "... the container"
