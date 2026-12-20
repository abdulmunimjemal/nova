#!/usr/bin/env python3
"""Does d1 decide better with a few small questions beside the big one? Same requests, replay and scores as replay.py.

One pass reads: what to do now (replay.py's question), who the words are for, how much work they ask for, and whether it
is clear yet. The small answers are added to the big one's odds; how strongly is chosen on tune.json, then used once on
test.json (and heard.json).

Run:  .venv/bin/python bench/streams/split.py tune|test|heard        KEEP=<folder> keeps the answers"""
import itertools
import json
import math
import os
import sys
import time
from pathlib import Path

import replay as R

sys.path.insert(0, str(R.HERE.parent.parent))
NOVA, SOMEONE = "Nova: something to do, something to answer, or a reply to what Nova said", \
                "Someone else: people talking together, a call, a video, or thinking aloud"
STEP, WORK, TALK = "One small step with what is on the screen", "Real work: several steps, writing, finding out, comparing or calculating", \
                   "Only a spoken answer"
CLEAR, UNCLEAR = "Yes, enough was said to begin", "No, the important part is still to come"
SMALL = {"who": ("Who are these words for?", [NOVA, SOMEONE]), "work": ("How much work do the words ask for?", [STEP, WORK, TALK]),
         "clear": ("Is it already clear what to do?", [CLEAR, UNCLEAR])}
WEIGHTS = [0.0, 0.5, 1.0]


def lg(p):
    return math.log(p + 1e-9)


class Split:
    """Keeps each raw answer; the weights are applied afterwards, so trying them costs nothing."""

    def __init__(self, file):
        from huggingface_hub import snapshot_download
        from novakit.brain.decide.d1 import D1
        self.d1, self.raw, self.file, self.ms = D1(snapshot_download("LiquidAI/d1-2B-MLX-4bit", local_files_only=True)), {}, file, []
        if file and file.exists():
            self.raw = {tuple(k): v for k, v in json.loads(file.read_text())}

    def save(self):
        if self.file:
            self.file.write_text(json.dumps([[k, v] for k, v in self.raw.items()]))

    def look(self, c, n, done):
        key = (c["id"], n, "|".join(done), bool(c.get("partials")))
        if key not in self.raw:
            names = [c["items"][int(d) - 1]["text"] if d.isdigit() else R.OTHER[d].split(":")[0] for d in done]
            end = n == len(c["words"])
            o = R.options(c, end)
            t = time.perf_counter()
            a = self.d1.choose(R.situation(c, R.upto(c, n), names, end, "moment"), {"do": (R.ASK["moment"], list(o.values())), **SMALL})
            self.ms.append((time.perf_counter() - t) * 1000)
            self.raw[key] = [{k: lg(a["do"][v]) for k, v in o.items()}, lg(a["who"][SOMEONE]) - lg(a["who"][NOVA]),
                             {k: lg(a["work"][v]) for k, v in (("step", STEP), ("work", WORK), ("talk", TALK))},
                             lg(a["clear"][UNCLEAR]) - lg(a["clear"][CLEAR])]
        return self.raw[key]

    def weighed(self, who, work, clear):
        def look(c, n, done, _ask):
            do, other, w, unclear = self.look(c, n, done)
            p = dict(do)
            p["ignore"] += who * other
            p["handoff"] += work * (w["work"] - max(w["step"], w["talk"]))
            if n < len(c["words"]):
                p["wait"] += clear * unclear
            return p
        return look


def main():
    which, keep = sys.argv[1], os.environ.get("KEEP")
    s = Split(Path(keep) / "split.json" if keep else None)
    chosen = R.HERE / "split-chosen.json"
    if which == "tune":
        cases, best = json.loads((R.HERE / "tune.json").read_text()), None
        for w in itertools.product(WEIGHTS, repeat=3):
            part = cases[::3]
            for x, y in itertools.product([0.7, 2.2, 4.0], repeat=2):
                t, _ = R.total(part, s.weighed(*w), "", x, y)
                best = max(best or (-9,), (R.worth(t), w, x, y), key=lambda g: g[0])
            s.save()
        tops = []
        for w in {best[1], (0.0, 0.0, 0.0), *[tuple(best[1][i] if i != j else 0.0 for i in range(3)) for j in range(3)]}:
            got = [(R.worth(t), w, x, y, t) for x, y in itertools.product(R.LIMITS[3:10], repeat=2) for t, _ in [R.total(cases, s.weighed(*w), "", x, y)]]
            tops.append(max(got, key=lambda g: g[0]))
            print(f"who, work, clear = {w}  limits {tops[-1][2:4]}  {tops[-1][0]:.3f}  {R.line(tops[-1][4])}", flush=True)
            s.save()
        b = max(tops, key=lambda g: g[0])
        chosen.write_text(json.dumps({"weights": b[1], "limits": b[2:4]}))
        return
    c = json.loads(chosen.read_text())
    cases = json.loads((R.HERE / f"{which}.json").read_text())
    t, kinds = R.total(cases, s.weighed(*c["weights"]), "", *c["limits"])
    s.save()
    ms = sorted(s.ms) or [0]
    print(f"{which.upper()} split {c}\n{R.line(t)}\n{ms[len(ms) // 2]:.0f} ms a look, slowest tenth {ms[int(.9 * len(ms))]:.0f} ms")
    print("  " + ", ".join(f"{k} {x}/{y}" for k, (x, y) in kinds.items()))


if __name__ == "__main__":
    main()
