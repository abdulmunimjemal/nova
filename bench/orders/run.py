"""How well the decision model on this Mac tells what is said to Nova itself (novakit/brain/decide/orders.py): bench/orders/cases.py.

    .venv/bin/python -m bench.orders.run tune       choose wording and limits on these
    .venv/bin/python -m bench.orders.run test       once, at the end"""
import sys
import time

from bench.orders.cases import TEST, TUNE
from novakit.brain.decide import d1, orders
from novakit.brain.decide.mlx_backend import local_model_path
from novakit.settings.decider import DEFAULT_MODEL


def situation(s: str, text: str) -> str:
    return orders.situation(text, speaking=s == "talk", working=s == "work", asked=s[4:] if s.startswith("ask:") else "")


def main(which: str, show: bool):
    m = d1.D1(local_model_path(DEFAULT_MODEL))
    m.choose(situation("idle", "hello"), orders.QUESTIONS)
    tally, ms = {}, []

    def note(what, right, row):
        t = tally.setdefault(what, [0, 0, []])
        t[0] += right
        t[1] += 1
        if not right:
            t[2].append(row)
    for s, text, want in {"tune": TUNE, "test": TEST}[which]:
        t = time.perf_counter()
        o = orders.read(m.choose(situation(s, text), orders.QUESTIONS))
        ms.append((time.perf_counter() - t) * 1000)
        row = f"{s[:4]} | {text} | halt {sum(o.p[k] for k in orders.HALTS):.2f} {max(o.p, key=o.p.get)} more {o.more:.2f} yes {o.p['yes']:.2f}"
        if show:
            print(row)
        if s in ("talk", "work"):
            note("stops heard" if want in orders.HALTS else "left alone while busy", (o.halt is not None) == (want in orders.HALTS), row)
        elif s.startswith("ask:"):
            note("yes heard" if want == "yes" else "not taken for a yes", o.yes == (want == "yes"), row)
        else:
            for name in ("quiet", "sleep"):
                note(f"{name} heard when idle" if want == name else f"not taken for {name}", o.surely(name) == (want == name), row)
    for what, (right, n, wrong) in sorted(tally.items()):
        print(f"{what}: {right}/{n}", *(f"\n     {w}" for w in wrong))
    print(f"{sorted(ms)[len(ms) // 2]:.0f} ms each")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "tune", "-v" in sys.argv)
