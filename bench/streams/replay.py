#!/usr/bin/env python3
"""Replays spoken requests word by word and asks one decision model, after each word, what to do now.

Every model gets the same screens, options, wordings and tuning: wording and limits are chosen on tune.json, then used
once on test.json (other programs). What cannot be undone waits for the end of the sentence in Nova itself, so it does
here too. Scores: requests fully right, wrong actions, how many steps began before the last word, and how late.
With --heard it replays heard.json (what the speech model really wrote, every half second) with the settings already chosen.

Run:  <python with mlx-vlm> bench/streams/replay.py d1 | .venv/bin/python bench/streams/replay.py qwen   [--quick | --heard]"""
import itertools
import json
import math
import os
import pickle
import statistics as st
import sys
import time
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
OTHER = {"wait": ("Wait: the words so far are not enough to know", "Nothing more to do"),
         "speak": "Answer by speaking: a question, a greeting or thanks",
         "handoff": "Give it to the bigger model: work that no single item here does",
         "stop": "Stop: be quiet, stop working, or drop what Nova proposed",
         "ignore": "Ignore: these words are not meant for Nova"}
ASK = {"moment": "The person is talking to their voice assistant Nova, or near it. What should Nova do at this moment?",
       "clear": "Which of these do the words heard so far clearly ask for, if any yet? Small things can be put back, so begin as soon as it is clear.",
       "short": "What do these words ask for?"}
COARSE = [-1.0, 0.7, 2.2, 4.0, 7.5]                                        # log odds over "wait" needed to begin
LIMITS = [-3.0, -1.5, -0.7, 0.0, 0.7, 1.4, 2.2, 3.0, 4.0, 5.5, 7.5, 10.0, 14.0]


def options(c, end):
    o = {str(i): (f"{x['text']} ({x['kind']})" if x["kind"].lower() not in x["text"].lower() else x["text"]) for i, x in enumerate(c["items"], 1)}
    return o | {k: (v[end] if k == "wait" else v) for k, v in OTHER.items()}


def situation(c, heard, done, end, ask):
    lines = [] if ask == "short" else [f"Program in front: {c['app']}, window {c['window']}", f"Nova is {c['nova_state']}."]
    if c["nova_said"]:
        lines.append(f'Nova last said: "{c["nova_said"]}"')
    if done:
        lines.append("Already begun from this sentence: " + "; ".join(done))
    lines.append(("The person said: " if end else "Heard so far, still talking: ") + f'"{heard}"')
    return "\n".join(lines)


class D1:
    def __init__(self, lora=""):
        import mlx.core as mx
        mx.set_memory_limit(5 * 1024**3), mx.set_cache_limit(256 * 1024**2)
        from mlx_vlm import load
        self.m, _ = load(os.environ.get("D1", "LiquidAI/d1-2B-MLX-4bit"))

    def many(self, asks):
        """Several looks in one pass: the same answers, only used where time is not measured."""
        os_ = [options(c, end) for c, _, _, end, _ in asks]
        rs = self.m.system_one_batch([(situation(c, heard, done, end, ask), {"a": {"type": "choice", "instructions": ASK[ask],
                                      "criteria": {v: "" for v in o.values()}}}) for (c, heard, done, end, ask), o in zip(asks, os_)])
        return [{k: math.log(r["answers"]["a"]["probabilities"][v] + 1e-9) for k, v in o.items()} for r, o in zip(rs, os_)]

    def odds(self, *ask):
        return self.many([ask])[0]


class Qwen:
    """Asked the way it answered best of six tried on tune.json: examples first, the options last (26 of 39 whole sentences right,
    against 9 with the options in the part that could be read once and kept)."""
    LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    SYSTEM = """You decide what the voice assistant Nova does.
Examples:
Heard "open the second one" with an item for it: that item's option.
Heard "who wrote Hamlet": the option for answering by speaking.
Heard "dinner's ready, come down everyone": the option for ignoring.
Heard "be quiet" while Nova speaks: the option for stopping.
Heard "sort out my taxes": the option for the bigger model.
Heard "could you please": the option for waiting.
Answer with one letter."""

    def __init__(self):
        sys.path.insert(0, str(HERE.parent.parent))
        import mlx.core as mx
        mx.set_memory_limit(6 * 1024**3), mx.set_cache_limit(256 * 1024**2)
        from novakit.brain.decide.mlx_backend import MLXBackend
        self.be = MLXBackend("mlx-community/Qwen3-4B-4bit")
        self.ids = [self.be.single_token(x) for x in self.LETTERS]
        head, self.tail = self.be.chat_parts(self.SYSTEM)
        self.read = self.be.new_cache()
        self.be.feed(self.be.encode(head), self.read)

    def odds(self, c, heard, done, end, ask):
        o = options(c, end)
        text = situation(c, heard, done, end, ask) + "\n\n" + ASK[ask] + "\n" + "\n".join(f"{a}. {v}" for a, v in zip(self.LETTERS, o.values()))
        row = self.be.logits(self.be.encode(text + self.tail), self.be.copy(self.read), self.ids[:len(o)])
        top = max(row)
        total = sum(math.exp(x - top) for x in row)
        return {k: x - top - math.log(total) for k, x in zip(o, row)}


