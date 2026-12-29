#!/usr/bin/env python3
"""What learning which steps to hand over does (novakit/brain/decide/handover.py), on the cases of direct_bench.py.

First time: the usual limit. Each case then teaches what the real use would: a wrong step was complained about, a step it left to
the bigger model was done there. Second time: the same cases again. "All learned" is the worst case for talk and for requests that
are not one step: as if every step there is had been taught as far as it goes.

Run:  .venv/bin/python bench/handover_bench.py tune|test"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bench import direct_bench as b  # noqa: E402
from novakit.brain.decide import direct, handover, local, mlx_backend  # noqa: E402


def main():
    from novakit.brain.decide.d1 import D1
    d1 = D1(mlx_backend.local_model_path("LiquidAI/d1-2B-MLX-4bit"))
    rows = []
    for c in b.cases(sys.argv[1]):
        o = direct.options(c["said"], c["app"], c["controls"], b.APPS, local.prune, local.short_line)
        rows.append((c, o, d1.choose(direct.situation(c["said"], c["app"]), direct.questions(o))))
    h = handover.Handover(Path(tempfile.mkdtemp()) / "h.json")
    right_ones = lambda c: [r if r[:3] in ("on:", "app") or r == "no" else r[0].lower() + r[1:] for r in c["right"]]

    def look(title, lean, teach=False):
        own = wrong = 0
        for c, o, p in rows:
            n = len(c["controls"])
            got = direct.pick(p, o, lean=lambda what: lean(c["app"], what, n))
            good = b.named(got["best"]) in right_ones(c)
            own += bool(got["do"]) and good
            wrong += bool(got["do"]) and not good
            if teach and (got["do"] or good):
                h.learn(c["app"], got["what"], n, got["over"], good)
        steps = sum(c["right"] != ["no"] for c, _, _ in rows)
        print(f"{title}: did {own} of {steps} simple steps itself, wrong step {wrong} of {len(rows)}")
    look("first time ", lambda *a: 0.0, teach=False)
    look("(teaching) ", h.lean, teach=True)
    look("second time", h.lean)
    look("all learned", lambda *a: handover.MOST["step"])


if __name__ == "__main__":
    main()
