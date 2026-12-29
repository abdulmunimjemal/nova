"""One small step, decided on this Mac: the decision model picks it from what is on the screen, what every Mac app can do
and the apps that are installed, or says it is more than that and leaves it to the bigger model.

There are no phrases here, only what can be done. The model reads the request and picks; anything it is not sure of, anything
that needs words written, and anything with more than one step goes to the model. What it picks runs through the same safety
check as everything else (commands.py). bench/direct_bench.py measures it, and the limits below come from its tuning half."""
from __future__ import annotations

import math
import os
import time

from novakit.hands import appnames

CONTROLS, APPS, COMMANDS, LEARNED = 30, 10, 12, 6     # of each, at most, put before the model: the best word matches
MORE = "None of these, or more than one step, or words to write: the bigger model takes it"
ANSWER = "Only an answer in words"
NOTHING = "Nothing: it is not a request"
ASK = "Which one step does all of what the person asked?"
TALK_P = 0.55                 # from here it is only talk: no request was above 0.48, most talk is (bench/orders, 19 Dec 2026)
# Small questions read in the same pass: they catch a request with more to it, talk meant for somebody else, and what is for later.
BESIDE = {"count": ("How many separate things does the person ask for?", ("One thing", "Two or more things", "Nothing")),
          "who": ("Who is the person talking to?", ("The computer", "Somebody else, or themselves")),
          "when": ("When is it to be done?", ("Now", "Later, again and again, or once something has happened")),
          "how": ("Does the person want Nova to do it for them, or to be shown where it is or how to do it themselves?",
                  ("Do it for them", "Show them where or how"))}
SHOW_P = 0.5                  # from here they want to be shown, not have it done (d1-2B, 24 requests 28 Dec 2026: 23 right)
SHOW_SHARE = 0.4              # the control shown must hold this share of the steps the model leans to
LATER_P = 0.4                 # from here it is not for now, so no step is done (wrong steps 6 to 2 of 172, test 12 to 7 of 349)
# How much each sign counts towards doing the step here: a step at all, this step among the steps, one thing, said to Nova.
# Fitted on the tuning half of bench/direct_bench.py for d1-2B, 19 Dec 2026; another model needs its own.
# SURE is higher than without an app's own menu commands (0.5): more to choose from, more that looks nearly right.
WEIGHTS, START, SURE = {"act": 1.30, "this": 1.04, "count": 1.19, "who": 0.76}, -10.31, 1.0
NEAR, NEAR_P = 8, 0.005        # commands told to the bigger model at most, and how likely each must be at least
EVERYWHERE = {                   # what any Mac app can do: the words the model reads -> what runs (commands.run_instant)
    "Scroll down": ("scroll", ("down", 3)), "Scroll up": ("scroll", ("up", 3)),
    "Scroll down a whole page": ("scroll_page", 1.0), "Scroll up a whole page": ("scroll_page", -1.0),
    "Go to the very top": ("key", "cmd+up"), "Go to the very bottom": ("key", "cmd+down"),
    "Go back to the previous page or screen": ("key", "cmd+["), "Go forward": ("key", "cmd+]"), "Reload": ("key", "cmd+r"),
    "Next tab": ("key", "ctrl+tab"), "Previous tab": ("key", "ctrl+shift+tab"), "New tab": ("key", "cmd+t"),
    "Close this tab or window": ("key", "cmd+w"), "New window or document": ("key", "cmd+n"), "Minimise the window": ("key", "cmd+m"),
    "Full screen on or off": ("key", "ctrl+cmd+f"), "Zoom in": ("key", "cmd+="), "Zoom out": ("key", "cmd+-"),
    "Undo": ("key", "cmd+z"), "Redo": ("key", "cmd+shift+z"), "Copy": ("key", "cmd+c"), "Paste": ("key", "cmd+v"),
    "Cut": ("key", "cmd+x"), "Select everything": ("key", "cmd+a"), "Save": ("key", "cmd+s"), "Print": ("key", "cmd+p"),
    "Open the find bar": ("key", "cmd+f"), "Press Return": ("key", "return"), "Press Escape": ("key", "escape"),
    "Play or pause the music or video": ("media", "play"), "Next song": ("media", "next"), "Previous song": ("media", "previous"),
    "Sound louder": ("media", "vol_up"), "Sound quieter": ("media", "vol_down"), "Sound off or on again": ("media", "mute"),
    "Screen brighter": ("media", "bright_up"), "Screen darker": ("media", "bright_down"),
}
_apps: dict = {}


def apps(handlers=True) -> dict[str, str]:
    """What to call each installed app -> its name. The ones macOS opens links and mail with say so. Read once a minute."""
    if _apps and time.monotonic() - _apps["at"] < 60:
        return _apps["names"]
    names = {}
    for d in appnames.app_directories():
        try:
            names.update({f[:-4]: f[:-4] for f in os.listdir(d) if f.endswith(".app")})
        except OSError:
            pass
    if handlers:
        try:
            from AppKit import NSWorkspace
            from Foundation import NSURL
            for link, what in (("https://example.com", "the web browser"), ("mailto:a@example.com", "the mail app")):
                url = NSWorkspace.sharedWorkspace().URLForApplicationToOpenURL_(NSURL.URLWithString_(link))
                name = os.path.basename(str(url.path()))[:-4] if url else ""
                if name in names:
                    names = {k: v for k, v in names.items() if v != name} | {f"{name}, {what}": name}
        except Exception:
            pass
    _apps.update(at=time.monotonic(), names=names)
    return names


