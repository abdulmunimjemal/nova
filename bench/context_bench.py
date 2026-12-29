"""How well the decision model tells what context a request needs, asked as Nova asks it: road, past, look and see in one
pass (novakit/brain/decide/d1.py).
  past  the words refer to something from earlier conversations (the history is searched with the request), and look:
        which of their words to search for
  see   answering needs to see the screen now (a screenshot goes with the request, chat included)
The requests and labels were written before the first run. TUNE picks the wording; HELD is scored once with the wording
picked, and never used to change it.
    .venv/bin/python bench/context_bench.py past|see [--all-wordings] [--wording NAME] [--cut 0.5]
"""
import argparse
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from novakit.app.commands import look_words  # noqa: E402
from novakit.brain.decide import d1  # noqa: E402

PAST_TUNE = {
    "yes": [
        ("do you remember Maya", "Finder"), ("what did we decide about the trip", "Notes"),
        ("call the guy I told you about yesterday", "Finder"), ("what was that restaurant you found for me", "Safari"),
        ("did I already tell you about Alex's birthday", "Messages"), ("remind me what I said about the budget", "Numbers"),
        ("open the doc we worked on on Monday", "Finder"), ("how did that thing with the landlord end", "Mail"),
        ("send it to the same person as last time", "Mail"), ("is she the one I renamed in WhatsApp", "WhatsApp"),
        ("what was the name of the plumber again", "Finder"), ("you helped me with this before, do it the same way", "Microsoft Excel"),
        ("Little Bear on WhatsApp, do you know her", "Finder"), ("what did Sam say when we talked about the move", "Slack"),
        ("the movie I mentioned last week, what was it", "Safari"),
    ],
    "no": [
        ("what's the weather in Lisbon", "Safari"), ("open Slack", "Finder"), ("scroll down a bit", "Google Chrome"),
        ("thanks man", "Finder"), ("who wrote war and peace", "Notes"), ("set a timer for ten minutes", "Finder"),
        ("draft an email to Sara saying I'll be late", "Mail"), ("what's on my screen", "Figma"),
        ("make this bold", "Pages"), ("how far away is the moon", "Finder"), ("I'm a bit tired today", "Finder"),
        ("play something relaxing", "Music"), ("read me my newest emails", "Mail"), ("close this tab", "Google Chrome"),
        ("what time is it in Tokyo", "Finder"),
    ],
}
PAST_HELD = {
    "yes": [
        ("what was the password manager you suggested", "Finder"), ("do you still know who Omar is", "Finder"),
        ("go back to what we were doing yesterday", "Finder"), ("that shop we looked at, is it open now", "Safari"),
        ("what did I ask you to remember about my mom", "Finder"), ("message the friend I told you about", "Messages"),
        ("which hotel did we pick in the end", "Safari"), ("the song from the other night, play it again", "Music"),
        ("the contact you saved for me earlier, call her", "WhatsApp"), ("what did you find out about the visa last time", "Finder"),
        ("have we talked about Priya before", "Finder"), ("how did my presentation go, I told you about it", "Keynote"),
    ],
    "no": [
        ("open youtube.com", "Finder"), ("add buy milk to my to-do list", "Reminders"), ("tell me a short joke", "Finder"),
        ("how much is fifty dollars in euros", "Finder"), ("summarize this page", "Google Chrome"), ("mute my mic", "zoom.us"),
        ("what's on my calendar tomorrow", "Calendar"), ("find a ramen place near me", "Safari"), ("undo that", "Numbers"),
        ("any advice for staying focused", "Finder"), ("turn the volume up", "Music"), ("go to sleep", "Finder"),
    ],
}
WANT = {   # for each past request, words the search must look for (one of them among the picks)
    "do you remember Maya": "maya", "what did we decide about the trip": "trip", "call the guy I told you about yesterday": "guy",
    "what was that restaurant you found for me": "restaurant", "did I already tell you about Alex's birthday": "alex",
    "remind me what I said about the budget": "budget", "open the doc we worked on on Monday": "doc",
    "how did that thing with the landlord end": "landlord", "send it to the same person as last time": "person",
    "is she the one I renamed in WhatsApp": "renamed", "what was the name of the plumber again": "plumber",
    "you helped me with this before, do it the same way": "helped", "Little Bear on WhatsApp, do you know her": "little bear",
    "what did Sam say when we talked about the move": "move", "the movie I mentioned last week, what was it": "movie",
    "what was the password manager you suggested": "password manager", "do you still know who Omar is": "omar",
    "go back to what we were doing yesterday": "yesterday", "that shop we looked at, is it open now": "shop",
    "what did I ask you to remember about my mom": "mom", "message the friend I told you about": "friend",
    "which hotel did we pick in the end": "hotel", "the song from the other night, play it again": "song",
    "the contact you saved for me earlier, call her": "contact", "what did you find out about the visa last time": "visa",
    "have we talked about Priya before": "priya", "how did my presentation go, I told you about it": "presentation",
}

