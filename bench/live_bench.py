"""Nova live bench on a native app. Port of Freefall's `freefall bench live` (src/freefall/bench_live.py).

    .venv/bin/python -I bench/live_bench.py                 # 10 runs, quiet and busy fixture
    .venv/bin/python -I bench/live_bench.py --runs 3 --modes quiet
    .venv/bin/python -I bench/live_bench.py --save-baseline live

Each run: a fresh fixture app (bench/fixture_app.py, Freefall's FixtureApp in PyObjC: a search
field, a Search button, a result label, three results and an "opened" label). Its window is
borderless, fully transparent, placed far off every screen, ignores the mouse, and the process is
prohibited from activating, so it never takes focus and never shows on the user's screen. The
front app is checked when the fixture is up and after every run; if the fixture ever became the
front app, the bench stops.

The spoken request (bench/fixtures/voice/live-request.wav, macOS `say` with Freefall's text and its
800 ms pause) goes in real time through Nova's real Listener. Nova reads the app when speech
starts, waits for the early transcript, and the
model is a scripted stand-in with Freefall's latency that reads the app's view (Nova's own
Accessibility read and text format) and picks element ids, like Freefall's fake:fixture planner.
Every action goes to the fixture over Accessibility only:

  focus the field      axact.press (AXFocused)
  type "Jev"           axact.set_text (AXSelectedText or AXValue, read back)
  press Return         AXConfirm on the field
  open result 2        axact.press (AXPress)

Real mouse and keyboard posting is hard-blocked in this process (Quartz CGEventPost and
CGEventPostToPid raise). A step that could only be done with posted input is not run: it is
listed as dry-run in the output, with the reason. Completion is verified independently by
reading the fixture's labels over Accessibility.

Clocks (monotonic, ms):
  speech start / end   first and last voiced 20 ms of the WAV as it was fed
  first action         the first acting AX call returned ok
  verified             the opened label reads "Opened Jev result 2"
And for the first action, where its time went:
  view read -> model response, model response -> AX call made, AX call made -> it returned ok.
"""
from __future__ import annotations

import argparse
import random
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "bench"))
import benchlib  # noqa: E402
import speed_bench as sb  # noqa: E402

WAV = sb.FIX / "live-request.wav"
REQUEST_TEXT = "Search for Jev, J E V. Then open the second result."
EXPECT_SEARCH = "Results for Jev"
EXPECT_OPEN = "Opened Jev result 2"
MODES = ("quiet", "busy")
POLL_S = 0.01            # label reads while waiting (Freefall polls `freefall read` every 50 ms)


def front_app() -> tuple[str, int]:
    """The frontmost app as LaunchServices sees it (name, pid); never cached in this process."""
    try:
        asn = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True, timeout=5).stdout.strip()
        out = subprocess.run(["lsappinfo", "info", "-only", "name", "-only", "pid", asn], capture_output=True,
                             text=True, timeout=5).stdout
        name = out.split('"LSDisplayName"="', 1)[1].split('"', 1)[0] if "LSDisplayName" in out else ""
        pid = int(out.split('"pid"=', 1)[1].split()[0]) if '"pid"=' in out else -1
        return name, pid
    except Exception:
        return "", -1


def voiced_span(pcm: np.ndarray, threshold_db: float = -40.0) -> tuple[float, float]:
    """(first, last) voiced second, from 20 ms RMS frames (Freefall bench_live.voiced_span)."""
    step = sb.RATE // 50
    first, end = None, 0.0
    for i in range(0, len(pcm), step):
        seg = pcm[i:i + step].astype(np.float64)
        rms = float(np.sqrt(np.mean(seg ** 2))) / 32768 if len(seg) else 0.0
        if rms > 0 and 20 * np.log10(rms) > threshold_db:
            if first is None:
                first = i / sb.RATE
            end = (i + len(seg)) / sb.RATE
    return (first or 0.0, end or len(pcm) / sb.RATE)


def ensure_wav() -> Path:
    if not WAV.exists():
        aiff = WAV.with_suffix(".aiff")
        subprocess.run(["say", "-o", str(aiff), "Search for Jev, J E V. [[slnc 800]] Then open the second result."],
                       check=True)
        subprocess.run(["afconvert", "-f", "WAVE", "-d", f"LEI16@{sb.RATE}", "-c", "1", str(aiff), str(WAV)], check=True)
        aiff.unlink(missing_ok=True)
    return WAV


