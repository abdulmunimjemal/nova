#!/usr/bin/env python3
"""Can d1 do the simple things by itself, and leave the rest alone? (novakit/brain/decide/direct.py)

Two halves with different words and programs. TUNE chooses the wording and the limit; TEST is run once with them. Each line:
what was said | the program in front | the right answers (a step's words, "app:Name", "on:control", or no). The whole-sentence
requests of bench/streams (tune.json, test.json) are added: one item to press, or not a single step.

Run:  .venv/bin/python bench/direct_bench.py tune|test [--wrong]"""
import json
import statistics as st
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from novakit.brain.decide import direct, local, mlx_backend  # noqa: E402

APPS = {n: n for n in ("Calculator", "Calendar", "ChatGPT", "Discord", "Docker", "FaceTime", "Figma", "Finder", "Keynote", "Maps", "Messages",
        "Microsoft Excel", "Microsoft Word", "Music", "Notes", "Numbers", "Obsidian", "Pages", "Photo Booth", "Photos", "Preview", "Reminders",
        "Safari", "Slack", "Spotify", "System Settings", "Telegram", "TextEdit", "Visual Studio Code", "Warp", "WhatsApp", "Xcode", "Zoom")}
APPS |= {"Google Chrome, the web browser": "Google Chrome", "Mail, the mail app": "Mail"}
TUNE = """
scroll down | Safari | Scroll down;Scroll down a whole page
go a bit lower on this page | Google Chrome | Scroll down;Scroll down a whole page
hey can you go up a little | Notes | Scroll up;Scroll up a whole page
take me right to the end | Pages | Go to the very bottom
back to the start of the page please | Safari | Go to the very top
go back | Google Chrome | Go back to the previous page or screen
refresh it | Safari | Reload
open the browser | Finder | app:Google Chrome
open up Spotify | Mail | app:Spotify
could you bring up my notes | Safari | app:Notes;app:Obsidian
launch vs code | Finder | app:Visual Studio Code
I need the calculator | Pages | app:Calculator
switch over to Slack | Figma | app:Slack
open a new tab | Safari | New tab
shut this tab | Google Chrome | Close this tab or window
the next tab | Safari | Next tab
undo | Pages | Undo
oops, take that back | Keynote | Undo
copy this | Preview | Copy
paste it here | Notes | Paste
select it all | TextEdit | Select everything
save this | Microsoft Word | Save
make it full screen | QuickTime Player | Full screen on or off
zoom in | Maps | Zoom in
hit enter | Terminal | Press Return
pause the song | Spotify | Play or pause the music or video
skip this one | Music | Next song
a bit louder | Safari | Sound louder
turn the sound off | Zoom | Sound off or on again
it's too bright | Finder | Screen darker
write an email to Sam saying I'll be late | Mail | no
what's the capital of Peru | Safari | no
open Slack and tell the team I'm out today | Finder | no
find me a cheap flight to Rome | Google Chrome | no
summarise this page | Safari | no
how far is the airport from here | Maps | no
make a table of my expenses by month | Numbers | no
rename all these files by date | Finder | no
set a timer for ten minutes | Safari | no
could you grab me a coffee, Dana | Slack | no
yeah I told her the same thing yesterday | Zoom | no
scroll down until you see the pricing and tell me what it costs | Safari | no
close every tab about shoes | Google Chrome | no
play something by Adele | Spotify | no
type hello world | TextEdit | no
one minute from now, remind me that the oven is on | Finder | no
open Spotify at seven tomorrow morning | Safari | no
every hour, turn the sound off for five minutes | Zoom | no
when this download is done, open the Finder | Google Chrome | no
scroll down in ten seconds | Safari | no
tonight before bed, make the screen darker | Notes | no
now open the calculator | Mail | app:Calculator
"""
TEST = """
can you scroll down for me | Mail | Scroll down;Scroll down a whole page
keep going down | Reddit | Scroll down;Scroll down a whole page
move up the page | Preview | Scroll up;Scroll up a whole page
one full page down | Pages | Scroll down a whole page
jump to the top | Google Chrome | Go to the very top
all the way down to the bottom | Safari | Go to the very bottom
take me to the page I was on before | Safari | Go back to the previous page or screen
and forward again | Google Chrome | Go forward
reload the page please | Google Chrome | Reload
go open the browser | Mail | app:Google Chrome
open Chrome | Finder | app:Google Chrome
start Telegram | Notes | app:Telegram
can you pull up the calendar | Slack | app:Calendar
let me see my photos | Finder | app:Photos
I want to look at Figma | Google Chrome | app:Figma
get me into system settings | Safari | app:System Settings
open my mail | Notes | app:Mail
fire up WhatsApp | Pages | app:WhatsApp
open Excel | Finder | app:Microsoft Excel
new tab please | Google Chrome | New tab
close this window | Finder | Close this tab or window
go one tab back | Safari | Previous tab
get this window out of the way | Preview | Minimise the window
no, undo that last thing | Numbers | Undo
put it back, redo | Pages | Redo
grab a copy of the selected text | Safari | Copy
cut that out | Notes | Cut
drop it in here from the clipboard | Pages | Paste
highlight everything | Microsoft Word | Select everything
please save | Keynote | Save
I want to search inside this document | Preview | Open the find bar
the text is tiny, make it larger | Safari | Zoom in
zoom back out | Figma | Zoom out
press escape | Keynote | Press Escape
stop the video for a second | Safari | Play or pause the music or video
next track | Spotify | Next song
play the one before this | Music | Previous song
bring the volume up | Music | Sound louder
way too loud | Safari | Sound quieter
mute it | QuickTime Player | Sound off or on again
I can barely see the screen, brighten it | Notes | Screen brighter
reply to Omar that Friday works | Mail | no
who directed Parasite | Safari | no
open Notes and write down milk and eggs | Finder | no
book me a table for four tonight | Google Chrome | no
explain what this error means | Xcode | no
is it going to rain tomorrow | Finder | no
clean up the formatting in this report | Microsoft Word | no
compare these two laptops for me | Google Chrome | no
remind me to call the bank at three | Calendar | no
Lena, are you picking up the kids or am I | Safari | no
and then he just walked out of the room, can you believe it | Music | no
open the three biggest files and tell me what's in them | Finder | no
turn this list into a chart | Numbers | no
copy the address and send it to Maya | Safari | no
put on some quiet jazz | Music | no
write good morning everyone in the chat | Slack | no
what does this button do | Figma | no
organise my desktop by project | Finder | no
go through my unread mail and tell me what matters | Mail | no
in half an hour, tell me the laundry is ready | Finder | no
start Telegram every morning at nine | Notes | no
save this again in twenty minutes | Keynote | no
once the call is over, open my notes | Zoom | no
pause the music at midnight | Spotify | no
remind me about the parcel when I get home | Safari | no
open Slack again after lunch | Google Chrome | no
open Slack right now | Mail | app:Slack
save it one more time | Pages | Save
"""