# see: talk about what is on the screen, chit chat included, against talk and requests that need no look at it (doing a
# step is the step model's work, with the app's text view, so a plain step is "no" here)
SEE_TUNE = {
    "yes": [
        ("haha look at this", "Safari"), ("what do you think of this design", "Figma"), ("is this a good deal", "Google Chrome"),
        ("who is this actor", "QuickTime Player"), ("what does this error mean", "Terminal"),
        ("does this email sound rude to you", "Mail"), ("which of these two should I buy", "Safari"),
        ("can you believe what he just wrote", "Slack"), ("is my chart readable", "Numbers"), ("what is this thing", "Photos"),
        ("wow, that's a weird photo, right", "Safari"), ("does this outfit look okay", "Photos"),
        ("what's going on in this video", "Google Chrome"), ("is this code right", "Visual Studio Code"),
        ("translate this for me", "Safari"),
    ],
    "no": [
        ("how are you today", "Finder"), ("tell me a joke", "Safari"), ("what's the weather in Lisbon", "Finder"),
        ("open Slack", "Finder"), ("set a timer for ten minutes", "Figma"), ("who wrote war and peace", "Notes"),
        ("thanks man", "Google Chrome"), ("remind me to call mom at six", "Mail"), ("play some jazz", "Music"),
        ("what time is it in Tokyo", "Finder"), ("I'm a bit tired today", "Slack"), ("do you remember Maya", "Finder"),
        ("go to sleep", "Safari"), ("how far away is the moon", "Photos"), ("read me my newest emails", "Mail"),
    ],
}
SEE_HELD = {
    "yes": [
        ("is that a scam", "Mail"), ("what's this chart telling me", "Numbers"), ("how do I fix this", "Terminal"),
        ("lol what is she wearing", "Safari"), ("do you like this logo", "Figma"), ("is this the right form", "Google Chrome"),
        ("what's the total here", "Numbers"), ("what is he talking about", "zoom.us"), ("does this look professional", "Pages"),
        ("which one is cheaper", "Safari"), ("explain this to me", "Preview"), ("who's that in the picture", "Photos"),
    ],
    "no": [
        ("good morning", "Finder"), ("what should I cook tonight", "Safari"), ("add milk to my shopping list", "Reminders"),
        ("how much is fifty dollars in euros", "Finder"), ("any advice for staying focused", "Slack"), ("mute my mic", "zoom.us"),
        ("what's on my calendar tomorrow", "Calendar"), ("you're pretty good at this", "Finder"), ("turn the volume up", "Music"),
        ("tell me about the Roman empire", "Safari"), ("I finally finished the release", "Terminal"), ("call my brother", "Finder"),
    ],
}

WORDINGS = {
    "past": {
        "earlier": ("Does it need something from earlier conversations?", [
            "Yes: it is about someone or something from before that the words do not explain",
            "No: the words, the screen or general knowledge are enough"]),
        "remember": ("Must the assistant remember something from before to do it?", [
            "Yes, something from an earlier conversation", "No, nothing from before"]),
        "refers": d1.PAST,
    },
    "see": {
        "look": ("To answer, must the assistant look at what is on the screen right now?", [
            "Yes, the answer depends on what is on the screen", "No, the words are enough"]),
        "about": ("Is the person talking about something they are looking at?", [
            "Yes, about something on the screen in front of them", "No, about nothing on the screen"]),
        "this": d1.SEE,
    },
}
SETS = {"past": (PAST_TUNE, PAST_HELD, "refers"), "see": (SEE_TUNE, SEE_HELD, "this")}
ASKED = ("road", "past", "look", "see")
CUT = 0.5


def run(model, question, wording, cases):
    """Asked as Nova asks it: every question in one pass (d1.answer_many)."""
    setattr(d1, question.upper(), WORDINGS[question][wording])
    right, ms, wrong, looked = {"yes": 0, "no": 0}, [], [], 0
    for label, rows in cases.items():
        for text, app in rows:
            model.answer_many(ASKED, text, app)                   # warm, as Nova asks it early
            t0 = time.perf_counter()
            got = model.answer_many(ASKED, text, app)
            ms.append((time.perf_counter() - t0) * 1000)
            p = got[question]["yes"]
            ok = (p >= CUT) == (label == "yes")
            right[label] += ok
            if not ok:
                wrong.append(f"{label} {p:.2f} {text}")
            if question == "past" and label == "yes":
                picks = look_words(sorted(got.get("look", {}), key=lambda g: -got["look"][g]))
                hit = any(WANT[text] in g.lower() or g.lower() in WANT[text] for g in picks)
                looked += hit
                if not hit:
                    wrong.append(f"look {picks} for {WANT[text]!r}: {text}")
    n = {k: len(v) for k, v in cases.items()}
    words = f", words right {looked}/{n['yes']}" if question == "past" else ""
    return f"{question} yes {right['yes']}/{n['yes']}, no {right['no']}/{n['no']}{words}, median {statistics.median(ms):.0f} ms", wrong


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("question", choices=sorted(SETS))
    ap.add_argument("--all-wordings", action="store_true")
    ap.add_argument("--wording")
    ap.add_argument("--cut", type=float, default=0.5)
    a = ap.parse_args()
    CUT = a.cut
    tune, held, chosen = SETS[a.question]
    from novakit.brain.decide import mlx_backend
    m = d1.D1(mlx_backend.local_model_path(d1.REPO))
    for w in (WORDINGS[a.question] if a.all_wordings else [a.wording or chosen]):
        line, wrong = run(m, a.question, w, tune)
        print(f"TUNE {w}: {line}")
        for x in wrong:
            print("    wrong:", x)
    if not a.all_wordings:
        line, wrong = run(m, a.question, a.wording or chosen, held)
        print(f"HELD {a.wording or chosen}: {line}")
        for x in wrong:
            print("    wrong:", x)
