"""The pure parts of the speed, end-of-speech, busy-screen and live benches and the CI gate:
statistics, tables, the baseline compare and the gate decision, with fakes. No screen, no real
input, no model."""
import random
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bench"))
sys.path.insert(0, str(ROOT / "scripts"))

import benchlib  # noqa: E402
import ci_gate  # noqa: E402
import live_bench  # noqa: E402
import speed_bench  # noqa: E402


# ------------------------------------------------------------------ statistics
def test_pct_is_linear_interpolation_like_freefall():
    assert benchlib.pct([], 0.5) is None
    assert benchlib.pct([None, 5], 0.5) == 5
    assert benchlib.pct([1, 2, 3, 4], 0.5) == 2.5
    assert benchlib.pct([10, 20], 0.95) == pytest.approx(19.5)


def test_p95_is_nearest_rank_and_median_skips_none():
    assert benchlib.p95(list(range(1, 11))) == 10          # under 20 runs: the slowest
    assert benchlib.p95(list(range(1, 21))) == 19
    assert benchlib.median([3, None, 1, 2]) == 2
    assert benchlib.spread([None, None]) == "-"
    assert benchlib.spread([100, 200, 300]) == "200 / 300 (3)"


def run(ok=True, **ms):
    base = {k: None for _, k in benchlib.COLUMNS}
    base.update(ms)
    return dict(base, ok=ok, model_turns=1, frames_to_model=0)


def test_speed_summary_and_table():
    results = {"search": [run(endpoint_ms=380, done_ms=1000), run(endpoint_ms=400, done_ms=1200, ok=False)]}
    s = benchlib.speed_summary(results)["search"]
    assert s["ok"] == 1 and s["runs"] == 2
    assert s["endpoint_ms"]["p50"] == 390 and s["answer_ms"]["p50"] is None
    table = benchlib.speed_table(results)
    assert "| search | 390 / 399 |" in table and "| 1/2 |" in table
    assert table.splitlines()[0].startswith("| scenario | endpoint p50 / p95 | transcript")


def test_replay_summary_excludes_cut_offs_from_the_timing():
    results = {"pause": [{"endpoint_ms": -300, "cut_off": True, "no_end": False},
                         {"endpoint_ms": 380, "cut_off": False, "no_end": False},
                         {"endpoint_ms": None, "cut_off": False, "no_end": True}]}
    s = benchlib.replay_summary(results)["pause"]
    assert s["endpoint_ms"]["p50"] == 380 and s["cut_off"] == 1 and s["no_end"] == 1
    assert "| pause | 380 / 380 | 1/3 | 1/3 |" in benchlib.replay_table(results)


def test_live_summary_and_table():
    runs = [{"mode": "quiet", "run": 1, "ok": True, "end_to_first_ms": 1600, "dry_run": ["x"]},
            {"mode": "quiet", "run": 2, "ok": False, "end_to_first_ms": 1800, "notes": ["boom"]},
            {"mode": "busy", "run": 1, "ok": True, "end_to_first_ms": 1700}]
    s = benchlib.live_summary(runs)
    assert s["quiet"]["ok"] == 1 and s["quiet"]["failed_runs"] == [2]
    assert s["quiet"]["end_to_first_ms"]["p50"] == 1700
    t = benchlib.live_table(runs)
    assert "| quiet | busy |" in t and "quiet run 2: boom" in t and "| Steps run as dry-run (total) | 1 | 0 |" in t


# ------------------------------------------------------------------ compare
def summ(p50, p95=None, ok=10, runs=10, **extra):
    return {"s": {"done_ms": {"p50": p50, "p95": p95 if p95 is not None else p50, "n": runs}, "ok": ok, "runs": runs,
                  **extra}}


def test_compare_flags_a_slowdown_past_percent_and_floor():
    res = benchlib.compare(summ(1000), summ(1300), pct_limit=20, floor_ms=40)
    assert res["regressions"] and "done p50: 1000 ms before, 1300 ms now" in res["regressions"][0]


def test_compare_ignores_small_numbers_under_the_floor():
    assert not benchlib.compare(summ(100), summ(130), 20, 40)["regressions"]       # +30% but only 30 ms
    assert not benchlib.compare(summ(1000), summ(1150), 20, 40)["regressions"]     # +15%


def test_compare_p95_gets_twice_the_percent():
    assert not benchlib.compare(summ(1000, 1000), summ(1000, 1350), 20, 40)["regressions"]
    assert benchlib.compare(summ(1000, 1000), summ(1000, 1500), 20, 40)["regressions"]


