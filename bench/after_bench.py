#!/usr/bin/env python3
"""Does d1 notice from the next words that a step it did was not what the person wanted? (novakit/brain/decide/handover.py)

Each line: the words before | what Nova did | the next words | wrong or fine. TUNE chooses the wording and the limit, TEST is run
once with them. "Fine" holds the hard ones: the same step asked for again, the next thing, talk, and moods about something else.

Run:  .venv/bin/python bench/after_bench.py tune|test [--wrong]"""
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from novakit.brain.decide import handover, mlx_backend  # noqa: E402

TUNE = """
make it bigger | Menu: View > Zoom In | no, I meant the text, not the page | wrong
make it bigger | Menu: View > Zoom In | a little more | fine
go down | Scroll down | go down | fine
go down | Scroll down | and a bit more | fine
open the chart | On the screen: Button 'Chart Design' | that's not it | wrong
open the chart | On the screen: Button 'Chart Design' | what are you doing | wrong
open my notes | Open the app Notes | I said Obsidian | wrong
open my notes | Open the app Notes | write down that the rent is due | fine
save it | Save | ugh, not that file | wrong
save it | Save | great, thanks | fine
close this | Close this tab or window | why did you close everything | wrong
close this | Close this tab or window | now open the calendar | fine
mute it | Sound off or on again | undo that | wrong
bold | Menu: Format > Font > Bold | put it back how it was | wrong
bold | Menu: Format > Font > Bold | now centre it | fine
next one | Next song | skip this one too | fine
next one | Next song | no the next tab, not the next song | wrong
show the sidebar | Menu: View > Show Sidebar | come on, I asked for the sidebar | wrong
show the sidebar | Menu: View > Show Sidebar | what's the weather tomorrow | fine
make a new sheet | Menu: Insert > Sheet | you never listen | wrong
make a new sheet | Menu: Insert > Sheet | name it December | fine
zoom out | Zoom out | Dana, did you call the plumber | fine
zoom out | Zoom out | it's still too big, zoom out again | fine
back | Go back to the previous page or screen | not back, I wanted the start of the page | wrong
back | Go back to the previous page or screen | okay and reload it | fine
split the clip | Menu: Timeline > Split Clip | wrong place, that's the wrong spot | wrong
split the clip | Menu: Timeline > Split Clip | delete the second half | fine
print this | Print | stop, I didn't ask you to print | wrong
print this | Print | two copies | fine
brighter | Screen brighter | brighter | fine
filter by city | Menu: Data > Filter | no no no | wrong
filter by city | Menu: Data > Filter | only show Dubai | fine
turn it up | Sound louder | this traffic is driving me mad | fine
turn it up | Sound louder | perfect | fine
copy this | Copy | paste it in the mail | fine
copy this | Copy | you copied the wrong thing | wrong
"""
TEST = """
make the title stand out | Menu: Format > Font > Bold | that's the wrong line | wrong
make the title stand out | Menu: Format > Font > Bold | and make it red | fine
make the title stand out | Menu: Format > Font > Bold | nice | fine
lower | Sound quieter | I was talking about the page, not the volume | wrong
lower | Sound quieter | lower | fine
lower | Sound quieter | one more time | fine
open the report | On the screen: Link 'Report a problem' | seriously? | wrong
open the report | On the screen: Link 'Report a problem' | no, the sales report | wrong
open the report | On the screen: Link 'Sales report' | read me the first line | fine
get rid of this window | Minimise the window | I wanted it closed | wrong
get rid of this window | Minimise the window | bring up Slack now | fine
open chat | Open the app Messages | wrong app | wrong
open chat | Open the app Messages | tell Maya I'm on my way | fine
freeze the top row | Menu: Window > Freeze Panes | that did nothing | wrong
freeze the top row | Menu: Window > Freeze Panes | sort by price | fine
freeze the top row | Menu: Window > Freeze Panes | take that off again | wrong
play | Play or pause the music or video | why is it paused, I said play | wrong
play | Play or pause the music or video | full screen please | fine
find it | Open the find bar | invoice | fine
find it | Open the find bar | forget it, I'll do it myself | wrong
new one | New tab | not a tab, a new document | wrong
new one | New tab | go to the news | fine
redo | Redo | redo | fine
cut here | Cut | oh my god, no | wrong
cut here | Cut | my back hurts today | fine
top | Go to the very top | who wrote this article | fine
top | Go to the very top | you did it wrong again | wrong
add a column | Menu: Insert > Columns | it's on the wrong side, I need it on the left | wrong
add a column | Menu: Insert > Columns | another one | fine
add a column | Menu: Insert > Columns | call it total | fine
darker | Screen darker | yeah that's better | fine
darker | Screen darker | I meant dark mode | wrong
undo | Undo | and once more | fine
undo | Undo | you undid too much, bring it back | wrong
hide this | Menu: View > Hide Toolbar | where did my toolbar go, I meant the app | wrong
hide this | Menu: View > Hide Toolbar | okay, what's next on my calendar | fine
"""


def cases(which):
    for row in (TUNE if which == "tune" else TEST).strip().splitlines():
        yield [p.strip() for p in row.split("|")]


def main():
    from novakit.brain.decide.d1 import D1
    which, d1 = sys.argv[1], D1(mlx_backend.local_model_path("LiquidAI/d1-2B-MLX-4bit"))
    rows, ms = [], []
    for asked, did, then, right in cases(which):
        t = time.perf_counter()
        p = handover.wrong(d1.choose(handover.situation(asked, did, then), handover.QUESTIONS))
        ms.append((time.perf_counter() - t) * 1000)
        rows.append((p, right, asked, did, then))
    for limit in (0.3, 0.4, 0.5, 0.6, 0.7, 0.8) if which == "tune" else (handover.WRONG_P,):
        caught = sum(p >= limit and r == "wrong" for p, r, *_ in rows)
        false = sum(p >= limit and r == "fine" for p, r, *_ in rows)
        n = sum(r == "wrong" for _, r, *_ in rows)
        print(f"limit {limit}: noticed {caught} of {n} wrong ones; took {false} of {len(rows) - n} fine ones for wrong")
    print(f"{sorted(ms)[len(ms) // 2]:.0f} ms")
    if "--wrong" in sys.argv:
        for p, right, *rest in sorted(rows):
            print(f"  {p:.2f} {right:5} {' | '.join(rest)}")


if __name__ == "__main__":
    main()
