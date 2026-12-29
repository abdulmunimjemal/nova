#!/usr/bin/env python3
"""Does Nova's mouse do what was asked, in 15 different mouse situations? (the window: app.py)

  hands   fixed, correct steps: shows what Nova's hands can do, whoever decides
  d1      the spoken request only: d1 picks the action, the item and where to, then Nova's hands do it

It uses the real mouse, so it starts only with --go, when nobody has touched the Mac for a while, no microphone is in use
and enough memory is free. Touching the mouse or a key ends it. --dry runs everything off screen and sends no input.

Run:  .venv/bin/python bench/mouse/run.py hands|d1 --dry|--go [names...]        D1_PYTHON=<python with mlx-vlm> for d1"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
IDLE_S, FREE_PERCENT = 300, 35
ROUNDS = 3

# "@Name" is that item's id; "@Name+x,y" a spot that many points from its middle.
TASKS = {
    "double": ("Open the Budget document.", [{"do": "double_click", "id": "@Budget"}]),
    "menu": ("Duplicate the report using its right click menu.", [{"do": "right_click", "id": "@Report"}, {"do": "click", "id": "@Duplicate"}]),
    "hover": ("Hover over the photo and press share.", [{"do": "move", "id": "@Photo"}, {"do": "click", "at": "@Share photo+0,0"}]),
    "words": ("Select the whole line about the meeting.", [{"do": "triple_click", "at": "@Note+-200,0"}]),
    "span": ("Select photo B through photo E.", [{"do": "click", "id": "@Photo B"}, {"do": "hold", "keys": "shift"}, {"do": "click", "at": "@Photo E+0,0"},
                                                 {"do": "release", "keys": "all"}]),
    "reorder": ("Move Passport to the top of the list.", [{"do": "drag", "at": "@Passport+0,0", "end": "@Charger+0,-11"}]),
    "columns": ("Drag Buy milk into the done list.", [{"do": "drag", "id": "@Buy milk", "to": "@Pay rent"}]),
    "slider": ("Set the volume to about eighty.", [{"do": "drag", "at": "@Volume+-145,0", "end": "@Volume+147,0"}]),
    "divider": ("Make the folders side wider.", [{"do": "drag", "at": "@Folders+edge", "end": "@Folders+edge+120"}]),
    "shape": ("Put the blue car on the parking spot.", [{"do": "drag", "id": "@Blue car", "to": "@Parking spot"}]),
    "resize": ("Make the picture bigger with its corner.", [{"do": "drag", "id": "@Corner handle", "dx": 90, "dy": 60}]),
    "box": ("Draw a box around the three icons to select them.", [{"do": "drag", "at": "@Icon 1+-60,-50", "end": "@Icon 2+60,140"}]),
    "draw": ("Draw a line from dot A to dot B.", [{"do": "drag", "id": "@Dot A", "to": "@Dot B"}]),
    "spring": ("Put the invoice in the 2026 folder inside Archive.",
               [{"do": "hold_mouse", "at": "@Invoice+0,0"}, {"do": "move", "at": "@Archive folder+0,0"}, {"do": "wait", "seconds": 1.2},
                {"do": "move", "at": "@Archive folder+140,220"}, {"do": "release_mouse"}]),
    "scroll_drag": ("Move Song 2 to the end of the queue.",
                    [{"do": "hold_mouse", "at": "@Song 2+0,0"}, {"do": "move", "at": "@Song 2+0,30"}, {"do": "move", "at": "@Song 2+0,168"},
                     {"do": "wait", "seconds": 6}, {"do": "release_mouse"}]),
}

ACTIONS = {"click": "Click it once", "double_click": "Double click it, to open it", "right_click": "Right click it, to see its menu",
           "triple_click": "Triple click it, to select its whole line of text", "move": "Hold the pointer over it, without clicking",
           "drag": "Drag it somewhere else", "span": "Select from it through another item", "done": "Nothing more to do: the request is finished"}
WAYS = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}
FAR = {"a little": 60, "a good way": 150, "very far": 400}


class App:
    def __init__(self, hidden):
        self.p = subprocess.Popen([sys.executable, str(HERE / "app.py")] + (["--hidden"] if hidden else []), stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True)
        self.pid = self.read()["pid"]

    def read(self):
        line = self.p.stdout.readline()
        if not line:
            raise RuntimeError("the test window closed")
        return json.loads(line)

    def ask(self, cmd):
        self.p.stdin.write(cmd + "\n"), self.p.stdin.flush()
        return self.read()

    def close(self):
        try:
            self.p.stdin.close(), self.p.wait(3)
        except Exception:
            self.p.kill()


def items(pid):
    """What Nova reads of the window: [{id, title, role}], names once."""
    from novakit.hands import axtable
    out, seen = [], set()
    for e in axtable.elements(max_items=90, app_pid=pid, focused_window_only=False, visible_only=False):
        name = str(e.get("title") or "").strip()
        if name and name not in seen:
            seen.add(name)
            out.append({"id": e["id"], "title": name, "role": e.get("role", "")[2:]})
    return out


def spot(ref, ids):
    """'@Name+x,y' -> a point on the screen."""
    from novakit.hands.axtable import frame_of
    name, _, off = ref[1:].partition("+")
    f = frame_of(ids[name])
    if off.startswith("edge"):
        return f["x"] + f["w"] + 1 + float(off.partition("+")[2] or 0), f["y"] + 120
    dx, dy = (float(v) for v in off.split(","))
    return f["x"] + f["w"] / 2 + dx, f["y"] + f["h"] / 2 + dy


def settle(step, ids, fast):
    """A written step with its '@' names turned into ids, or into pixels of the screen picture."""
    import Quartz
    from novakit.hands import computer
    s = {k: (ids[v[1:]] if k in ("id", "to") and str(v).startswith("@") else v) for k, v in step.items() if k not in ("at", "end")}
    if fast.screen is None:
        fast.screen = computer.Computer()
    for k, names in (("at", ("x", "y")), ("end", ("x2", "y2"))):
        if k in step:
            s.update(zip(names, fast.screen.from_global(Quartz.CGPointMake(*spot(step[k], ids)))))
    return s


class D1:
    def __init__(self):
        self.p = subprocess.Popen([os.environ["D1_PYTHON"], str(HERE / "d1_worker.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True)
        json.loads(self.p.stdout.readline())
        self.ms, self.peak = [], 0

    def pick(self, said, things, done):
        """One decision, four answers at once: the action, the item, where to, how far."""
        names = {f"{t['title']} ({t['role']})": t for t in things}
        ask = lambda q, opts: {"type": "choice", "instructions": q, "criteria": {o: "" for o in opts}}          # noqa: E731
        state = "On the screen: " + "; ".join(names) + ("\nAlready done: " + "; ".join(done) if done else "") + f'\nThe person said: "{said}"'
        q = {"action": ask("What should the mouse do next?", ACTIONS.values()),
             "item": ask("Which item should the mouse act on?", names),
             "to": ask("If it is dragged, or selected through: where to?", [f"Onto or through: {n}" for n in names] + [f"Just {w}" for w in WAYS]),
             "far": ask("If it is dragged left, right, up or down: how far?", FAR)}
        self.p.stdin.write(json.dumps({"state": state, "questions": q}) + "\n"), self.p.stdin.flush()
        r = json.loads(self.p.stdout.readline())
        self.ms.append(r["ms"])
        self.peak = max(self.peak, r["peak_gb"])
        top = {k: max(v, key=v.get) for k, v in r["answers"].items()}
        do, it = next(k for k, v in ACTIONS.items() if v == top["action"]), names[top["item"]]
        onto = names.get(top["to"].removeprefix("Onto or through: "))
        if do == "done":
            return None, "done"
        told = f"{do} {it['title']}"
        if do == "span":
            end = (onto or it)
            return [{"do": "click", "id": it["id"]}, {"do": "hold", "keys": "shift"}, {"do": "click", "id": end["id"]},
                    {"do": "release", "keys": "all"}], told + f" through {end['title']}"
        if do == "drag":
            if onto:
                return [{"do": "drag", "id": it["id"], "to": onto["id"]}], told + f" onto {onto['title']}"
            x, y = WAYS[top["to"].removeprefix("Just ")]
            return [{"do": "drag", "id": it["id"], "dx": x * FAR[top["far"]], "dy": y * FAR[top["far"]]}], told + f" {top['to']}, {top['far']}"
        return [{"do": do, "id": it["id"]}], told

    def close(self):
        self.p.stdin.close(), self.p.wait(10)


def why_not():
    """A reason not to take the mouse now, or None."""
    from novakit.hands import takeover
    from novakit.platform import mic_users
    free = int(re.search(r"(\d+)%", subprocess.run(["memory_pressure"], capture_output=True, text=True).stdout.splitlines()[-1])[1])
    if free < FREE_PERCENT:
        return f"only {free}% of the memory is free"
    if mic_users.recording():
        return "a microphone is in use"
    if takeover.idle_seconds() < IDLE_S:
        return "somebody is using the Mac"
    return None


def main():
    who, dry = sys.argv[1], "--go" not in sys.argv
    if not dry and (no := why_not()):
        sys.exit(f"Not started: {no}.")
    from novakit.hands import apps, fasthands
    names = [a for a in sys.argv[2:] if a in TASKS] or list(TASKS)
    fast, app = fasthands.FastHands(), App(hidden=dry)
    fast.mode = "dry_run" if dry else "drive"
    d1, good, out = D1() if who == "d1" else None, 0, []
    try:
        for n in names:
            said, steps = TASKS[n]
            app.ask("stage " + n)
            for _ in range(50):                                     # until its items can be read
                if items(app.pid):
                    break
                time.sleep(0.02)
            log, done, took = [], [], time.perf_counter()
            for k in range(ROUNDS if d1 else len(steps) if n in ("menu", "hover") else 1):
                if not dry and apps.front_app().get("pid") != app.pid:
                    sys.exit("Stopped: another app came to the front.")
                things = items(app.pid)
                ids = {t["title"]: t["id"] for t in things}
                try:
                    if d1:
                        todo, told = d1.pick(said, things, done)
                        done.append(told)
                        if todo is None:
                            break
                    else:
                        part = steps[k:k + 1] if n in ("menu", "hover") else steps
                        todo = [settle(s, ids, fast) for s in part]
                except (KeyError, TypeError) as e:
                    log.append(f"not on the screen: {e}")
                    break
                r = fast.act(todo)
                log.append(r.head.split("\n")[0][:200])
                if r.status == "stopped":
                    sys.exit(f"Stopped in {n}: {r.head[:200]}")
                if not dry and app.ask("state")["done"]:
                    break
            took = time.perf_counter() - took
            end = app.ask("state")
            good += end["done"]
            out.append({"name": n, "ok": end["done"], "seconds": round(took, 2), "did": done, "log": log, "state": end["state"]})
            print(f"{'PASS' if end['done'] else 'dry ' if dry else 'FAIL'} {n:12} {took:4.1f}s  {' | '.join(done or log)[:230]}"
                  + ("" if end["done"] or dry else f"\n       {json.dumps(end['state'])[:200]}"), flush=True)
    finally:
        app.close()
        if d1:
            print(f"d1: {sorted(d1.ms)[len(d1.ms) // 2]:.0f} ms a decision, memory peak {d1.peak:.2f} GB" if d1.ms else "d1 was not asked")
            d1.close()
    if not dry:
        print(f"{good}/{len(names)} done")
        (HERE / f"result-{who}.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
