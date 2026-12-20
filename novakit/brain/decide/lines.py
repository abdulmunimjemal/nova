"""Is this sentence worth saying? While Nova does what was asked, its user wants results, not "shall I press play?" and not what
the screen looks like. The model on this Mac judges each such sentence; without it, the sentence is said."""
from __future__ import annotations

KEEP, LEAVE, SCREEN = "Gives a result, an answer or something the person needs to know", \
    "Asks for permission to do what the person already asked for", "Only describes what the screen looks like"
QUESTION = {"does": ("What does the assistant's sentence do?", [KEEP, LEAVE, SCREEN])}
SURE_P, WAIT_S = 0.5, 0.4


def unwanted(decider, request: str, sentence: str, on_screen: bool) -> str | None:
    """Why not to say it ("a permission question", "screen description"), or None: say it."""
    if decider is None or not request or not (on_screen or sentence.rstrip().endswith("?")):
        return None
    ask = decider.ask_choice(f'The person asked: "{request[-300:]}"\nThe assistant is about to say: "{sentence[:300]}"', QUESTION)
    got = ask.wait(WAIT_S) if ask is not None else None
    if not got:
        return None
    if got["does"][LEAVE] >= SURE_P:
        return "a permission question"
    return "screen description" if on_screen and got["does"][SCREEN] >= SURE_P else None