# ------------------------------------------------------------------ the fixture
class Fixture:
    def __init__(self, busy: bool):
        self.proc = subprocess.Popen([sys.executable, "-I", str(ROOT / "bench" / "fixture_app.py"), "--seconds", "90"]
                                     + (["--busy"] if busy else []),
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        line = self.proc.stdout.readline().strip()
        if not line.startswith("READY"):
            raise RuntimeError(f"the fixture did not start: {line!r}")
        self.pid = int(line.split()[1])
        for _ in range(100):
            if self.label("Nothing opened"):
                return
            time.sleep(0.02)
        raise RuntimeError("the fixture's window is not readable over Accessibility (permission for this terminal?)")

    def elements(self) -> list[dict]:
        from novakit.hands import axtable
        return list(axtable.elements(max_items=90, app_pid=self.pid, focused_window_only=True, max_nodes=2500))

    def label(self, text: str) -> bool:
        return any(e["role"] == "AXStaticText" and e.get("title") == text for e in self.elements())

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(5)
        except Exception:
            self.proc.kill()


# ------------------------------------------------------------------ the scripted model
def plan(turn: int, els: list[dict]) -> list[dict]:
    """What the model would answer after reading the view: element ids, Freefall's two turns."""
    if turn == 0:
        field = next((e for e in els if e["role"] == "AXTextField"), None)
        if field is None:
            return []
        return [{"do": "focus", "id": field["id"]}, {"do": "type", "id": field["id"], "text": "Jev"},
                {"do": "confirm", "id": field["id"]}]
    second = next((e for e in els if e["role"] == "AXButton" and e.get("title") == "Jev result 2"), None)
    return [{"do": "press", "id": second["id"]}] if second else []


def run_step(s: dict) -> tuple[bool, str]:
    """One step over Accessibility only. Returns (ok, how). Anything that would post input raises
    in the guard and comes back as a dry-run."""
    from novakit.hands import ax, axact, axtable
    try:
        if s["do"] in ("focus", "press"):
            return axact.press(s["id"]), "ax-focus" if s["do"] == "focus" else "ax-press"
        if s["do"] == "type":
            return axact.set_text(s["id"], s["text"]), "ax-set-text"
        if s["do"] == "confirm":
            # Nova's background_key confirms only on the app's focused element; this window is never
            # key, so it would fall back to posted key events. AXConfirm on the field itself instead.
            got = axtable.lookup(s["id"])
            return (got is not None and ax.perform(got[0], "AXConfirm")), "ax-confirm"
    except RuntimeError as e:
        if "never posts real input" in str(e):
            return False, "dry-run: needs posted input"
        raise
    return False, "dry-run: no Accessibility way to do this step"


def run_one(mode: str, i: int, pcm: np.ndarray, span, args, rng: random.Random) -> dict:
    from novakit.hands import axtable, fasthands

    r: dict = {"mode": mode, "run": i, "ok": False, "notes": [], "dry_run": [], "steps": [], "frames_to_model": 0,
               "model_calls": 0, "focus_changed": False}
    before = front_app()
    fx = Fixture(busy=(mode == "busy"))
    try:
        now = front_app()
        if now[1] == fx.pid:
            r["focus_changed"] = True
            r["notes"].append(f"the fixture became the front app when it started ({before[0]} before)")
            return r
        stt = sb.StandInSTT(REQUEST_TEXT, args.stt_ms * rng.uniform(1 - args.jitter, 1 + args.jitter) / 1000)
        lis, audio, events = sb.make_listener(rng, args.silence)
        lis.early = stt.transcribe
        pre: dict = {}

        def speech_start():
            def read():
                els = fx.elements()
                pre["els"], pre["t"] = els, time.monotonic()
            pre["thread"] = threading.Thread(target=read, daemon=True)
            pre["thread"].start()

        lis.on_speech_start = speech_start
        threading.Thread(target=lis.run, daemon=True).start()
        frames = sb.to_frames(np.concatenate([pcm + sb.noise(len(pcm), rng), sb.noise(int(sb.RATE * 2.0), rng)]))
        t0 = time.monotonic()
        r_speech_start, r_speech_end = t0 + span[0], t0 + span[1]
        ev, splits = None, 0
        for k, f in enumerate(frames):
            audio.mic.ready.acquire()
            while not events.empty():
                got = events.get()
                if k * sb.FRAME / sb.RATE >= span[1]:
                    ev = got
                    break
                splits += 1
            if ev is not None:
                break
            time.sleep(max(0.0, t0 + (k + 1) * sb.FRAME / sb.RATE - time.monotonic()))
            audio.mic.q.put(f)
        audio.mic.q.put(None)
        if splits:
            r["notes"].append(f"Nova's {args.silence:g} s silence split the request {splits} time(s) at the pause")
        r["splits"] = splits
        if ev is None:
            r["notes"].append("the Listener never ended the request")
            return r
        t_end = time.monotonic()
        _, utter, during, spec = ev
        text = spec["text"] if (spec is not None and spec["done"].wait(sb.SPEC_WAIT_S) and spec["text"]) else None
        text = text or stt.transcribe(utter)
        t_text = time.monotonic()
        if pre.get("thread"):
            pre["thread"].join(2.0)
        els, frame_t = pre.get("els") or fx.elements(), pre.get("t") or time.monotonic()
        first = None
        search_done = verified = None
        for turn in range(2):
            view = axtable.format_ax({"name": "FixtureApp", "window_title": ""}, els, None)
            r.setdefault("view_chars", 0)
            r["view_chars"] += len(view)
            time.sleep(args.ttft_ms * rng.uniform(1 - args.jitter, 1 + args.jitter) / 1000)
            r["model_calls"] += 1
            decided = time.monotonic()
            steps = plan(turn, els)
            if not steps:
                r["notes"].append(f"turn {turn + 1}: the target was not in the view")
                break
            for s in steps:
                posted = time.monotonic()
                ok, how = run_step(s)
                acked = time.monotonic()
                r["steps"].append({"turn": turn + 1, "do": s["do"], "via": how, "ok": bool(ok),
                                   "call_ms": round((acked - posted) * 1000, 1)})
                if how.startswith("dry-run"):
                    r["dry_run"].append(f"{s['do']}: {how}")
                    continue
                if not ok:
                    r["notes"].append(f"{s['do']} failed")
                    break
                if first is None:
                    first = (frame_t, decided, posted, acked)
            want = EXPECT_SEARCH if turn == 0 else EXPECT_OPEN
            deadline = time.monotonic() + args.timeout
            while time.monotonic() < deadline:
                if fx.label(want):
                    if turn == 0:
                        search_done = time.monotonic()
                    else:
                        verified = time.monotonic()
                    break
                time.sleep(POLL_S)
            seen_at = search_done if turn == 0 else verified
            if r["steps"] and seen_at is not None:
                r["steps"][-1]["seen_ms"] = round((seen_at - acked) * 1000, 1)   # last AX call -> label shows it
            if (turn == 0 and search_done is None) or (turn == 1 and verified is None):
                r["notes"].append(f"turn {turn + 1}: the app never showed {want!r}")
                break
            fasthands.FastHands.settle(None)            # Nova lets the app update, then reads it again
            els, frame_t = fx.elements(), time.monotonic()
        now = front_app()
        if now[1] == fx.pid:
            r["focus_changed"] = True
            r["notes"].append(f"the fixture became the front app during the run ({before[0]} before)")
        elif now != before:
            r["notes"].append(f"the user switched from {before[0]} to {now[0]} during the run (not the bench)")

        def ms(a, b):
            return None if a is None or b is None else round((b - a) * 1000)

        r.update(ok=verified is not None, speech_start=r_speech_start - t0, speech_end=r_speech_end - t0,
                 endpoint_ms=ms(r_speech_end, t_end), transcript_ms=ms(r_speech_end, t_text),
                 search_ms=ms(r_speech_end, search_done))
        if first:
            r.update(end_to_first_ms=ms(r_speech_end, first[3]), start_to_first_ms=ms(r_speech_start, first[3]),
                     frame_to_decided_ms=ms(first[0], first[1]), decided_to_posted_ms=ms(first[1], first[2]),
                     posted_to_acked_ms=ms(first[2], first[3]))
            if verified:
                r["action_to_verified_ms"] = ms(first[3], verified)
        if verified:
            r["end_to_verified_ms"] = ms(r_speech_end, verified)
        return r
    finally:
        fx.close()


def step_table(runs: list[dict]) -> str:
    rows = ["| mode | step | via | AX call ms median / p95 (n) |", "|---|---|---|---:|"]
    seen = {}
    for r in runs:
        for s in r.get("steps", []):
            seen.setdefault((r["mode"], s["turn"], s["do"], s["via"]), []).append(s["call_ms"])
    for (mode, turn, do, via), xs in seen.items():
        rows.append(f"| {mode} | {turn}. {do} | {via} | {benchlib.spread(xs)} |")
    return "\n".join(rows)


def parse(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--modes", default="quiet,busy", help="quiet, busy (a ticker label changes every 250 ms)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--silence", type=float, default=0.5)
    ap.add_argument("--stt-ms", type=float, default=300)
    ap.add_argument("--ttft-ms", type=float, default=1200)
    ap.add_argument("--jitter", type=float, default=0.15)
    ap.add_argument("--timeout", type=float, default=5.0, help="seconds to wait for the app to show each result")
    ap.add_argument("--pause", type=float, default=0.3, help="seconds between runs")
    ap.add_argument("--json")
    ap.add_argument("--save-baseline", metavar="NAME")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    args = parse(argv)
    sb.block_real_input()
    from novakit.hands import ax
    if not ax.trusted():
        print("Accessibility permission is missing for this terminal: the live bench cannot read the fixture.")
        return 2
    modes = [m.strip() for m in args.modes.split(",") if m.strip()]
    if bad := [m for m in modes if m not in MODES]:
        print(f"unknown mode {bad[0]!r} ({', '.join(MODES)})")
        return 2
    pcm = sb.read_wav(ensure_wav())
    span = voiced_span(pcm)
    print(f"request: {WAV.name} ({len(pcm) / sb.RATE:.2f} s, voiced {span[0]:.2f}-{span[1]:.2f} s)")
    print(f"front app at start: {front_app()[0]}")
    rng = random.Random(args.seed)
    runs: list[dict] = []
    stopped = None
    with tempfile.TemporaryDirectory():
        for i in range(1, args.runs + 1):
            for mode in modes:
                try:
                    r = run_one(mode, i, pcm, span, args, rng)
                except Exception as exc:
                    r = {"mode": mode, "run": i, "ok": False, "notes": [f"{type(exc).__name__}: {exc}"[:300]],
                         "dry_run": [], "steps": []}
                runs.append(r)
                print(f"{mode:<6} run {i:>2}: {'OK ' if r['ok'] else 'FAIL'} end->act {benchlib._fmt(r.get('end_to_first_ms'))} ms, "
                      f"act->verified {benchlib._fmt(r.get('action_to_verified_ms'))} ms, "
                      f"end->verified {benchlib._fmt(r.get('end_to_verified_ms'))} ms, "
                      f"view->decided {benchlib._fmt(r.get('frame_to_decided_ms'))} ms, "
                      f"AX call {benchlib._fmt(r.get('posted_to_acked_ms'))} ms, splits {r.get('splits', 0)}", flush=True)
                for n in r.get("notes", []):
                    print(f"           {n[:220]}")
                if r.get("focus_changed"):
                    stopped = f"{mode} run {i}: the front app changed"
                    break
                time.sleep(args.pause)
            if stopped:
                print(f"STOPPED: {stopped}. Nothing more runs.")
                break
    summary = benchlib.live_summary(runs)
    print()
    print(benchlib.live_table(runs))
    print()
    print(step_table(runs))
    dry = sorted({d for r in runs for d in r.get("dry_run", [])})
    print("\nDry-run steps (not executed): " + ("; ".join(dry) if dry else "none"))
    saved = {k: v for k, v in vars(args).items() if k not in ("json", "save_baseline")}
    doc = benchlib.record("live", saved, runs, summary)
    raw = benchlib.save(doc, benchlib.RESULTS / "live-result.json")
    if args.json:
        benchlib.save(doc, Path(args.json))
    if args.save_baseline:
        print(f"baseline saved: {benchlib.save(doc, benchlib.BASELINES / f'{args.save_baseline}.json')}")
    print(f"raw results: {raw}")
    if stopped:
        return 3
    return 0 if runs and all(r["ok"] for r in runs) else 1


if __name__ == "__main__":
    sys.exit(main())
