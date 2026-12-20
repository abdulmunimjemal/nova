"""Turn bench: can the local model tell a finished sentence from a pause in the middle of one?

It runs Nova's own code (novakit/brain/decide/turn.py and local.py). Two mistakes are counted: cutting the user off (a pause
judged finished) and waiting too long (a finished sentence judged unfinished).

    .venv/bin/python bench/turn_bench.py [MODEL]

Measured 19 Dec 2026 with Qwen3-4B-4bit: see the end of the run; the limits in turn.py were chosen on the first set.
"""
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from novakit.brain.decide import local, turn  # noqa: E402
from novakit.settings import decider as decider_settings  # noqa: E402

FINISHED = [
    "open Safari", "what time is it", "what's the weather in Dubai tomorrow", "close this tab", "yes",
    "no thanks", "go ahead", "open Safari and check my email",
    "send Omar a message saying I'll be ten minutes late", "remind me to call mom at six",
    "how do I make pancakes", "turn the volume down a bit", "find the cheapest flight to Berlin on Friday",
    "thanks", "play some jazz", "can you read me the last email from Sara", "summarize this page",
    "add milk and eggs to my shopping list", "never mind", "what did I work on yesterday", "make it shorter",
    "the second one", "move the meeting with Lina to three thirty", "book a table for two at eight",
    "I think we should go with the blue one", "who won the match last night",
    "write a reply saying thanks and that I'll check it tonight", "let's do it",
    "open the budget file and add a row for internet", "how are you doing today",
    "my number is zero five five one two three four five six seven",
]
PAUSES = [
    "open Safari and", "what's the weather in", "send Omar a message saying", "remind me to", "um", "so",
    "I want you to", "can you", "find the cheapest flight to Berlin on", "open the", "add milk, eggs and",
    "okay so what I need is", "move the meeting with Lina to", "write a reply saying thanks and that",
    "because", "I was thinking maybe we could", "and then", "the thing is", "look for a hotel near the",
    "my number is zero five five", "first open the budget file, then", "let me think",
    "when the download finishes", "if it rains tomorrow", "tell Sara that the", "what I mean is",
    "I'd like to compare the", "how do I", "play something by", "so basically",
    "compare the prices of the iPhone and the",
]
# Never used to choose the limits.
NEW_FINISHED = [
    "lock the screen", "where is my charger", "skip this song", "that's fine", "I don't like it",
    "search for running shoes", "zoom in", "who is the president of Kenya", "text Huda that the food is ready",
    "yes but use the other account", "put it on the left", "is the server still running",
    "book the nine o'clock flight", "tell me a joke", "good morning", "the meeting is on Tuesday",
    "delete the last line", "explain this error to me", "forty two", "not yet",
    "start a new document and call it plans", "when is the next train", "change the title to summer trip",
    "it's broken again", "pause",
]
NEW_PAUSES = [
    "lock the", "where is my", "search for running shoes under", "text Huda that", "yes but use", "put it on",
    "is the", "book the nine o'clock flight and also", "tell me a joke about", "the meeting is on",
    "delete the last line and the", "start a new document and call it", "change the title to", "well you know",
    "I'd say", "it depends on whether", "call", "between five and", "my email is sam at", "let's see",
    "not the first one but", "before you do that", "give me a list of", "she said that",
    "and if it's raining then",
]


def main():
    model = sys.argv[1] if len(sys.argv) > 1 else decider_settings.DEFAULT_MODEL
    d = local.LocalDecider({"decider": {"mode": "off", "intent": "live", "intent_model": model}})
    d.warm()
    d.turn("Open Safari", timeout=120)
    for name, done, more in (("first set", FINISHED, PAUSES), ("new sentences", NEW_FINISHED, NEW_PAUSES)):
        ms, got = [], {}
        for s in done + more:
            t0 = time.perf_counter()
            got[s] = d.turn(s + ".", timeout=5)
            ms.append((time.perf_counter() - t0) * 1000)
        early = [s for s in done if got[s] >= turn.FINISHED_P]
        slow = [s for s in done if got[s] <= turn.GOING_ON_P]
        cut = [s for s in more if got[s] >= turn.FINISHED_P]
        waits = [s for s in more if got[s] <= turn.GOING_ON_P]
        print(f"{name}: finished ones end early {len(early)}/{len(done)}, wait too long {len(slow)} {slow}")
        print(f"  pauses cut off {len(cut)}/{len(more)} {cut}, given more time {len(waits)}/{len(more)}; "
              f"{statistics.median(ms):.0f} ms median, {max(ms):.0f} ms worst")


if __name__ == "__main__":
    main()
