"""Pure parts of Nova's speed, end-of-speech, busy-screen and live benches: percentiles, tables,
baselines and the regression compare. No Nova import, no audio, no screen; unit tested in
tests/test_benches.py.

Ported from Freefall: pct() and the speed and end-of-speech tables (scripts/bench_speed.py),
median/p95/spread and the live table (src/freefall/bench_live.py), machine(). Freefall compares
runs by eye in BENCHMARKS.md and has no automatic thresholds; the compare rules here are Nova's
(see compare()).
"""
from __future__ import annotations

import json
import math
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINES = ROOT / "bench" / "baselines"
RESULTS = ROOT / "bench" / "results"

# Regression rule defaults (Nova's own; Freefall has none). A timing regresses when its p50 is more
# than PCT percent slower than the baseline AND slower by more than FLOOR_MS (one 32 ms mic frame
# plus scheduling noise), so tiny numbers cannot trip the gate on jitter alone. p95 gets twice the
# percent: it is the noisiest number.
PCT = 20.0
FLOOR_MS = 40.0

# Speed clocks, in ms from the end of speech (Freefall's COLUMNS).
COLUMNS = (
    ("endpoint", "endpoint_ms"),
    ("transcript", "transcript_ms"),
    ("feedback", "feedback_ms"),
    ("action", "action_ms"),
    ("answer", "answer_ms"),
    ("done", "done_ms"),
)
LIVE_KEYS = (
    "end_to_first_ms",
    "start_to_first_ms",
    "action_to_verified_ms",
    "end_to_verified_ms",
    "frame_to_decided_ms",
    "decided_to_posted_ms",
    "posted_to_acked_ms",
)