def upto(c, n):
    """What has been heard at moment n: n words, or the n-th thing the speech model wrote."""
    return c["words"][n - 1] if c.get("partials") else " ".join(c["words"][:n])


class Looks:
    """The model's answers, kept: the same words, screen and history are asked once however many limits are tried."""

    def __init__(self, model, file=None):
        self.model, self.ms, self.file = model, [], file
        self.kept = pickle.loads(file.read_bytes()) if file and file.exists() else {}

    def save(self):
        if self.file:
            self.file.write_bytes(pickle.dumps(self.kept))

    def __call__(self, c, n, done, ask):
        key = (c["id"], n, tuple(done), ask, bool(c.get("partials")))
        if key not in self.kept:
            names = [c["items"][int(d) - 1]["text"] if d.isdigit() else OTHER[d].split(":")[0] for d in done]
            t = time.perf_counter()
            self.kept[key] = self.model.odds(c, upto(c, n), names, n == len(c["words"]), ask)
            self.ms.append((time.perf_counter() - t) * 1000)
        return self.kept[key]


    def ahead(self, cases, ask, size=8):
        """Reads every moment with nothing begun yet in batches, where the model can."""
        if not hasattr(self.model, "many"):
            return
        for c in cases:
            todo = [n for n in range(1, len(c["words"]) + 1) if (c["id"], n, (), ask, False) not in self.kept]
            for k in range(0, len(todo), size):
                ns = todo[k:k + size]
                for n, r in zip(ns, self.model.many([(c, upto(c, n), [], n == len(c["words"]), ask) for n in ns])):
                    self.kept[(c["id"], n, (), ask, False)] = r


def replay(look, c, ask, lim_item, lim_other):
    """[(what, after which word)] as Nova would do it."""
    n, done, out = len(c["words"]), [], []
    for i in range(1, n + 1):
        for _ in range(3 if i == n else 1):
            p = look(c, i, done, ask)
            end = i == n
            can = [k for k in p if k != "wait" and k not in done and (end or not k.isdigit() or c["items"][int(k) - 1]["undo"])]
            best = max(can, key=p.get)
            need = lim_item if best.isdigit() else lim_other
            if end:
                need = -99 if not done else max(need, 0.0)       # the end: something must be meant, unless it was done
            if p[best] - p["wait"] <= need:
                break
            done.append(best), out.append((best, i))
            if best in ("ignore", "handoff"):                    # dropped, or the bigger model takes the rest
                return out
    return out


def judge(c, got):
    """What went right and wrong in one request."""
    want, n = c["steps"], len(c["words"])
    real = [x for x in want if not x["optional"]]
    fine = {x["do"] for x in want}
    if len(want) > len(real):
        fine.add("stop")                                         # dropping the first choice of a changed mind is right
    did = dict(reversed(got))
    r = defaultdict(int)
    r["strict"] = int(all(x["do"] in did for x in real) and not any(k not in fine for k, _ in got))
    if got and got[0][0] != "ignore":
        fine.add("ignore")                                       # leaving the rest alone, after acting, does nothing
    r["wrong_item"] = sum(k.isdigit() and k not in fine and c["items"][int(k) - 1]["undo"] for k, _ in got)
    r["wrong_final"] = sum(k.isdigit() and k not in fine and not c["items"][int(k) - 1]["undo"] for k, _ in got)
    r["wrong_other"] = sum(not k.isdigit() and k not in fine for k, _ in got)
    r["early_wrong"] = sum(k not in fine and w < n for k, w in got)
    r["right"] = int(all(x["do"] in did for x in real) and not any(k not in fine for k, _ in got))
    for x in real:
        if x["word"] < n:
            r["could"] += 1
            if x["do"] in did:
                r["early"] += did[x["do"]] < n
                r["late_words"] += max(0, did[x["do"]] - x["word"])
                r["timed"] += 1
    return r


