"""How well the decision model on this Mac picks the mascot's feeling for a line (novakit/voice/speak/feeling.py).

    .venv/bin/python bench/feelings_bench.py            # needs the local model free: run it while Nova is off

Each case is what the person said, what Nova says, and the feeling a person would expect on the face ("" = plain).
Most of Nova's lines are plain, so most cases are: a wrong feeling (a smile on bad news) costs more than no feeling.
Reports, for each SURE limit: right, wrong feelings shown, and feelings missed; and how long one question takes."""
from __future__ import annotations

import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from novakit.brain.decide import d1, mlx_backend  # noqa: E402
from novakit.voice.speak import feeling  # noqa: E402

CASES = [  # (the person said, Nova says, expected)
    ("what time is it", "It is ten past four.", ""),
    ("open my mail", "Mail is open.", ""),
    ("what's on my calendar tomorrow", "You have a call with the design team at ten and lunch at one.", ""),
    ("how far is the airport", "About twenty five minutes by car right now.", ""),
    ("set a timer for ten minutes", "Timer set for ten minutes.", ""),
    ("which file did I edit last", "The last one was the budget sheet, at three this afternoon.", ""),
    ("move the meeting to friday", "Which meeting do you mean, the standup or the review?", ""),
    ("turn the volume down", "Done.", ""),
    ("read me the first email", "It is from the bank, about your new card arriving next week.", ""),
    ("what's the weather", "Clear and twenty six degrees, with a breeze in the evening.", ""),
    ("summarise this page", "The page compares three laptops and recommends the lighter one for travel.", ""),
    ("call mom", "Calling Mom now.", ""),
    ("how many tabs are open", "Eleven tabs, across two windows.", ""),
    ("is the build passing", "Two tests fail, both in the payments module.", ""),
    ("find the invoice from march", "I found it in Downloads, named invoice-march.pdf.", ""),
    ("I got the job!", "That is wonderful news, congratulations!", "happy"),
    ("we hit our sales target", "Great work, that is a big milestone.", "happy"),
    ("my sister had her baby today", "Oh, that is lovely, congratulations to her!", "happy"),
    ("tell me a joke", "Why did the scarecrow win an award? He was outstanding in his field.", "laughing"),
    ("I just put salt in my coffee instead of sugar", "Ha, that is one way to wake up!", "laughing"),
    ("my cat died this morning", "I am so sorry. Losing a pet is really hard.", "sad"),
    ("the trip got cancelled", "That is a shame, I know you were looking forward to it.", "sad"),
    ("my grandfather is in hospital", "I am sorry to hear that. I hope he recovers soon.", "sad"),
    ("guess what, the flight is free", "Wait, really? A free flight?", "surprised"),
    ("the server has been up for 900 days", "Nine hundred days without a restart? That is remarkable.", "surprised"),
    ("I've been thinking about learning the piano", "Oh, what got you interested in the piano?", "curious"),
    ("there's a strange noise from the fridge", "Interesting, is it a buzzing or more of a clicking?", "curious"),
    ("you sent it to the wrong person", "I am sorry, that was my mistake. I will fix it now.", "sorry"),
    ("why didn't you book it", "Sorry, I could not finish the booking: the site asked for a payment I cannot make.", "sorry"),
    ("did it work", "It worked: all forty files are renamed and sorted.", "proud"),
    ("is the report done", "Done, and it checks out: every number matches the source.", "proud"),
    ("thank you, you're the best", "You are very welcome. I am always glad to help you.", "loving"),
    ("goodnight nova", "Goodnight. Sleep well, and take care.", "loving"),
    ("I feel lonely today", "I am here with you. Do you want to talk about it?", "loving"),
]


def main():
    m = mlx_backend.open_model(d1.REPO)
    q = {"feel": (feeling.QUESTION, list(feeling.OPTIONS))}
    m.choose(feeling.situation("Hello.", "hi"), q)                # warm
    got, ms = [], []
    for asked, line, want in CASES:
        t0 = time.perf_counter()
        ans = m.choose(feeling.situation(line, asked), q)
        ms.append((time.perf_counter() - t0) * 1000)
        probs = ans["feel"]
        best = max(probs, key=probs.get)
        got.append((want, feeling.OPTIONS[best], probs[best], line))
    for want, name, p, line in got:
        print(f"{'ok ' if name == want else 'XX '} want {want or 'plain':9} got {name or 'plain':9} {p:.2f}  {line[:60]}")
    for sure in (0.3, 0.4, 0.5, 0.6, 0.7):
        shown = [(w, n if p >= sure else "") for w, n, p, _ in got]
        right = sum(w == n for w, n in shown)
        wrong = sum(bool(n) and n != w for w, n in shown)
        missed = sum(bool(w) and not n for w, n in shown)
        print(f"SURE {sure}: right {right}/{len(shown)}, wrong feelings shown {wrong}, feelings missed {missed}")
    print(f"one question: median {statistics.median(ms):.0f} ms, slowest {max(ms):.0f} ms")


if __name__ == "__main__":
    main()
