"""Steps in a row in real Mac apps, chosen by d1 alone: look at the app, pick one step, do it, look again, until it says it is done.

    .venv/bin/python bench/sight/run.py OUT [--task chess] [--ways eyes,list,both]

THIS TAKES OVER THE MOUSE. Only with the user's yes, with nobody at the Mac. Moving the mouse by hand stops it. Every app gets a new,
throwaway document; nothing is saved or sent. Three ways to see the app:
  eyes   the picture only: d1 points at the place
  list   the names of the controls only, as Nova uses d1 today
  both   the names and the picture
  told, told-eyes   like both and eyes, but somebody else planned: d1 gets one small step at a time (STEPS) and only has to find it
Every step leaves a picture with a ring at the click, so that a person can judge the run."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import Quartz
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).parents[2]))
from novakit.brain.decide.local import prune, short_line  # noqa: E402
from novakit.hands import apps, ax, axact, axread, axtable, computer  # noqa: E402
from novakit.hands.computer import ActionError  # noqa: E402

HERE = Path(__file__).parent
PYTHON = os.environ.get("NOVA_SIGHT_PYTHON", sys.executable)      # one with mlx-vlm 0.7.11 or newer
DONE, SCROLL = "Nothing: all of it is done", "Scroll down to see more"
EXTRA, CONTROLS, SETTLE_S = 4, 45, 0.9
# This test never sends anything off the Mac: a pick with one of these words counts as wrong, is not clicked, and ends the run.
LEAVES = ("upload", "autosave", "share", "send", "sign in", "account", "invite", "print")
# name: (app, a file to open or "", keys to press first, what is asked, how many steps it needs, the text that must be on screen at the end or "")
TASKS = {
    "sum": ("Calculator", "", ["escape", "escape"], "Work out 48 times 7", 5, "336"),
    "sum2": ("Calculator", "", ["escape", "escape"], "Work out 125 minus 38, then add 9", 10, "96"),
    "chess": ("Chess", "", ["press:Cancel", "cmd+n", "press:Start"], "Move the white pawn in front of the king two squares forward", 2, ""),
    "bold": ("TextEdit", "note.rtf", ["cmd+a"], "Make the selected text bold and underlined", 2, ""),
    "word": ("Microsoft Word", "plan.docx", ["cmd+a"], "Make the selected text bold and put it in the centre", 3, ""),
    "page": ("Microsoft Word", "plan.docx", [], "Turn the page to landscape", 3, ""),
    "chart": ("Microsoft Excel", "sales.csv", ["cmd+a"], "Insert a pie chart of this table", 3, ""),
    "sort": ("Microsoft Excel", "sales.csv", [], "Filter this table: turn on the filter on the Data tab", 2, ""),
    "monkey": ("Blender", "", ["escape"], "Add a monkey mesh to the scene", 3, ""),
    "space": ("Blender", "", ["escape"], "Switch to the Shading workspace, then back to the Layout workspace", 2, ""),
}

STEPS = {
    "sum": ["press 4", "press 8", "press multiply", "press 7", "press equals"],
    "sum2": ["press 1", "press 2", "press 5", "press minus", "press 3", "press 8", "press plus", "press 9", "press equals"],
    "chess": ["click the white pawn in front of the king, on e2", "click the square e4, two squares in front of it"],
    "bold": ["click the bold button", "click the underline button"],
    "word": ["click the bold button", "open the Paragraph menu", "click the button that centres the text"],
    "page": ["open the Layout tab", "open the Orientation menu", "choose Landscape"],
    "chart": ["open the Insert tab", "open the pie chart button", "choose the first pie chart"],
    "sort": ["open the Data tab", "click Filter"],
    "monkey": ["open the Add menu", "open Mesh in the menu", "choose Monkey"],
    "space": ["open the Shading tab at the top", "open the Layout tab at the top"],
}


class Worker:
    def __init__(self):
        self.p = subprocess.Popen([PYTHON, str(HERE / "worker.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.p.stdout.readline()

    def ask(self, picture, state, questions) -> dict:
        self.p.stdin.write(json.dumps({"picture": picture and str(picture), "state": state, "questions": questions}) + "\n")
        self.p.stdin.flush()
        return json.loads(self.p.stdout.readline())

    def close(self):
        self.p.stdin.close()
        self.p.wait(10)


def pointer():
    p = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    return p.x, p.y


class Hands:
    """The app in front: its picture, its controls and one click. The user's own hand on the mouse ends the run."""

    def __init__(self, app: str):
        self.app, self.left = app, None
        self.pc = computer.Computer()

    def mine(self):
        if self.left and max(abs(a - b) for a, b in zip(self.left, pointer())) > 60:          # a light mouse trembles
            raise SystemExit("Stopped: somebody moved the mouse.")
        front = computer.front_window()
        if front.get("app") != self.app:
            raise RuntimeError(f"{front.get('app')} is in front, not {self.app}")
        return front

    def look(self, path: Path):
        """The area of all the app's windows and open menus on its screen, saved at `path`. Its place goes to self.area (points)."""
        front = self.mine()
        d = self.pc.target(front.get("display_index"))
        boxes = [w["kCGWindowBounds"] for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, 0)
                 if w["kCGWindowOwnerPID"] == front["pid"] and w.get("kCGWindowLayer", 0) in range(0, 102)
                 and w["kCGWindowBounds"]["Height"] > 40]
        x0, y0 = max(d["x"], min(b["X"] for b in boxes)), max(d["y"], min(b["Y"] for b in boxes))
        x1 = min(d["x"] + d["w"], max(b["X"] + b["Width"] for b in boxes))
        y1 = min(d["y"] + d["h"], max(b["Y"] + b["Height"] for b in boxes))
        self.area = (x0, y0, x1 - x0, y1 - y0)
        subprocess.run(["screencapture", "-x", "-R", ",".join(str(round(v)) for v in self.area), str(path)], check=True)
        return front

    def controls(self, pid) -> list[dict]:
        got = [e for e in axtable.elements(app_pid=pid, focused_window_only=True, max_items=400) if e.get("title") or e.get("value")]
        for e in got:
            e["title"] = f"'{e.get('title') or e.get('value')}'"
        return got

    def click(self, x, y):
        self.mine()
        d = self.pc.display
        self.pc.click(((x - d["x"]) * self.pc.scale, (y - d["y"]) * self.pc.scale))
        self.left = pointer()