# Cases of bench/streams where a step every app has does the same as the button named there, or does what no button there can.
# Written from the requests alone, before the test half was run.
SAME = {"tune": {"Print": (13, 102, 134), "Sound off or on again": (26,), "Zoom in": (58, 80, 98, 176), "Sound quieter": (104,), "Next song": (112,),
                 "Sound louder": (152,), "New window or document": (88,)},
        "test": {"Print": (13, 187), "Zoom in": (48, 62, 102, 206, 219, 236, 251, 278, 294, 308, 334, 348, 380, 398, 414), "Sound off or on again": (200,),
                 "Play or pause the music or video": (58, 160, 222, 254, 310, 430), "Screen darker": (168, 291, 427), "Sound quieter": (232,)}}


def cases(which):
    out = []
    for row in (TUNE if which == "tune" else TEST).strip().splitlines():
        said, app, right = (p.strip() for p in row.split("|"))
        out.append({"said": said, "app": app, "controls": [], "right": [r.strip() for r in right.split(";")], "from": "typed"})
    same = {i: step for step, ids in SAME[which].items() for i in ids}
    for i, c in enumerate(json.loads((HERE / "streams" / f"{which}.json").read_text())):
        real = [s for s in c["steps"] if not s["optional"]]
        if c["nova_state"] != "idle" or c["kind"] in ("reply", "change", "late", "context"):
            continue                                    # several right answers, or about what Nova was doing
        controls = [{"id": f"e{n}", "role": "AX" + x["kind"].title().replace(" ", ""), "title": f"'{x['text']}'", "enabled": True}
                    for n, x in enumerate(c["items"], 1)]
        one = len(real) == 1 and len(c["steps"]) == 1 and real[0]["do"].isdigit()
        out.append({"said": " ".join(c["words"]), "app": c["app"], "controls": controls, "from": c["kind"],
                    "right": [f"on:e{real[0]['do']}"] if one else ["no"]})
        out[-1]["right"] += [same[i]] if i in same else []
    return out


def named(do):
    if do is None:
        return "no"
    kind, what = do
    return f"on:{what}" if kind == "click" else f"app:{what[1]}" if what[0] == "open_app" else what[2]


def main():
    from novakit.brain.decide.d1 import D1
    which, d1 = sys.argv[1], D1(mlx_backend.local_model_path("LiquidAI/d1-2B-MLX-4bit"))
    rows, ms = [], []
    for c in cases(which):
        o = direct.options(c["said"], c["app"], c["controls"], APPS, local.prune, local.short_line)
        t = time.perf_counter()
        p = d1.choose(direct.situation(c["said"], c["app"]), direct.questions(o))
        ms.append((time.perf_counter() - t) * 1000)
        rows.append((c, o, p))
    for limit in ([0.0, 0.5, 1.0, 1.5, 2.0] if which == "tune" else [direct.SURE]):
        did = right = wrong = missed = 0
        bad = []
        for c, o, p in rows:
            got = named(direct.pick(p, o, limit)["do"])
            good = got in [r if r[:3] in ("on:", "app") or r == "no" else r[0].lower() + r[1:] for r in c["right"]]
            did += got != "no"
            right += good
            wrong += got != "no" and not good
            missed += got == "no" and not good
            if not good:
                bad.append(f"   {c['from']:9} {c['said'][:80]!r}: {got}, right {c['right']}")
        steps = sum(c["right"] != ["no"] for c, _, _ in rows)   # some of these may also go to the model
        print(f"limit {limit:4}: right {right}/{len(rows)}; did {did - wrong} of {steps} simple steps itself; wrong step {wrong}; left to the model {missed}")
    for kind in dict.fromkeys(c["from"] for c, _, _ in rows):
        own = [(c, o, p) for c, o, p in rows if c["from"] == kind]
        ok = sum(named(direct.pick(p, o)["do"]) in [r if r[:3] in ("on:", "app") or r == "no" else r[0].lower() + r[1:] for r in c["right"]] for c, o, p in own)
        print(f"   {kind}: {ok}/{len(own)}", end="")
    print(f"\n{st.median(ms):.0f} ms, slowest tenth {sorted(ms)[int(.9 * len(ms))]:.0f} ms")
    if "--wrong" in sys.argv:
        print("\n".join(bad))


if __name__ == "__main__":
    main()