def same_keys(keys) -> frozenset:
    """A key combination as a set, so "Alt+Cmd+S" and "cmd+option+s" are the same keys."""
    return frozenset(str(keys or "").lower().replace("alt", "option").replace(" ", "").split("+"))


def options(text: str, app: str, controls: list[dict], installed: dict[str, str], prune, line, commands=(),
            learned=()) -> dict[str, tuple]:
    """{the words the model reads: ("step", an instant command) | ("click", id) | ("menu", path) | ("learned", recipe) |
    ("no", why)}. controls: {"id", "role", "title"} in reading order; commands: what the app's own menus offer
    (axmenu.menu_commands); learned: tasks that worked before (recipes.py); prune and line come from local.py. The app in front is
    open already, so it is not offered."""
    out: dict[str, tuple] = {}
    for c in prune(text, [{"id": r["id"], "title": f"'{r['request']}'", "role": "", "r": r} for r in learned], LEARNED):
        out["Do again what worked before: " + c["r"]["request"]] = ("learned", c["r"])
    usable = [c for c in commands if c["enabled"] and not any(">" in p for p in c["path"])]
    own = prune(text, [{"id": i, "title": f"'{' '.join(c['path'])}'", "role": "", "c": c} for i, c in enumerate(usable)], COMMANDS)
    out.update({"Menu: " + " > ".join(c["c"]["path"]): ("menu", c["c"]["path"]) for c in own})
    taken = {same_keys(c["c"]["keys"]) for c in own if c["c"]["keys"]}      # the app's own name for a step replaces ours
    for c in prune(text, [c for c in controls if c.get("enabled") is not False and str(c.get("title") or "").strip("' ")], CONTROLS):
        out.setdefault("On the screen: " + line(c), ("click", c["id"]))
    for c in prune(text, [{"id": name, "title": f"'{shown}'", "role": "", "shown": shown} for shown, name in installed.items() if name != app], APPS):
        out["Open the app " + c["shown"]] = ("step", ("open_app", c["id"], f"opened {c['id']}"))
    out.update({k: ("step", (*v, k[0].lower() + k[1:])) for k, v in EVERYWHERE.items()
                if not (v[0] == "key" and same_keys(v[1]) in taken)})
    return out | {ANSWER: ("no", "answer"), NOTHING: ("no", "nothing"), MORE: ("no", "model")}


def situation(text: str, app: str, last_said: str = "") -> str:
    return f"Program in front: {app or 'none'}\n" + (f'Nova last said: "{last_said}"\n' if last_said else "") + f'The person said: "{text}"'


def questions(opts: dict) -> dict[str, tuple]:
    return {"do": (ASK, list(opts)), **BESIDE}


def near(do: dict[str, float], opts: dict[str, tuple], commands=()) -> list[str]:
    """The app's own commands that fit the request best, best first, with their keys: for the bigger model when it takes over."""
    keys = {tuple(c["path"]): c["keys"] for c in commands}
    menu = sorted((k for k in opts if opts[k][0] == "menu" and do[k] >= NEAR_P), key=do.get, reverse=True)[:NEAR]
    return [" > ".join(path) + (f" ({keys[tuple(path)]})" if keys.get(tuple(path)) else "") for path in (opts[k][1] for k in menu)]


def pick(answers: dict[str, dict[str, float]], opts: dict[str, tuple], limit: float = SURE, lean=None) -> dict:
    """{"do": one of options() or None, "best": the step it had in mind either way, "what": that step in words, "sure",
    "over": how far past the limit, "talk": how likely there is nothing to do but answer}. lean(what): what experience with
    this step adds (handover.py)."""
    odds = lambda p, q: math.log(p + 1e-6) - math.log(q + 1e-6)
    do, count, who = answers["do"], answers["count"], answers["who"]
    steps = {k: p for k, p in do.items() if opts[k][0] != "no"}
    best, total = max(steps, key=steps.get), sum(steps.values())
    mine = steps[best] / (total or 1.0)
    signs = {"act": odds(total, sum(p for k, p in do.items() if opts[k][0] == "no")), "this": odds(mine, 1 - mine),
             "count": odds(count["One thing"], count["Two or more things"]),
             "who": odds(who["The computer"], who["Somebody else, or themselves"])}
    sure = START + sum(WEIGHTS[k] * v for k, v in signs.items())
    over = sure + (lean(best) if lean else 0.0) - limit
    now = list(answers["when"].values())[1] < LATER_P
    show = list(answers["how"].values())[1] if "how" in answers else 0.0
    if show >= SHOW_P:                       # shown, never done: a control on the screen is pointed at, the rest is the model's
        # As sure as a step that is done: a guess shown on the screen puts Nova in guide mode, where nothing is done.
        do_it = ("show", opts[best][1]) if opts[best][0] == "click" and mine >= SHOW_SHARE and over > 0 and now else None
    else:
        do_it = opts[best] if over > 0 and now else None
    return {"do": do_it, "best": opts[best], "what": best, "sure": round(sure, 2), "over": round(over, 2),
            "talk": round(do.get(ANSWER, 0.0) + do.get(NOTHING, 0.0), 2), "show": round(show, 2),
            "to_me": round(who["The computer"], 2)}