def total(cases, look, ask, a, b):
    t, kinds = defaultdict(int), defaultdict(lambda: [0, 0])
    for c in cases:
        got = replay(look, c, ask, a, b)
        r = judge(c, got)
        c["got"] = got
        for k, v in r.items():
            t[k] += v
        kinds[c["kind"]][0] += r["right"]
        kinds[c["kind"]][1] += 1
    t["n"] = len(cases)
    return t, kinds


def worth(t):
    """One number, only to choose the settings, the same for every model: right requests, less what went wrong (dropping,
    stopping or handing off what it should not have is wrong too; what cannot be undone counts five times), plus half a
    point for the share of steps that began early."""
    return (t["right"] - t["wrong_item"] - t["wrong_other"] - 5 * t["wrong_final"]) / t["n"] + 0.5 * t["early"] / max(1, t["could"])


def line(t):
    return (f"fully right {t['right']}/{t['n']} ({100 * t['right'] / t['n']:.0f}%), strict {t['strict']} | began before the last word {t['early']}/{t['could']} "
            f"({100 * t['early'] / max(1, t['could']):.0f}%), {t['late_words'] / max(1, t['timed']):.1f} words after the earliest | wrong item "
            f"{t['wrong_item']}, wrong and final {t['wrong_final']}, wrong kind {t['wrong_other']}, of these while talking {t['early_wrong']}")


def main():
    which, quick, heard = sys.argv[1], "--quick" in sys.argv, "--heard" in sys.argv
    keep = os.environ.get("KEEP")                                # a folder: answers are kept there, to score again for free
    look = Looks(D1() if which == "d1" else Qwen(), Path(keep) / f"looks-{which}.pkl" if keep and not quick else None)
    tune, test = (json.loads((HERE / f"{k}.json").read_text()) for k in ("tune", "heard" if heard else "test"))
    if quick:
        tune, test = tune[::12], test[::25]

    def tried(cases, ask, limits):
        look.ahead(cases, ask)
        got = [(worth(t), ask, x, y, t) for x, y in itertools.product(limits, limits) for t, _ in [total(cases, look, ask, x, y)]]
        w = max(got, key=lambda g: g[0])
        print(f"tune  {ask:7} limits {w[2:4]}  {w[0]:.3f}  {line(w[4])}", flush=True)
        look.save()
        return w

    before = {}
    if heard:
        was = json.loads((HERE / f"result-{which}.json").read_text())
        ask, (a, b), before = was["ask"], was["limits"], {x["id"]: x["got"] for x in was["cases"]}
    else:
        ask = max((tried(tune[::3], k, COARSE) for k in ASK), key=lambda g: g[0])[1]    # the wording, on a third
        _, ask, a, b, _ = tried(tune, ask, LIMITS)                                      # its limits, on all of it
    look.model.odds(tune[0], "open", [], False, ask)                                    # warm, not counted
    look.ms.clear()
    t, kinds = total(test, look, ask, a, b)
    look.save()
    ms = sorted(look.ms) or [0]
    print(f"\n{'HEARD' if heard else 'TEST'} {which} with {ask!r} {a, b}\n{line(t)}")
    print(f"{st.median(ms):.0f} ms a look, slowest tenth {ms[int(.9 * len(ms))]:.0f} ms, {len(look.ms)} looks")
    print("  " + ", ".join(f"{k} {x}/{y}" for k, (x, y) in kinds.items()))
    if heard:
        clean = {c["id"]: c for c in json.loads((HERE / "test.json").read_text())}
        u = defaultdict(int, n=len(test))
        for c in test:
            for k, v in judge(clean[c["id"]], [tuple(g) for g in before[c["id"]]]).items():
                u[k] += v
        print("the same requests as clean words: " + line(u))
    import mlx.core as mx
    print(f"memory peak {mx.get_peak_memory() / 1e9:.2f} GB", flush=True)
    if not quick:
        (HERE / f"result-{which}{'-heard' if heard else ''}.json").write_text(json.dumps({"ask": ask, "limits": [a, b], "total": t, "kinds": kinds,
            "ms": st.median(ms), "cases": [{"id": c["id"], "got": c["got"]} for c in test]}, indent=1))


if __name__ == "__main__":
    main()