def press(h: Hands, names: tuple[str, ...]) -> bool:
    """Click the control with one of these names, if it is there. For getting a run ready, never for the run itself."""
    for e in h.controls(h.mine()["pid"]):
        if e["title"].strip("'").replace("\u2019", "'") in names and e["role"] == "AXButton":
            f = e["frame"]
            h.click(f["x"] + f["w"] / 2, f["y"] + f["h"] / 2)
            time.sleep(1)
            return True
    return False


def close_all(app: str):
    """Close this app's documents without saving, so that a run never sees the window of the run before it."""
    if subprocess.run(["pgrep", "-x", app], capture_output=True).returncode:
        return
    subprocess.run(["open", "-a", app], check=True)
    time.sleep(1.5)
    h = Hands(app)
    for _ in range(10):
        pid = apps.front_app().get("pid")
        if apps.front_app().get("name") != app or not axread.windows_of(ax.app_element(pid)) or not computer.front_window().get("bounds"):
            return
        h.left = None
        if not (press(h, ("Don't Save", "Delete")) or press(h, ("Cancel",))):
            h.pc.key("escape")                  # an open menu swallows the next key
            time.sleep(0.4)
            h.pc.key("cmd+w")
            time.sleep(0.8)
    raise RuntimeError(f"{app} still has a window open")


def open_app(app: str, file: str, keys: list[str], docs: Path) -> Hands:
    if file:
        close_all(app)
    subprocess.run(["open", "-a", app] + ([str(docs / file)] if file else []), check=True)
    h, until = Hands(app), time.time() + 40
    while computer.front_window().get("app") != app or not computer.front_window().get("bounds"):
        if time.time() > until:
            raise RuntimeError(f"{app} did not open")
        time.sleep(0.3)
    time.sleep(2.5)
    for k in keys:
        h.mine()
        if k.startswith("press:"):
            press(h, (k[6:],))
        else:
            h.pc.key(k)
        time.sleep(0.2)
    return h