# ------------------------------------------------------------------ statistics
def pct(xs, q: float) -> float | None:
    """Linear-interpolated percentile, or None for no values (Freefall bench_speed.pct)."""
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * q
    lo = int(k)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def median(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def p95(xs):
    """Nearest-rank 95th percentile (with under 20 runs: the slowest). Freefall bench_live.p95."""
    xs = sorted(x for x in xs if x is not None)
    return xs[max(0, math.ceil(0.95 * len(xs)) - 1)] if xs else None


def _fmt(v, nd=0):
    if v is None:
        return "-"
    return f"{v:.{nd}f}" if nd else f"{v:.0f}"


def spread(values) -> str:
    """'median / p95 (n)' over the runs that have the value."""
    vs = [v for v in values if v is not None]
    return f"{_fmt(median(vs))} / {_fmt(p95(vs))} ({len(vs)})" if vs else "-"


# ------------------------------------------------------------------ summaries
def speed_summary(results: dict) -> dict:
    """scenario -> {clock: {p50, p95, n}, ok, runs, frames_to_model, model_turns}."""
    out = {}
    for name, runs in results.items():
        row: dict = {"runs": len(runs), "ok": sum(1 for r in runs if r.get("ok"))}
        for _, key in COLUMNS:
            xs = [r.get(key) for r in runs if r.get(key) is not None]
            row[key] = {"p50": _round(pct(xs, 0.5)), "p95": _round(pct(xs, 0.95)), "n": len(xs)}
        row["model_turns"] = round(sum(r.get("model_turns", 0) for r in runs) / max(1, len(runs)), 2)
        row["frames_to_model"] = round(sum(r.get("frames_to_model", 0) for r in runs) / max(1, len(runs)), 2)
        if any("view_changes" in r for r in runs):
            row["view_changes"] = round(sum(r.get("view_changes", 0) for r in runs) / max(1, len(runs)), 2)
        out[name] = row
    return out


def replay_summary(results: dict) -> dict:
    """audio -> {endpoint_ms: {p50, p95, n}, cut_off, no_end, runs}."""
    out = {}
    for name, runs in results.items():
        xs = [r["endpoint_ms"] for r in runs if r.get("endpoint_ms") is not None and not r.get("cut_off")]
        out[name] = {
            "runs": len(runs),
            "endpoint_ms": {"p50": _round(pct(xs, 0.5)), "p95": _round(pct(xs, 0.95)), "n": len(xs)},
            "cut_off": sum(1 for r in runs if r.get("cut_off")),
            "no_end": sum(1 for r in runs if r.get("no_end")),
        }
    return out


def live_summary(runs: list[dict]) -> dict:
    """mode -> {runs, ok, key: {p50 (median), p95 (nearest rank), n}} (Freefall bench_live.summary)."""
    out: dict = {}
    for mode in dict.fromkeys(r["mode"] for r in runs):
        rs = [r for r in runs if r["mode"] == mode]
        row: dict = {"runs": len(rs), "ok": sum(1 for r in rs if r.get("ok")),
                     "failed_runs": [r["run"] for r in rs if not r.get("ok")]}
        for k in LIVE_KEYS:
            vs = [r.get(k) for r in rs if r.get(k) is not None]
            row[k] = {"p50": _round(median(vs)), "p95": _round(p95(vs)), "n": len(vs)}
        out[mode] = row
    return out


def _round(v):
    return None if v is None else round(float(v), 1)


# ------------------------------------------------------------------ tables
def speed_table(results: dict) -> str:
    """p50 / p95 in ms from the end of speech; '-' where the scenario has no such event (Freefall table())."""
    head = ("| scenario | " + " | ".join(f"{c} p50 / p95" for c, _ in COLUMNS)
            + " | model turns | frames to model | success |")
    rows = [head, "|---|" + "---:|" * (len(COLUMNS) + 3)]
    for name, runs in results.items():
        cells = []
        for _, key in COLUMNS:
            xs = [r.get(key) for r in runs if r.get(key) is not None]
            m, p = pct(xs, 0.5), pct(xs, 0.95)
            cells.append("-" if m is None else f"{m:.0f} / {p:.0f}")
        turns = sum(r.get("model_turns", 0) for r in runs) / max(1, len(runs))
        frames = sum(r.get("frames_to_model", 0) for r in runs) / max(1, len(runs))
        ok = sum(1 for r in runs if r.get("ok"))
        rows.append(f"| {name} | " + " | ".join(cells) + f" | {turns:.1f} | {frames:.1f} | {ok}/{len(runs)} |")
    return "\n".join(rows)


def replay_table(results: dict, tail_s: float = 3.0) -> str:
    rows = [f"| audio | endpoint p50 / p95 | cut off early | no end within {tail_s:g} s |", "|---|---:|---:|---:|"]
    for name, runs in results.items():
        xs = [r["endpoint_ms"] for r in runs if r.get("endpoint_ms") is not None and not r.get("cut_off")]
        m, p = pct(xs, 0.5), pct(xs, 0.95)
        cell = "-" if m is None else f"{m:.0f} / {p:.0f}"
        cut = sum(1 for r in runs if r.get("cut_off"))
        never = sum(1 for r in runs if r.get("no_end"))
        rows.append(f"| {name} | {cell} | {cut}/{len(runs)} | {never}/{len(runs)} |")
    return "\n".join(rows)


def live_table(runs: list[dict]) -> str:
    modes = list(dict.fromkeys(r["mode"] for r in runs))

    def rate(rs):
        return f"{sum(1 for r in rs if r.get('ok'))}/{len(rs)} ({100 * sum(1 for r in rs if r.get('ok')) / len(rs):.0f}%)" \
            if rs else "-"

    rows = [
        ("Runs verified (success rate)", rate),
        ("Speech end -> first action (ms), median / p95 (n)", lambda rs: spread(r.get("end_to_first_ms") for r in rs)),
        ("Speech start -> first action (ms), median / p95 (n)", lambda rs: spread(r.get("start_to_first_ms") for r in rs)),
        ("First action -> verified (ms), median / p95 (n)", lambda rs: spread(r.get("action_to_verified_ms") for r in rs)),
        ("Speech end -> verified (ms), median / p95 (n)", lambda rs: spread(r.get("end_to_verified_ms") for r in rs)),
        ("First action: view read -> model response (ms)", lambda rs: spread(r.get("frame_to_decided_ms") for r in rs)),
        ("First action: model response -> AX call made (ms)", lambda rs: spread(r.get("decided_to_posted_ms") for r in rs)),
        ("First action: AX call made -> returned ok (ms)", lambda rs: spread(r.get("posted_to_acked_ms") for r in rs)),
        ("Frames to the model per run", lambda rs: _fmt(median(r.get("frames_to_model", 0) for r in rs), 1)),
        ("Model calls per run", lambda rs: _fmt(median(r.get("model_calls", 0) for r in rs), 1)),
        ("Steps run as dry-run (total)", lambda rs: str(sum(len(r.get("dry_run", [])) for r in rs))),
        ("Runs where the front app changed", lambda rs: str(sum(1 for r in rs if r.get("focus_changed")))),
    ]
    lines = ["| Over runs (median unless stated) | " + " | ".join(modes) + " |", "|---|" + "---:|" * len(modes)]
    for name, fn in rows:
        lines.append(f"| {name} | " + " | ".join(fn([r for r in runs if r["mode"] == m]) for m in modes) + " |")
    failed = [f"{r['mode']} run {r['run']}: {'; '.join(r.get('notes', []))[:160] or 'not verified'}"
              for r in runs if not r.get("ok")]
    if failed:
        lines += ["", "Failed runs (all kept in the results file):"] + [f"  {f}" for f in failed]
    return "\n".join(lines)


# ------------------------------------------------------------------ files
def machine() -> str:
    chip = ""
    if sys.platform == "darwin":
        try:
            chip = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True,
                                  timeout=5).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            chip = ""
    return (f"{chip or platform.processor() or platform.machine()}, {platform.system()} {platform.release()}, "
            f"Python {platform.python_version()}")