def test_compare_success_drop_and_vanished_timing_and_improvement():
    assert any("success" in r for r in benchlib.compare(summ(1000, ok=10), summ(1000, ok=9), 20, 40)["regressions"])
    gone = benchlib.compare(summ(1000), {"s": {"done_ms": {"p50": None, "p95": None}, "ok": 10, "runs": 10}}, 20, 40)
    assert any("never happened" in r for r in gone["regressions"])
    better = benchlib.compare(summ(1000), summ(500), 20, 40)
    assert not better["regressions"] and better["improvements"]
    # a different number of runs compares rates, not counts
    assert not benchlib.compare(summ(1000, ok=30, runs=30), summ(1000, ok=10, runs=10), 20, 40)["regressions"]


def test_compare_end_of_speech_counts_and_frames():
    b = {"fan": {"endpoint_ms": {"p50": None, "p95": None}, "cut_off": 0, "no_end": 0, "runs": 30}}
    c = {"fan": {"endpoint_ms": {"p50": None, "p95": None}, "cut_off": 0, "no_end": 30, "runs": 30}}
    assert any("no end" in r for r in benchlib.compare(b, c)["regressions"])
    assert any("no end" in r for r in benchlib.compare(c, b)["improvements"])
    f = benchlib.compare(summ(1000, frames_to_model=0.0), summ(1000, frames_to_model=2.0))
    assert any("frames to model" in r for r in f["regressions"])
    assert benchlib.compare(summ(1000), {})["notes"] == ["s: not run this time"]


def test_gate_decision():
    code, text = benchlib.gate_decision([{"name": "unit tests", "ok": True, "detail": "5 passed"},
                                         {"name": "speed bench", "ok": True, "skipped": True}])
    assert code == 0 and text.endswith("gate: PASS") and "speed bench: skipped" in text
    code, text = benchlib.gate_decision([{"name": "speed bench", "ok": False, "detail": "slower"}])
    assert code == 1 and "speed bench: FAIL (slower)" in text and text.endswith("gate: FAIL")


def test_baseline_round_trip(tmp_path):
    doc = benchlib.record("speed", {"runs": 1}, {"a": []}, {"a": {"ok": 0, "runs": 0}})
    p = benchlib.save(doc, tmp_path / "b" / "x.json")
    assert benchlib.load(p)["summary"] == {"a": {"ok": 0, "runs": 0}}
    assert benchlib.load(tmp_path / "missing.json") is None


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
def test_sim_fixture_matches_freefall_behaviour():
    fx = speed_bench.SimFixture()
    assert fx.type("x") and fx.query == ""                   # nothing focused: the keys go nowhere
    assert fx.step({"do": "type", "id": "e1", "text": "Jev"}) and fx.query == "Jev"
    assert fx.step({"do": "click", "id": "e2"}) and fx.result == "Results for Jev"
    assert fx.key("cmd+f") and fx.find_open
    assert fx.scroll() and fx.scrolled == 1
    sc = speed_bench.SCENARIOS["search"]
    assert speed_bench.expected(sc, fx, [])


def test_busy_fixture_ticker_changes_with_the_clock():
    t = [0.0]
    fx = speed_bench.SimFixture(busy=True, busy_ms=250, clock=lambda: t[0])
    first = [e for e in fx.elements() if e["id"] == "e4"][0]["title"]
    t[0] = 0.6
    assert [e for e in fx.elements() if e["id"] == "e4"][0]["title"] != first
    assert all(e["id"] != "e4" for e in speed_bench.SimFixture().elements())


def test_last_voiced_and_frames():
    pcm = np.concatenate([np.zeros(1600, np.int32), np.full(3200, 3000, np.int32), np.zeros(1600, np.int32)])
    assert speed_bench.last_voiced_s(pcm) == pytest.approx(0.3)
    frames = speed_bench.to_frames(pcm)
    assert all(len(f) == speed_bench.FRAME for f in frames) and frames[0].dtype == np.float32
    assert live_bench.voiced_span(pcm) == (pytest.approx(0.1), pytest.approx(0.3))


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
def test_live_plan_picks_ids_from_the_view():
    els = [{"id": "e1", "role": "AXTextField", "title": "Search"}, {"id": "e2", "role": "AXButton", "title": "Search"}]
    steps = live_bench.plan(0, els)
    assert [s["do"] for s in steps] == ["focus", "type", "confirm"] and steps[1]["text"] == "Jev"
    assert live_bench.plan(1, els) == []
    els.append({"id": "e7", "role": "AXButton", "title": "Jev result 2"})
    assert live_bench.plan(1, els) == [{"do": "press", "id": "e7"}]


def test_live_step_that_would_post_input_is_a_dry_run(monkeypatch):
    from novakit.hands import axact

    def blocked(*a, **k):
        raise RuntimeError("the bench never posts real input")

    monkeypatch.setattr(axact, "press", blocked)
    ok, how = live_bench.run_step({"do": "press", "id": "e1"})
    assert not ok and how.startswith("dry-run")
    assert live_bench.run_step({"do": "drag", "id": "e1"}) == (False, "dry-run: no Accessibility way to do this step")
