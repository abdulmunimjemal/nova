"""The shadow log of the local decider: one JSON line per routed request with the cloud router's answer and the
local model's, at <Nova data>/decider/shadow.jsonl, and the report on it (`nova decider`).

Intent lines ("kind": "intent") hold each quick intent question on a short utterance (novakit/brain/decide/intent.py):
the words, Nova's state, the local answer, and what Nova did in the end (the outcome), as training data for a tuned
smaller model later. No audio is kept.

Each line keeps what the cloud router was given (request, front app, window view, named actions), so the log is
also the training data for the next phase (the cloud router as teacher). Text goes through the same redaction as
Nova's other logs (novakit/safety/redact.py); window views never hold password values (the view marks a password
field, never its text). The file rotates at decider.log_mb: the previous one is kept as shadow.1.jsonl.

    python -m novakit.brain.decide.shadow [report] [FILE]   the report: agreement per road, element agreement,
                                                    local latency p50/p95, confidence against agreement, and the
                                                    intent questions (labels, speed, how often it decided alone)
"""
from __future__ import annotations

import json
import os
import sys
import threading
from datetime import datetime
from pathlib import Path

from novakit.core import paths
from novakit.safety import redact

_lock = threading.Lock()
BUCKETS = ((0.0, 0.5), (0.5, 0.7), (0.7, 0.9), (0.9, 0.97), (0.97, 1.01))


def log_path() -> Path:
    return paths.data_dir() / "decider" / "shadow.jsonl"


def _clean(v):
    """Strings redacted; lists and dicts walked."""
    if isinstance(v, str):
        return redact.redact_provider_text(v)
    if isinstance(v, list):
        return [_clean(x) for x in v]
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    return v


def record(job: dict, local: dict | None, status: str | None, model: str) -> dict:
    """One log line from a shadow job (what the cloud router saw and said) and the local answer (or None)."""
    cloud = job.get("cloud") or {}
    actions = [{k: a.get(k) for k in ("name", "when", "takes_text") if k in a}
               for a in job.get("actions") or [] if isinstance(a, dict)]
    rec = {
        "t": datetime.fromtimestamp(job.get("t") or 0).astimezone().isoformat(timespec="seconds"),
        "text": _clean(job.get("text") or ""),
        "app": job.get("app") or "",
        "view": _clean(job.get("view") or ""),
        "actions": actions,
        "cloud": {"road": cloud.get("route"), "steps": _clean(cloud.get("steps") or []),
                  "ms": round(float(cloud.get("ms") or 0), 1)},
        "model": model,
        "local": None,
        "element": None,
    }
    if local and local.get("status") == "ok":
        rec["local"] = {k: local.get(k) for k in ("road", "p", "gap", "probs", "ms", "prefix_ready", "prefix_ms",
                                                   "prefix_tokens", "suffix_tokens")}
        rec["element"] = local.get("element")
    else:
        rec["local_status"] = (local or {}).get("status") or status or "unavailable"
    return rec


def intent_record(a, model: str) -> dict:
    """One log line from an answered intent question (local.IntentAsk) and its outcome."""
    res = a.result or {}
    rec = {
        "t": datetime.fromtimestamp(a.t or 0).astimezone().isoformat(timespec="seconds"),
        "kind": "intent",
        "where": a.where,                     # side: while Nova speaks or works; heard: any other utterance
        "mode": a.mode,                       # live or shadow
        "text": _clean(a.text or ""),
        "context": _clean(a.ctx or ""),
        "model": res.get("model") or model,
        "intent": None,
        "in_time": bool(a.answered_in_time),  # answered before the caller stopped waiting
        "waited_ms": a.waited_ms,
        "outcome": a.outcome,
        "alone": bool(a.alone),               # the intent decided it with nothing else asked
    }
    if res.get("status") == "ok":
        rec["intent"] = {k: res.get(k) for k in ("label", "p", "gap", "probs", "ms")}
    else:
        rec["intent_status"] = str(res.get("status") or "unavailable")[:120]
    return rec


