#!/usr/bin/env python3
"""Nova's CI gate: the unit tests, the offline benches, and a compare with the saved baselines.

    .venv/bin/python -I scripts/ci_gate.py                  # tests + speed + busy screen + end of speech
    .venv/bin/python -I scripts/ci_gate.py --live           # also the native-app live bench (needs Accessibility)
    .venv/bin/python -I scripts/ci_gate.py --skip-tests --runs 5
    .venv/bin/python -I scripts/ci_gate.py --update-baselines   # save this run as the new baselines

Port of Freefall's merge gate (scripts/ci/gate.py: small checks, one line per problem, exit 1 on
any problem) for Nova's benches. It runs on a developer's Mac, where timings can be compared; the tests of a pull
request run in .github/workflows/ci.yml.

Safe on a developer's Mac: nothing here posts real input (the benches hard-block it, and the live
AX tests stay off: NOVA_AX_LIVE is removed from the test environment), nothing starts, stops or
restarts Nova, and no model is called.

Exit code 0 when every check that ran passed, 1 otherwise. A regression is a timing more than
--pct percent and --floor-ms slower than its baseline (p95: twice the percent), a lower success
rate, more cut-offs or no-ends, or more frames sent to the model (bench/benchlib.py, compare()).
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bench"))
import benchlib  # noqa: E402

PY = str(ROOT / ".venv" / "bin" / "python")
if not Path(PY).exists():
    PY = sys.executable

# (check name, bench script, extra args, baseline name)
BENCHES = (
    ("speed bench", "bench/speed_bench.py", [], "speed"),
    ("busy-screen bench", "bench/speed_bench.py", ["--busy-screen"], "busy"),
    ("end-of-speech bench", "bench/speed_bench.py", ["--replay"], "replay"),
)
LIVE = ("live bench", "bench/live_bench.py", [], "live")
CONFLICT_MARKER = re.compile(r"^(<{7}|\|{7}|>{7})(?: |$)")
SKIP_DIRS = {".venv", "__pycache__", ".git", "node_modules", "results", ".build", "build"}
TEXT_SUFFIXES = {".py", ".md", ".json", ".sh", ".swift", ".txt", ".toml", ".yml", ".yaml", ".html", ".js", ".css"}


def env() -> dict:
    e = dict(os.environ)
    e.pop("NOVA_AX_LIVE", None)            # live AX tests would post events to a fixture window: keep them off
    e["PYTHONDONTWRITEBYTECODE"] = "1"
    return e


def run(cmd: list[str], timeout: float) -> tuple[int, str, float]:
    t = time.time()
    try:
        p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=timeout, env=env())
        return p.returncode, p.stdout + p.stderr, time.time() - t
    except subprocess.TimeoutExpired:
        return -1, "timed out", time.time() - t


def tests_check(timeout: float) -> dict:
    code, out, secs = run([PY, "-m", "pytest", "tests", "-q", "-p", "no:randomly"], timeout)
    last = [ln for ln in out.splitlines() if re.search(r"\d+ (passed|failed|error)", ln)][-1:] or [out.strip()[-200:]]
    failed = re.findall(r"^FAILED (\S+)", out, re.M)
    detail = last[0].strip("= ") + f", {secs:.0f} s"
    if failed:
        detail += "; failed: " + ", ".join(failed[:8]) + (" ..." if len(failed) > 8 else "")
    return {"name": "unit tests", "ok": code == 0, "detail": detail, "failed": failed}


def conflicts_check() -> dict:
    """Freefall gate.py `conflicts`: no merge-conflict markers in any text file of the tree."""
    problems = []
    for p in ROOT.rglob("*"):
        if any(part in SKIP_DIRS for part in p.relative_to(ROOT).parts) or not p.is_file() or p.is_symlink():
            continue
        if p.suffix not in TEXT_SUFFIXES:
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for i, line in enumerate(text.splitlines(), start=1):
            if CONFLICT_MARKER.match(line):
                problems.append(f"{p.relative_to(ROOT)}:{i}")
    return {"name": "conflict markers", "ok": not problems,
            "detail": ("none" if not problems else ", ".join(problems[:5]) + (" ..." if len(problems) > 5 else ""))}


def bench_check(name: str, script: str, extra: list[str], baseline: str, runs: int, pct: float, floor: float,
                update: bool, timeout: float) -> dict:
    base_path = benchlib.BASELINES / f"{baseline}.json"
    with tempfile.TemporaryDirectory() as d:
        out_json = Path(d) / "result.json"
        cmd = [PY, "-I", script, "--runs", str(runs), "--json", str(out_json), *extra]
        if "--replay" not in extra and "live_bench" not in script:
            cmd += ["--label", f"gate-{baseline}"]
        code, out, secs = run(cmd, timeout)
        cur = benchlib.load(out_json)
    if cur is None:
        tail = " | ".join(out.strip().splitlines()[-3:])[:300]
        return {"name": name, "ok": False, "detail": f"the bench did not finish (exit {code}): {tail}"}
    if update:
        benchlib.save(cur, base_path)
        return {"name": name, "ok": True, "detail": f"baseline saved to bench/baselines/{baseline}.json, {secs:.0f} s"}
    base = benchlib.load(base_path)
    if base is None:
        return {"name": name, "ok": True, "skipped": True,
                "detail": f"no baseline bench/baselines/{baseline}.json (run with --update-baselines)"}
    res = benchlib.compare(base["summary"], cur["summary"], pct, floor)
    detail = f"{secs:.0f} s, vs baseline of {base.get('date', '?')}"
    if res["regressions"]:
        detail += "; slower or worse: " + "; ".join(res["regressions"][:6]) + (" ..." if len(res["regressions"]) > 6 else "")
    if res["improvements"]:
        detail += "; better: " + "; ".join(res["improvements"][:3])
    return {"name": name, "ok": not res["regressions"], "detail": detail, **res}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--runs", type=int, default=10, help="runs per scenario for the speed and busy benches")
    ap.add_argument("--replay-runs", type=int, default=30, help="runs per audio for the end-of-speech bench")
    ap.add_argument("--live-runs", type=int, default=3)
    ap.add_argument("--pct", type=float, default=benchlib.PCT, help="percent slower that counts as a regression")
    ap.add_argument("--floor-ms", type=float, default=benchlib.FLOOR_MS, help="and at least this many ms slower")
    ap.add_argument("--skip-tests", action="store_true")
    ap.add_argument("--live", action="store_true", help="also the native-app live bench (offscreen fixture, AX only)")
    ap.add_argument("--update-baselines", action="store_true")
    args = ap.parse_args(argv)
    checks = []
    if not args.skip_tests:
        print("running the unit tests ...", flush=True)
        checks.append(tests_check(900))
    checks.append(conflicts_check())
    benches = list(BENCHES) + ([LIVE] if args.live else [])
    for name, script, extra, baseline in benches:
        runs = args.replay_runs if "--replay" in extra else (args.live_runs if baseline == "live" else args.runs)
        print(f"running the {name} ({runs} runs) ...", flush=True)
        checks.append(bench_check(name, script, extra, baseline, runs, args.pct, args.floor_ms,
                                  args.update_baselines, 1500))
    code, text = benchlib.gate_decision(checks)
    print()
    print(text)
    return code


if __name__ == "__main__":
    sys.exit(main())
