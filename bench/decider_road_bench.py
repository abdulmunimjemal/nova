"""Road decision bench: replay the shadow log's routed requests through a local model and compare with the cloud.

Reads <Nova data>/decider/shadow.jsonl (or FILE): each road line holds what the cloud router saw (request, app,
window view, named actions) and its road. The local decider (novakit/brain/decide/local.py) decides each again on
this Mac. Prints numbers only, never the requests.

    .venv/bin/python bench/decider_road_bench.py [--model REPO] [FILE]
"""
import argparse
import json
import os
import statistics
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from novakit.brain.decide import local, shadow  # noqa: E402
from novakit.settings import decider as decider_settings  # noqa: E402


def _p(v, q):
    v = sorted(v)
    return round(v[min(len(v) - 1, int(q * (len(v) - 1) + 0.5))], 1) if v else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=decider_settings.DEFAULT_MODEL)
    ap.add_argument("file", nargs="?")
    a = ap.parse_args(argv)
    rows = [r for r in shadow.read(a.file) if r.get("kind", "road") == "road" and (r.get("cloud") or {}).get("road")]
    if not rows:
        print("No routed requests in the shadow log.")
        return 0
    tmp = tempfile.mkdtemp(prefix="road-bench-")
    d = local.LocalDecider({"decider": {"mode": "shadow", "model": a.model, "intent": "off"}},
                           log_path=os.path.join(tmp, "shadow.jsonl"))
    agree, ms, cold, ready, n, el_n, el_ok = 0, [], [], [], 0, 0, 0
    for r in rows:
        click = local.cloud_click_id((r["cloud"] or {}).get("steps")) if r["cloud"]["road"] == "act" else None
        args = (r.get("text") or "", r.get("app") or "", r.get("view") or "", r.get("actions") or [])
        first = d.decide(*args, click_id=click, timeout=600)       # reads the window view (cold)
        out = d.decide(*args, click_id=click, timeout=600)         # the view read early, as at speech start
        if not out or out.get("status") != "ok":
            print(json.dumps({"model": a.model, "error": (out or {}).get("status")}))
            return 1
        n += 1
        agree += out["road"] == r["cloud"]["road"]
        ready.append(out["ms"])
        cold.append(first["ms"] + first["prefix_ms"])
        el = out.get("element")
        if el and el.get("cloud_id") and el.get("id"):
            el_n += 1
            el_ok += el["id"] == el["cloud_id"]
            ms.append(el["ms"])
    print(json.dumps({"model": a.model, "load_ms": round(d.load_ms or 0), "requests": n,
                      "road_agreement": round(agree / n, 3),
                      "road_ms_prefix_ready": {"median": round(statistics.median(ready), 1), "p90": _p(ready, 0.9)},
                      "road_ms_cold_with_view": {"median": round(statistics.median(cold), 1), "p90": _p(cold, 0.9)},
                      "element": {"n": el_n, "agree": el_ok,
                                  "median_ms": round(statistics.median(ms), 1) if ms else None}}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