def append(rec: dict, max_bytes: int, path: Path | None = None) -> Path:
    """Append one line; rotate first when the file is at max_bytes."""
    p = Path(path) if path else log_path()
    line = json.dumps(rec, ensure_ascii=False) + "\n"
    with _lock:
        p.parent.mkdir(parents=True, exist_ok=True)
        try:
            if p.stat().st_size + len(line) > max_bytes:
                os.replace(p, p.with_name(p.stem + ".1" + p.suffix))
        except FileNotFoundError:
            pass
        with open(p, "a", encoding="utf-8") as f:
            f.write(line)
    return p


# ------------------------------------------------------------------------------------------------ report
def read(path: Path | None = None) -> list[dict]:
    """The rotated file then the current one, oldest first; bad lines skipped."""
    p = Path(path) if path else log_path()
    out = []
    for f in (p.with_name(p.stem + ".1" + p.suffix), p):
        if not f.exists():
            continue
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                out.append(obj)
    return out


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def intent_summary(rows: list[dict]) -> dict:
    """The intent lines' numbers: counts by label, speed, answered in time, decided alone, outcomes."""
    rows = [r for r in rows if r.get("kind") == "intent"]
    got = [r for r in rows if isinstance(r.get("intent"), dict)]
    labels: dict[str, int] = {}
    for r in got:
        k = str(r["intent"].get("label"))
        labels[k] = labels.get(k, 0) + 1
    outcomes: dict[str, int] = {}
    for r in rows:
        k = str(r.get("outcome") or "unknown")
        outcomes[k] = outcomes.get(k, 0) + 1
    missing: dict[str, int] = {}
    for r in rows:
        if not isinstance(r.get("intent"), dict):
            k = str(r.get("intent_status") or "unavailable")[:80]
            missing[k] = missing.get(k, 0) + 1
    return {"n": len(rows), "answered": len(got), "labels": labels,
            "ms": [float(r["intent"]["ms"]) for r in got if r["intent"].get("ms") is not None],
            "in_time": sum(int(bool(r.get("in_time"))) for r in rows),
            "alone": sum(int(bool(r.get("alone"))) for r in rows),
            "live": sum(int(r.get("mode") == "live") for r in rows),
            "outcomes": outcomes, "missing": missing}


def summary(rows: list[dict]) -> dict:
    """The numbers the report prints, as a dict (tests read this). Intent lines are left out (intent_summary)."""
    rows = [r for r in rows if r.get("kind", "road") == "road"]
    scored = [r for r in rows if r.get("local") and (r.get("cloud") or {}).get("road")]
    per_road: dict[str, dict] = {}
    for r in scored:
        c = r["cloud"]["road"]
        d = per_road.setdefault(c, {"n": 0, "agree": 0, "local": {}})
        d["n"] += 1
        d["agree"] += int(r["local"].get("road") == c)
        lr = r["local"].get("road")
        d["local"][lr] = d["local"].get(lr, 0) + 1
    els = [r["element"] for r in scored if isinstance(r.get("element"), dict) and r["element"].get("cloud_id")]
    el_scored = [e for e in els if e.get("id")]
    buckets = []
    for lo, hi in BUCKETS:
        inb = [r for r in scored if lo <= float(r["local"].get("p") or 0) < hi]
        buckets.append({"range": (lo, min(hi, 1.0)), "n": len(inb),
                        "agree": sum(int(r["local"].get("road") == r["cloud"]["road"]) for r in inb)})
    hot = [float(r["local"]["ms"]) for r in scored if r["local"].get("prefix_ready")]
    cold = [float(r["local"]["ms"]) + float(r["local"].get("prefix_ms") or 0)
            for r in scored if not r["local"].get("prefix_ready")]
    every = [float(r["local"]["ms"]) for r in scored]
    unavailable: dict[str, int] = {}
    for r in rows:
        if not r.get("local"):
            k = str(r.get("local_status") or "unavailable")[:80]
            unavailable[k] = unavailable.get(k, 0) + 1
    return {
        "rows": len(rows), "scored": len(scored),
        "agree": sum(d["agree"] for d in per_road.values()),
        "per_road": per_road,
        "elements": {"n": len(els), "scored": len(el_scored),
                     "agree": sum(int(e.get("id") == e.get("cloud_id")) for e in el_scored),
                     "in_candidates": sum(int(bool(e.get("in_candidates"))) for e in els),
                     "ms": [float(e["ms"]) for e in el_scored if e.get("ms") is not None]},
        "latency": {"all": every, "prefix_ready": hot, "cold": cold,
                    "cloud": [float((r.get("cloud") or {}).get("ms") or 0) for r in scored]},
        "buckets": buckets,
        "not_scored": unavailable,
    }