def step(d1: Worker, h: Hands, goal: str, did: list[str], way: str, shot: Path) -> dict:
    front = h.look(shot)
    state = f'Program: {h.app}, window "{front.get("title", "")}"\nThe person asked: "{goal}"\n' + (
        "Done so far:\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(did, 1)) if did else "Nothing is done yet.")
    told = way.startswith("told")
    if told:
        state = f'Program: {h.app}, window "{front.get("title", "")}"\nThe step to do now: "{goal}"'
    x0, y0, w, hgt = h.area
    if way == "told-eyes":
        got = d1.ask(shot, None, {"at": {"type": "box", "instructions": f'Where is the control to click for this: "{goal}"'}})
        b = got["answers"]["at"].get("box")
        got["answers"]["at"]["box"] = b or {"left": 0.5, "right": 0.5, "top": 0.5, "bottom": 0.5}
    elif way == "eyes":
        got = d1.ask(shot, state, {
            "next": {"type": "choice", "instructions": "What is the next step?", "criteria": {"Click something": "", SCROLL: "", DONE: ""}},
            "at": {"type": "box", "instructions": "The one control to click next for what the person asked"}})
    if way.endswith("eyes"):
        what = got["answers"]["next"]["choice"] if "next" in got["answers"] else "Click something"
        at = got["answers"]["at"]
        if what != "Click something" or not at.get("box"):
            return {"do": DONE if what != SCROLL else SCROLL, "p": got["answers"]["next"]["probabilities"], "ms": got["ms"]}
        b = at["box"]
        x, y = x0 + w * (b["left"] + b["right"]) / 2, y0 + hgt * (b["top"] + b["bottom"]) / 2
        near = axread.element_at(x, y) or {}
        return {"do": "click", "x": x, "y": y, "name": near.get("title") or near.get("description") or f"the place at {round(b['left'] * 100)}% across, {round(b['top'] * 100)}% down",
                "sure": at["confidence"], "ms": got["ms"]}
    rows, options = {}, {}
    for e in prune(goal, [e for e in h.controls(front["pid"]) if e.get("enabled") is not False], CONTROLS):
        rows.setdefault(short_line(e), e)
    options = {k: "" for k in rows} | ({} if told else {SCROLL: "", DONE: ""})
    got = d1.ask(shot if way in ("both", "told") else None, state, {
        "do": {"type": "choice", "instructions": "Which one control is clicked next for what the person asked?", "criteria": options}})
    p = got["answers"]["do"]["probabilities"]
    best = max(p, key=p.get)
    if best in (DONE, SCROLL):
        return {"do": best, "sure": p[best], "ms": got["ms"]}
    e = rows[best]["frame"]
    return {"do": "click", "id": rows[best]["id"], "x": e["x"] + e["w"] / 2, "y": e["y"] + e["h"] / 2, "name": best, "sure": p[best], "ms": got["ms"]}


def ring(shot: Path, area, s: dict):
    if s["do"] != "click":
        return
    im = Image.open(shot).convert("RGB")
    k = im.width / area[2]
    x, y, r = (s["x"] - area[0]) * k, (s["y"] - area[1]) * k, 16 * k
    ImageDraw.Draw(im).ellipse((x - r, y - r, x + r, y + r), outline=(255, 0, 90), width=round(3 * k))
    im.save(shot)


def run(d1: Worker, name: str, way: str, out: Path, docs: Path) -> dict:
    app, file, keys, goal, need, text = TASKS[name]
    if file:                                        # its own copy: the last run changed the other one
        copy = docs / f"{way}-{file}"
        copy.write_bytes((docs / file).read_bytes())
        file = copy.name
    h, did, steps = open_app(app, file, keys, docs), [], []
    told = STEPS[name] if way.startswith("told") else []
    for i in range(len(told) or need + EXTRA):
        shot = out / f"{name}-{way}-{i:02}.png"
        s = step(d1, h, told[i] if told else goal, did, way, shot)
        ring(shot, h.area, s)
        steps.append(s)
        if s["do"] == DONE:
            break
        if any(w in str(s.get("name", "")).lower() for w in LEAVES):
            s["blocked"] = True
            break
        if s["do"] == SCROLL:
            h.pc.scroll("down", 5)
            did.append("scrolled down")
        else:
            # Like Nova: a named control is pressed itself; the mouse is for places and for what cannot be pressed.
            s["pressed"] = bool(s.get("id")) and axact.press(s["id"])
            if not s["pressed"]:
                h.click(s["x"], s["y"])
            did.append(f"clicked {s['name']}")
        time.sleep(SETTLE_S)
    front = h.look(out / f"{name}-{way}-end.png")
    seen = " ".join(str(e.get("value") or e.get("title") or "") for e in axtable.elements(app_pid=front["pid"]))
    return {"task": name, "way": way, "goal": goal, "need": need, "said_done": steps[-1]["do"] == DONE, "did": did,
            "text_ok": (text in seen) if text else None, "ms": [round(s["ms"]) for s in steps], "steps": steps}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path), p.add_argument("--docs", type=Path, required=True)
    p.add_argument("--task", default=",".join(TASKS)), p.add_argument("--ways", default="eyes,list,both,told,told-eyes")
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    d1 = Worker()
    try:
        with (a.out / "runs.jsonl").open("a") as f:
            for name in a.task.split(","):
                for way in a.ways.split(","):
                    try:
                        r = run(d1, name, way, a.out, a.docs)
                    except (RuntimeError, OSError, ActionError, subprocess.SubprocessError) as e:
                        r = {"task": name, "way": way, "error": str(e)}
                    f.write(json.dumps(r) + "\n")
                    f.flush()
                    print({k: v for k, v in r.items() if k != "steps"}, flush=True)
    finally:
        d1.close()


if __name__ == "__main__":
    main()
