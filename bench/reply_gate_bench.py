"""Awake and without its name: does Nova know what is meant for it? The question of novakit/brain/decide/decide.py
(addressed_to_agent) on the real fast model, with invented sentences. Costs well under a cent.

  .venv/bin/python bench/reply_gate_bench.py [times]

20 Dec 2026, claude-haiku-5-5, each sentence three times: 33 of 75 wrong with the wording before, 6 of 75 with this one."""
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from novakit.brain.decide import decide, heard_gate  # noqa: E402
from novakit.brain.providers import get_client  # noqa: E402

CASES = [      # (Nova's last line, what was heard, for Nova)
    ("I could not find the invoice in your mail.", "It might be in the old account", True),
    ("I could not find the invoice in your mail.", "The sender is called Northwind I think", True),
    ("The song is playing.", "That's the live version", True),
    ("The song is playing.", "A little louder", True),
    ("I've filled in the form but the button does nothing.", "Usually you have to scroll down first", True),
    ("I've filled in the form but the button does nothing.", "It wants the phone number too", True),
    ("I've filled in the form but the button does nothing.", "Seriously? Again?", True),
    ("I'm looking for the file.", "It's in downloads", True),
    ("Your next meeting is at three with Maya.", "Oh I thought it was four", True),
    ("Your next meeting is at three with Maya.", "She will be late by the way", True),
    ("The song is playing.", "Alex, can you pass me the charger please", False),
    ("The song is playing.", "The minister said the talks would go on until Friday.", False),
    ("Your next meeting is at three with Maya.", "Hi Maya, yes I can hear you, go ahead.", False),
    ("I could not find the invoice in your mail.", "We are on our way, we will be there in twenty minutes, okay bye.", False),
    ("I've filled in the form but the button does nothing.", "Add a test for the empty list and rename the function to load rows", False),
    ("I'm looking for the file.", "In the gnome a ball and I sit in the alley.", False),
    ("I'm looking for the file.", "And that is why the Romans built their roads so straight.", False),
    ("The song is playing.", "Kids, shoes on, we are leaving.", False),
    ("I could not save the picture: the shortcut does nothing.", "So you are telling me you can't do it.", True),
    ("I could not save the picture: the shortcut does nothing.", "Maybe option S does it", True),
    ("My plan: open the recorder, then record the window.", "What are you waiting for?", True),
    ("My plan: open the recorder, then record the window.", "And pick the area after that", True),
    ("The page is open.", "It's on the other screen.", True),
    ("The page is open.", "So guys, the release moves to Thursday and Maya takes the tests.", False),
    ("The page is open.", "Breaking news tonight, the storm has reached the coast.", False),
]


def main(times: int) -> int:
    client = get_client("anthropic")
    decider = decide.FastDecider(lambda: client)

    def ask(case):
        nova = type("N", (), {"recent_said": [case[0]], "_said_at": 0.0})()
        return decide.probability(decider, decide.question("addressed_to_agent"), text=f"Nova last said: {case[0]}\nSam said: {case[1]}",
                                  timeout_s=8, log=print, state=heard_gate.state_for(nova, awake=True, user="Sam"))
    wrong = 0
    with ThreadPoolExecutor(6) as pool:
        for case, p in zip(CASES * times, pool.map(ask, CASES * times)):
            if p is None or (p >= 0.5) != case[2]:
                wrong += 1
                print(f"wrong: {case[1]}  p={p}, for Nova: {case[2]}")
    print(f"{wrong} wrong of {len(CASES) * times}")
    return wrong


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 1)