def _rate(a: int, n: int) -> str:
    return f"{a}/{n} ({100 * a / n:.0f}%)" if n else "none"


def _ms(values: list[float]) -> str:
    if not values:
        return "none"
    return f"p50 {_pct(values, 0.5):.0f} ms, p95 {_pct(values, 0.95):.0f} ms (n={len(values)})"


def intent_report(rows: list[dict]) -> list[str]:
    s = intent_summary(rows)
    if not s["n"]:
        return ["Intent questions: none yet."]
    out = [f"Intent questions: {s['n']} short utterances ({s['live']} live), {s['answered']} answered, "
           f"{_rate(s['in_time'], s['n'])} in time"]
    if s["labels"]:
        out.append("  labels: " + ", ".join(f"{k} {v}" for k, v in sorted(s["labels"].items(), key=lambda kv: -kv[1])))
    out.append("  speed: " + _ms(s["ms"]) + (f", median {_pct(s['ms'], 0.5):.0f} ms" if s["ms"] else ""))
    out.append(f"  decided alone (stop, sleep or not for Nova with nothing else asked): {_rate(s['alone'], s['n'])}")
    if s["outcomes"]:
        out.append("  outcomes: " + "; ".join(f"{k} ({v})" for k, v in
                                              sorted(s["outcomes"].items(), key=lambda kv: -kv[1])))
    if s["missing"]:
        out.append("  without an answer: " + "; ".join(f"{k} ({v})" for k, v in s["missing"].items()))
    return out


def report(rows: list[dict]) -> str:
    s = summary(rows)
    out = [f"Shadow log: {s['rows']} routed requests, {s['scored']} with a local decision."]
    if s["not_scored"]:
        out.append("Without a local decision: " + "; ".join(f"{k} ({n})" for k, n in s["not_scored"].items()))
    out.append(f"Road agreement: {_rate(s['agree'], s['scored'])}")
    for road in ("act", "model", "think"):
        d = s["per_road"].get(road)
        if d:
            said = ", ".join(f"{k} {v}" for k, v in sorted(d["local"].items(), key=lambda kv: -kv[1]))
            out.append(f"  cloud {road}: local agreed {_rate(d['agree'], d['n'])}; local said {said}")
    e = s["elements"]
    out.append(f"Element agreement (cloud clicked a visible control): {_rate(e['agree'], e['scored'])}; "
               f"the cloud's control survived pruning {_rate(e['in_candidates'], e['n'])}")
    lat = s["latency"]
    out.append("Local road decision: " + _ms(lat["all"]))
    out.append("  window read early (prefix ready): " + _ms(lat["prefix_ready"]))
    out.append("  window read at decision time (prefix + decision): " + _ms(lat["cold"]))
    out.append("Local element decision: " + _ms(e["ms"]))
    out.append("Cloud router: " + _ms(lat["cloud"]))
    out.append("Confidence (local top probability) against road agreement:")
    for b in s["buckets"]:
        lo, hi = b["range"]
        out.append(f"  {lo:.2f} to {hi:.2f}: {_rate(b['agree'], b['n'])}")
    out.extend(intent_report(rows))
    return "\n".join(out)


def main(argv: list[str]) -> int:
    argv = [a for a in argv if a != "report"]          # `nova decider report` and `nova decider` are the same
    path = Path(argv[0]).expanduser() if argv else log_path()
    rows = read(path)
    if not rows:
        print(f"No shadow log yet at {path}. It fills as Nova routes short requests with decider.mode shadow "
              "and as it asks the quick intent question (decider.intent).")
        return 0
    print(report(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
