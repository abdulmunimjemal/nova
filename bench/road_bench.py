"""How well a decision model tells hard requests from ordinary and quick ones (novakit/brain/decide/road.py).

The requests and their labels were written before the first run and are never used to change the prompt. Every
request is asked twice; the second answer is scored and timed. One model at a time, at most 4 GB.

    .venv/bin/python bench/road_bench.py [--model REPO] [--wrong]

19 Dec 2026, Qwen3 4B, first and only run: 38 of 62 right; hard found 20/20, right when said 20/28; normal found
16/22; quick found 2/20; median 48 ms, p90 51 ms.
"""
import argparse
import json
import os
import statistics
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from novakit.brain.decide import local, road  # noqa: E402
from novakit.settings import decider as decider_settings  # noqa: E402

CASES = {
    "quick": [
        ("close this tab", "Google Chrome"), ("make that bold", "Pages"), ("scroll to the bottom", "Safari"),
        ("next slide please", "Keynote"), ("undo that", "Numbers"), ("go back a page", "Safari"),
        ("click on settings", "Slack"), ("select all of it", "Notes"), ("zoom in a little", "Preview"),
        ("press enter", "Terminal"), ("switch to the second tab", "Google Chrome"), ("archive this one", "Mail"),
        ("turn my camera off", "zoom.us"), ("add a new row above", "Microsoft Excel"), ("show the sidebar", "Finder"),
        ("mute him", "Discord"), ("full screen", "QuickTime Player"), ("copy that", "Messages"),
        ("skip this song", "Spotify"), ("save it", "Microsoft Word"),
    ],
    "normal": [
        ("what's on my calendar tomorrow", "Finder"), ("open the report I worked on yesterday", "Finder"),
        ("tell Sam I'll be ten minutes late", "Messages"), ("who won the game last night", "Safari"),
        ("read me my newest emails", "Mail"), ("find a good ramen place near me", "Google Chrome"),
        ("remind me to call the dentist at four", "Calendar"), ("what does this button do", "Figma"),
        ("play something relaxing", "Music"), ("how do you say good morning in Japanese", "Notes"),
        ("look up the opening hours of the library", "Safari"), ("where did I save the invoice from March", "Finder"),
        ("summarize this page in two sentences", "Google Chrome"), ("I'm a bit tired today", "Finder"),
        ("book the meeting room for ten tomorrow", "Calendar"), ("put my passport photo on the desktop", "Photos"),
        ("what's the weather going to be like this weekend", "Weather"), ("write back that Friday works for me", "Mail"),
        ("download the latest statement from my bank", "Safari"), ("how much is fifty dollars in euros", "Finder"),
        ("tell me a short joke", "Music"), ("did anyone message me while I was out", "Slack"),
    ],
    "hard": [
        ("build me a budget for next year from these bank statements", "Microsoft Excel"),
        ("why does this formula give the wrong total", "Microsoft Excel"),
        ("make a pivot of sales by region and tell me what stands out", "Microsoft Excel"),
        ("work out whether we should lease or buy the van", "Numbers"),
        ("plan a two week trip to Japan with the kids for under five thousand", "Notes"),
        ("figure out why the tests started failing after the last merge", "Terminal"),
        ("compare these three contracts and tell me which one is riskiest", "Preview"),
        ("fit these twelve meetings into next week without any clashes", "Calendar"),
        ("write the cover letter for this job, based on my CV", "Pages"),
        ("match the invoices against the payments and list what's missing", "Numbers"),
        ("write a script that renames these files by the date inside them", "Terminal"),
        ("turn these interview notes into a proper report with recommendations", "Microsoft Word"),
        ("solve this puzzle", "Google Chrome"), ("win this game", "Chess"),
        ("what's the cheapest way to pay off these three loans", "Numbers"),
        ("fill in the tax return from the papers in this folder", "Safari"),
        ("redesign this slide so the argument is clear", "Keynote"),
        ("how should I answer this complaint so we don't lose the customer", "Mail"),
        ("clean up this data, there are duplicates and mixed date formats", "Microsoft Excel"),
        ("forecast the next six months from this table", "Numbers"),
    ],
}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=decider_settings.DEFAULT_MODEL)
    ap.add_argument("--wrong", action="store_true")
    ap.add_argument("--cases", help="another labelled set, as JSON like CASES")
    a = ap.parse_args(argv)
    import mlx.core as mx
    mx.set_memory_limit(4 * 1024 ** 3)
    cases = json.load(open(a.cases)) if a.cases else CASES
    rows = [(want, text, app) for want, items in cases.items() for text, app in items]
    d = local.LocalDecider({"decider": {"mode": "off", "intent": "live", "intent_model": a.model}},
                           log_path=os.path.join(tempfile.mkdtemp(prefix="road-"), "shadow.jsonl"))
    got = []
    for i, (want, text, app) in enumerate(rows * 2):
        ask = d.ask_road(text, app)
        r = ask.wait(600 if i == 0 else 30) if ask else None
        if r is None:
            print(json.dumps({"model": a.model, "error": d.status}))
            return 1
        if i >= len(rows):
            got.append((want, r["road"], r["p"], r["ms"], text))
    ms = sorted(g[3] for g in got)

    def rate(n, of):
        return f"{n}/{of}" + (f" ({n / of:.0%})" if of else "")
    out = {"model": a.model, "all_right": rate(sum(w == g for w, g, *_ in got), len(got))}
    for name in road.ROADS:
        out[name] = {"found": rate(sum(w == g == name for w, g, *_ in got), sum(w == name for w, *_ in got)),
                     "right_when_said": rate(sum(w == g == name for w, g, *_ in got), sum(g == name for _, g, *_ in got))}
    out["hard_taken_for_quick"] = sum(w == "hard" and g == "quick" for w, g, *_ in got)
    out["ms"] = {"median": round(statistics.median(ms), 1), "p90": ms[int(0.9 * (len(ms) - 1))]}
    print(json.dumps(out, indent=1))
    if a.wrong:
        for w, g, p, _, t in got:
            if w != g:
                print(f"  {w} -> {g} {p:.2f}  {t}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
