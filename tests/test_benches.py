"""The pure parts of the speed, end-of-speech, busy-screen and live benches and the CI gate:
statistics, tables, the baseline compare and the gate decision, with fakes. No screen, no real
input, no model."""
import random
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bench"))
sys.path.insert(0, str(ROOT / "scripts"))

import benchlib  # noqa: E402
import ci_gate  # noqa: E402
import live_bench  # noqa: E402
import speed_bench  # noqa: E402


# ------------------------------------------------------------------ statistics
def run(ok=True, **ms):
    base = {k: None for _, k in benchlib.COLUMNS}
    base.update(ms)
    return dict(base, ok=ok, model_turns=1, frames_to_model=0)


def test_replay_summary_excludes_cut_offs_from_the_timing():
    results = {"pause": [{"endpoint_ms": -300, "cut_off": True, "no_end": False},
                         {"endpoint_ms": 380, "cut_off": False, "no_end": False},
                         {"endpoint_ms": None, "cut_off": False, "no_end": True}]}
    s = benchlib.replay_summary(results)["pause"]
    assert s["endpoint_ms"]["p50"] == 380 and s["cut_off"] == 1 and s["no_end"] == 1
    assert "| pause | 380 / 380 | 1/3 | 1/3 |" in benchlib.replay_table(results)


# ------------------------------------------------------------------ compare
def summ(p50, p95=None, ok=10, runs=10, **extra):
    return {"s": {"done_ms": {"p50": p50, "p95": p95 if p95 is not None else p50, "n": runs}, "ok": ok, "runs": runs,
                  **extra}}


def test_compare_flags_a_slowdown_past_percent_and_floor():
    res = benchlib.compare(summ(1000), summ(1300), pct_limit=20, floor_ms=40)
    assert res["regressions"] and "done p50: 1000 ms before, 1300 ms now" in res["regressions"][0]


def test_compare_success_drop_and_vanished_timing_and_improvement():
    assert any("success" in r for r in benchlib.compare(summ(1000, ok=10), summ(1000, ok=9), 20, 40)["regressions"])
    gone = benchlib.compare(summ(1000), {"s": {"done_ms": {"p50": None, "p95": None}, "ok": 10, "runs": 10}}, 20, 40)
    assert any("never happened" in r for r in gone["regressions"])
    better = benchlib.compare(summ(1000), summ(500), 20, 40)
    assert not better["regressions"] and better["improvements"]
    # a different number of runs compares rates, not counts
    assert not benchlib.compare(summ(1000, ok=30, runs=30), summ(1000, ok=10, runs=10), 20, 40)["regressions"]


def test_gate_decision():
    code, text = benchlib.gate_decision([{"name": "unit tests", "ok": True, "detail": "5 passed"},
                                         {"name": "speed bench", "ok": True, "skipped": True}])
    assert code == 0 and text.endswith("gate: PASS") and "speed bench: skipped" in text
    code, text = benchlib.gate_decision([{"name": "speed bench", "ok": False, "detail": "slower"}])
    assert code == 1 and "speed bench: FAIL (slower)" in text and text.endswith("gate: FAIL")


# ------------------------------------------------------------------ the gate, with a fake bench
def test_gate_bench_check_regression_and_missing_baseline(tmp_path, monkeypatch):
    monkeypatch.setattr(benchlib, "BASELINES", tmp_path)
    cur = benchlib.record("speed", {}, {}, summ(1500))

    def fake_run(cmd, timeout):
        benchlib.save(cur, Path(cmd[cmd.index("--json") + 1]))
        return 0, "", 1.0

    monkeypatch.setattr(ci_gate, "run", fake_run)
    r = ci_gate.bench_check("speed bench", "bench/speed_bench.py", [], "speed", 1, 20, 40, False, 10)
    assert r.get("skipped") and "no baseline" in r["detail"]
    benchlib.save(benchlib.record("speed", {}, {}, summ(1000)), tmp_path / "speed.json")
    r = ci_gate.bench_check("speed bench", "bench/speed_bench.py", [], "speed", 1, 20, 40, False, 10)
    assert r["ok"] is False and "slower or worse" in r["detail"]
    r = ci_gate.bench_check("speed bench", "bench/speed_bench.py", [], "speed", 1, 20, 40, True, 10)
    assert r["ok"] and benchlib.load(tmp_path / "speed.json")["summary"] == summ(1500)


def test_gate_keeps_live_ax_tests_off(monkeypatch):
    monkeypatch.setenv("NOVA_AX_LIVE", "1")
    assert "NOVA_AX_LIVE" not in ci_gate.env()
    assert ci_gate.CONFLICT_MARKER.match("<<<<<<< ours") and not ci_gate.CONFLICT_MARKER.match("=======")


# ------------------------------------------------------------------ the simulated app and audio helpers
def test_listener_endpoint_on_a_synthetic_request():
    """Nova's real Listener, fed frame by frame: a tone then room noise ends after --silence."""
    import threading

    rng = random.Random(1)
    lis, audio, events = speed_bench.make_listener(rng, 0.4)
    threading.Thread(target=lis.run, daemon=True).start()
    tone = (3000 * np.sin(np.arange(16000) * 2 * np.pi * 200 / 16000)).astype(np.int32)
    frames = speed_bench.to_frames(np.concatenate([tone, speed_bench.noise(16000, rng)]))
    end = None
    for k, f in enumerate(frames):
        audio.mic.ready.acquire()
        if not events.empty():
            end = k * speed_bench.FRAME / speed_bench.RATE
            break
        audio.mic.q.put(f)
    audio.mic.q.put(None)
    assert end is not None and 0.4 <= end - 1.0 <= 0.4 + 2 * 0.032


# ------------------------------------------------------------------ live bench, without a screen
def test_live_step_that_would_post_input_is_a_dry_run(monkeypatch):
    from novakit.hands import axact

    def blocked(*a, **k):
        raise RuntimeError("the bench never posts real input")

    monkeypatch.setattr(axact, "press", blocked)
    ok, how = live_bench.run_step({"do": "press", "id": "e1"})
    assert not ok and how.startswith("dry-run")
    assert live_bench.run_step({"do": "drag", "id": "e1"}) == (False, "dry-run: no Accessibility way to do this step")
