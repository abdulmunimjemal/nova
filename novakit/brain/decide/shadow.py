"""The local decider's log: one JSON line per quick intent question on a short utterance (novakit/brain/decide/intent.py),
at <Nova data>/decider/shadow.jsonl, and the report on it (`nova decider`).

Each line holds the words, Nova's state, the local answer, and what Nova did in the end (the outcome), as training
data for a tuned smaller model later. No audio is kept. Text goes through the same redaction as Nova's other logs
(novakit/safety/redact.py). The file rotates at decider.log_mb: the previous one is kept as shadow.1.jsonl.

    python -m novakit.brain.decide.shadow [report] [FILE]   the report: labels, speed, how often it decided alone
"""
from __future__ import annotations

import json
import os
import sys
import threading
from collections import Counter
from datetime import datetime
from pathlib import Path

from novakit.core import paths
from novakit.safety import redact

_lock = threading.Lock()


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
    labels = dict(Counter(str(r["intent"].get("label")) for r in got))
    outcomes = dict(Counter(str(r.get("outcome") or "unknown") for r in rows))
    missing = dict(Counter(str(r.get("intent_status") or "unavailable")[:80] for r in rows
                           if not isinstance(r.get("intent"), dict)))
    return {"n": len(rows), "answered": len(got), "labels": labels,
            "ms": [float(r["intent"]["ms"]) for r in got if r["intent"].get("ms") is not None],
            "in_time": sum(int(bool(r.get("in_time"))) for r in rows),
            "alone": sum(int(bool(r.get("alone"))) for r in rows),
            "live": sum(int(r.get("mode") == "live") for r in rows),
            "outcomes": outcomes, "missing": missing}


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
    return "\n".join(intent_report(rows))


def main(argv: list[str]) -> int:
    argv = [a for a in argv if a != "report"]          # `nova decider report` and `nova decider` are the same
    path = Path(argv[0]).expanduser() if argv else log_path()
    rows = read(path)
    if not rows:
        print(f"No log yet at {path}. It fills as Nova asks the quick intent question (decider.intent).")
        return 0
    print(report(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