def record(kind: str, args: dict, results, summary: dict) -> dict:
    return {"kind": kind, "args": args, "machine": machine(), "date": time.strftime("%Y-%m-%d"),
            "summary": summary, "results": results}


def save(doc: dict, path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=1, default=str))
    return path


def load(path: Path) -> dict | None:
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------ compare
def _timing_keys(row: dict) -> list[str]:
    return [k for k, v in row.items() if isinstance(v, dict) and "p50" in v]


def compare(base: dict, cur: dict, pct_limit: float = PCT, floor_ms: float = FLOOR_MS) -> dict:
    """Compare two summaries (same kind). Returns {"regressions": [...], "improvements": [...], "notes": [...]}.

    Regressions: a timing's p50 more than pct_limit percent and floor_ms slower; its p95 more than
    2 x pct_limit percent and floor_ms slower; a timing the baseline had that no longer happens; fewer
    successful runs (as a share of runs); more cut-offs or more runs with no end. A scenario missing
    from the current run is a note, not a regression (the gate may run a subset)."""
    regs, better, notes = [], [], []
    for name, b in base.items():
        c = cur.get(name)
        if c is None:
            notes.append(f"{name}: not run this time")
            continue
        for key in _timing_keys(b):
            bv, cv = b[key], c.get(key) or {}
            label = key.removesuffix("_ms")
            for q, lim in (("p50", pct_limit), ("p95", 2 * pct_limit)):
                bx, cx = bv.get(q), cv.get(q)
                if bx is None:
                    continue
                if cx is None:
                    if q == "p50":
                        regs.append(f"{name} {label}: {bx:.0f} ms before, never happened now")
                    continue
                if cx > bx * (1 + lim / 100) and cx - bx > floor_ms:
                    regs.append(f"{name} {label} {q}: {bx:.0f} ms before, {cx:.0f} ms now "
                                f"(+{(cx - bx) / bx * 100 if bx else 100:.0f}%)")
                elif q == "p50" and cx < bx * (1 - lim / 100) and bx - cx > floor_ms:
                    better.append(f"{name} {label} p50: {bx:.0f} ms before, {cx:.0f} ms now")
            if bv.get("p50") is None and cv.get("p50") is not None and key != "endpoint_ms":
                notes.append(f"{name} {label}: newly happens ({cv['p50']:.0f} ms)")
        if "ok" in b and "runs" in b and b["runs"] and c.get("runs"):
            br, cr = b["ok"] / b["runs"], c.get("ok", 0) / c["runs"]
            if cr < br - 1e-9:
                regs.append(f"{name} success: {b['ok']}/{b['runs']} before, {c.get('ok', 0)}/{c['runs']} now")
            elif cr > br + 1e-9:
                better.append(f"{name} success: {b['ok']}/{b['runs']} before, {c.get('ok', 0)}/{c['runs']} now")
        for k, what in (("cut_off", "cut off early"), ("no_end", "no end")):
            if k in b and c.get("runs"):
                br, cr = b[k] / max(1, b["runs"]), c.get(k, 0) / c["runs"]
                if cr > br + 1e-9:
                    regs.append(f"{name} {what}: {b[k]}/{b['runs']} before, {c.get(k, 0)}/{c['runs']} now")
                elif cr < br - 1e-9:
                    better.append(f"{name} {what}: {b[k]}/{b['runs']} before, {c.get(k, 0)}/{c['runs']} now")
        if "frames_to_model" in b and c.get("frames_to_model", 0) > b["frames_to_model"] + 0.5:
            regs.append(f"{name} frames to model per run: {b['frames_to_model']} before, {c['frames_to_model']} now")
    return {"regressions": regs, "improvements": better, "notes": notes}


def gate_decision(checks: list[dict]) -> tuple[int, str]:
    """checks: [{"name", "ok": bool, "skipped": bool, "detail": str}]. Exit code 0 when every check
    that ran passed, 1 otherwise; and a short plain summary, one line per check."""
    lines, failed = [], False
    for c in checks:
        if c.get("skipped"):
            state = "skipped"
        elif c.get("ok"):
            state = "ok"
        else:
            state, failed = "FAIL", True
        lines.append(f"{c['name']}: {state}" + (f" ({c['detail']})" if c.get("detail") else ""))
    lines.append("gate: " + ("FAIL" if failed else "PASS"))
    return (1 if failed else 0), "\n".join(lines)
