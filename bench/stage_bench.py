"""Nova stage bench: where the time goes, stage by stage, from the end of speech to the first word heard, and in one
screen step. Offline, on recorded audio; the model stage alone calls the real model API.

    .venv/bin/python -I bench/stage_bench.py                          # every stage, 5 runs each
    .venv/bin/python -I bench/stage_bench.py --only ears,voice --runs 8
    NOVA_NO_KEYCHAIN=1 ANTHROPIC_API_KEY=... .venv/bin/python -I bench/stage_bench.py --only model --runs 10

The Brain stages (prompt, model, step) run inside their own temp Nova (bench/isolated.py): none of the owner's data.
The local-model stages (ears, voice) run in a child process outside it, because they read the downloaded speech and
voice models from Nova's folder (nothing else). No microphone, no sound, no screen, no real input. Spoken requests are 16 kHz WAVs made with macOS `say` (never played; bench/fixtures/voice, kept out of
git), with seeded room noise.

Stages (ms; medians and p90 over every run):
  ears      Nova's real Listener fed frame by frame (the last half second of speech and the silence after it in real
            time, like the microphone), with Parakeet, Nova's own speech model on this Mac, as the early transcript.
            end_of_speech: the last voiced 20 ms -> the Listener ends the utterance (the usual silence, no local turn
            model). transcription: Parakeet's own time for the early transcript. text_late: how long the text came
            after the end of the utterance (0: it was ready, the main loop does not wait).
  prompt    the request Nova sends, built by the real Brain (system prompt, tools, history of a few turns): content
            blocks for the words, then Brain.request_kwargs.
  model     Nova's own streamed request (Brain._stream, real system prompt and tools, tools only recorded): to the
            first token, and to the first piece put in the voice queue (first clause or sentence, what the voice
            starts on). Alternated with provider.strict_tools on, the setting as it was before 24 Dec 2026.
  voice     Pocket TTS, voice alba, warm, writing to memory only: to the first piece, and to the second (the player
            holds two pieces before it starts, novakit/voice/speak/player.py), for a first clause and a whole sentence.
  step      one screen step's bookkeeping between the tools finishing and the next request going out (round end,
            notes, the next round's start and queue, request_kwargs), on a running task. Reading the app itself
            (Accessibility) is not measured here: that needs the live Mac.

Results: bench/results/stage-<label>.json and a table on stdout.

    .venv/bin/python -I bench/stage_bench.py --from-log ~/Library/Logs/voice-assistant/nova.log

reads Nova's own clock lines from a log instead (StageClock's "(time in ms" and "(turn waits" lines, StepClock's
"(step time" line) and gives the median and p90 of every part. Nothing is run and no model is called.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import random
import re
import statistics
import sys
import threading
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bench"))
LOCAL = {"ears", "voice"}                    # stages that read the downloaded models: never isolated (see above)
BRAIN = {"prompt", "model", "step", "warm"}
_ONLY = next((a.split("=", 1)[1] if "=" in a else sys.argv[i + 2] for i, a in enumerate(sys.argv[1:])
              if a.startswith("--only")), "ears,prompt,model,voice,step")
if set(_ONLY.split(",")) & BRAIN:
    import isolated  # noqa: E402,F401  (first: every Nova folder into a temp folder)
    from isolated import BOOT, bench_keys, point_at  # noqa: E402

sys.path.insert(0, str(ROOT))
import numpy as np  # noqa: E402

OUT_DIR = ROOT / "bench" / "results"
# Requests a person says to Nova, short to long. Bench content only.
REQUESTS = ["What time is it in Tokyo right now?", "Open the find bar.", "Tell me a joke.",
            "Remind me to call Maya tomorrow at nine.", "How far away is the moon?",
            "Search for flights to Lisbon next Friday in Chrome."]
QUESTIONS = ["hey how are you", "tell me a joke", "who wrote war and peace", "how far away is the moon",
             "any advice for staying focused in the afternoon", "what should I cook tonight", "good morning",
             "what's a good name for a cat"]
REPLY = "It's ten past nine in the evening in Tokyo, so they're just finishing dinner."
CLAUSE = "It's ten past nine in the evening in Tokyo,"


def stats(xs) -> dict:
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return {"n": 0, "median": None, "p90": None}
    return {"n": len(xs), "median": round(statistics.median(xs), 1), "p90": round(xs[min(len(xs) - 1, int(0.9 * len(xs)))], 1)}


# ------------------------------------------------------------------ ears: Listener and Parakeet on recorded speech
def bench_ears(runs: int, seed: int) -> dict:
    import speed_bench as sb
    from novakit.voice.listen.ears import Ears
    ears = Ears()
    clips = []
    for i, text in enumerate(REQUESTS):
        path = sb.FIX / f"stage-{i}.wav"
        if not path.exists():
            sb.say_to_wav(text, path)
        pcm = sb.read_wav(path)
        clips.append((text, pcm, sb.last_voiced_s(pcm)))
    ears.transcribe(np.zeros(16000, dtype=np.float32))              # warm
    turn_fn = None
    mode = os.environ.get("BENCH_TURN", "")              # "" no turn check; "model": the local model; "sure": and sure_ms
    if mode:
        from novakit.brain.decide import local, turn as turn_mod
        d = local.LocalDecider({"decider": {"mode": "off", "intent": "live"}})
        d.warm()
        d.turn("Open Safari", timeout=120)
        sure = float(os.environ.get("BENCH_SURE_MS", "200")) if mode == "sure" else None
        turn_fn = lambda text: turn_mod.silence_ms(d.turn(text), 500, sure)    # noqa: E731
    rng = random.Random(seed)
    rows = []
    for r in range(runs):
        for text, pcm, end_s in clips:
            rows.append(_ears_once(sb, ears, pcm, end_s, rng, turn_fn) | {"request": text, "run": r})
    return {"rows": rows, "end_of_speech": stats([x["end_of_speech"] for x in rows]),
            "transcription": stats([x["transcription"] for x in rows]),
            "text_late": stats([x["text_late"] for x in rows]),
            "words_right": sum(1 for x in rows if x["words_right"]), "of": len(rows)}


def _ears_once(sb, ears, pcm, end_s, rng, turn_fn=None) -> dict:
    lis, audio, events = sb.make_listener(rng, 0.5)
    lis.set_end_of_speech(0.5, float(os.environ.get("BENCH_EARLY_S", "0.19")))   # Nova's defaults (end, early pause)
    marks: dict = {}

    def early(a):
        t = time.monotonic()
        text = ears.transcribe(a)
        marks["stt_ms"] = (time.monotonic() - t) * 1000
        marks["text_at"] = time.monotonic()
        return text
    lis.early = early
    lis.turn = turn_fn
    threading.Thread(target=lis.run, daemon=True).start()
    frames = sb.to_frames(np.concatenate([pcm + sb.noise(len(pcm), rng), sb.noise(int(16000 * 2.0), rng)]))
    anchor, ev = None, None
    for k, f in enumerate(frames):
        start, stop = k * sb.FRAME / 16000, (k + 1) * sb.FRAME / 16000
        audio.mic.ready.acquire()
        if not events.empty():
            ev = events.get()
            if start >= end_s:
                break
            ev = None
        if stop > end_s - 0.5:                        # the last half second of speech onwards: real time
            if anchor is None:
                anchor = (time.monotonic(), start)
                marks["speech_end"] = anchor[0] + (end_s - start)
            time.sleep(max(0.0, anchor[0] + (stop - anchor[1]) - time.monotonic()))
        audio.mic.q.put(f)
    ended = time.monotonic()
    audio.mic.q.put(None)
    spec = ev[3] if ev else None
    text = spec["text"] if spec and spec["done"].wait(2.0) else None
    want = set(w.strip(".,?!").lower() for w in pcm_text(pcm, ears).split())
    return {"end_of_speech": (ended - marks["speech_end"]) * 1000 if ev else None,
            "transcription": marks.get("stt_ms"),
            "text_late": max(0.0, (marks["text_at"] - ended) * 1000) if "text_at" in marks and ev else None,
            "words_right": bool(text) and set(w.strip(".,?!").lower() for w in text.split()) == want}


_TEXTS: dict = {}


def pcm_text(pcm, ears) -> str:
    """What Parakeet hears in the clean clip: the early transcript is checked against it."""
    key = hash(pcm.tobytes())
    if key not in _TEXTS:
        _TEXTS[key] = ears.transcribe(pcm.astype(np.float32) / 32768.0)
    return _TEXTS[key]


# ------------------------------------------------------------------ a Brain in the temp Nova
def make_brain(model: str, settings: dict | None = None):
    from novakit.brain import brain as nova_brain
    from novakit.integrations import mailcal
    from novakit.ui import overlay_state
    point_at(BOOT / "data")
    (BOOT / "data" / "settings.json").write_text(json.dumps({"user": {"name": "Sam"}, "agents": {"actions": False},
                                                             **(settings or {})}))
    args = types.SimpleNamespace(model=model, effort="low", fast=False, key=None)
    b = nova_brain.Brain(args, bench_keys(), overlay_state.NullOverlay())
    b.archive = lambda *a, **k: None
    b.mailcal = mailcal.MailCalendar(google=None, state=b.store, services=None)
    b.run_tool = lambda name, inp: "Not run in this bench."
    b.early_tool = lambda blk, idx, inp, result, cancel: "Not run in this bench."
    b.start_streamed_act = lambda *a, **k: None
    b.feed_streamed_act = lambda *a, **k: None
    return b


def user_turn(words: str) -> dict:
    from novakit.brain import prompts
    return {"role": "user", "content": [{"type": "text", "text": f"[context] {time.strftime('%A %d %B %Y, %H:%M')}"},
                                        {"type": "text", "text": prompts.said_block(words)}]}


def bench_prompt(runs: int, model: str) -> dict:
    b = make_brain(model)
    b.request_kwargs()                                  # the frozen prompt is built once per conversation
    times = []
    for i in range(max(runs, 1) * 10):
        b.history = [user_turn(QUESTIONS[j % len(QUESTIONS)]) if j % 2 == 0 else
                     {"role": "assistant", "content": [{"type": "text", "text": "Sure."}]} for j in range(6)]
        t = time.perf_counter()
        b.history.append(user_turn(QUESTIONS[i % len(QUESTIONS)]))
        b.request_kwargs()
        times.append((time.perf_counter() - t) * 1000)
    return {"build": stats(times)}


# ------------------------------------------------------------------ model: Nova's own streamed request
def bench_model(runs: int, model: str) -> dict:
    b = make_brain(model)
    variants = {"strict tools (before)": True, "now": False}
    rows: dict = {k: [] for k in variants}
    for name, strict in variants.items():               # write the caches first
        _model_once(b, strict, "hello")
    for i in range(runs):
        for name in random.sample(list(variants), len(variants)):
            rows[name].append(_model_once(b, variants[name], QUESTIONS[i % len(QUESTIONS)]))
    return {name: {"first_token": stats([r["first_token"] for r in rs]),
                   "first_piece": stats([r["first_piece"] for r in rs]), "rows": rs} for name, rs in rows.items()}


def bench_warm(runs: int, model: str) -> dict:
    """The turn's first request after a short conversation: with its stable blocks (the front app's view and the
    recent activity, made up here, about 1,300 tokens) new, the same blocks warmed into the cache by a one-token
    request first, and without them. 24 Dec 2026, Haiku, 10 each: 708, 647 and 654 ms median first token."""
    b = make_brain(model)
    rows: dict = {"cold": [], "warmed": [], "without the blocks": []}
    modes = list(rows)
    for i in range(runs * len(modes) + 1):
        mode = modes[i % len(modes)]
        rng = random.Random(i)
        names = ["Inbox", "Reply", "Forward", "Archive", "Delete", "Search", "Compose", "Drafts", "Sent", "Flagged"]
        view = "Mail, window 'Inbox'\n" + "\n".join(f"e{k} {rng.choice(['button', 'row', 'link'])} '{rng.choice(names)} "
                                                      f"{rng.randint(1, 999)}'" for k in range(70))
        activity = "\n".join(f"{rng.choice(['Mail', 'Safari', 'Notes', 'Slack'])}: {rng.choice(names)} {rng.randint(1, 99)}"
                             for _ in range(20))
        stable = [{"type": "text", "text": "The front app right now (ids work with act):\n" + view},
                  {"type": "text", "text": "What Sam had in front of them lately (app: window or page):\n" + activity}]
        b.history = [user_turn(QUESTIONS[j % len(QUESTIONS)]) if j % 2 == 0 else
                     {"role": "assistant", "content": [{"type": "text", "text": "Sure."}]} for j in range(4)]
        if mode == "warmed":                                # the same request up to the blocks, one token, marked
            kw = b.request_kwargs()
            kw.pop("cache_control", None)
            kw["messages"] = kw["messages"] + [{"role": "user", "content": stable[:-1] + [
                {**stable[-1], "cache_control": {"type": "ephemeral"}}]}]
            kw["max_tokens"] = 1
            b.keys.client.beta.messages.create(**kw)
        words = QUESTIONS[i % len(QUESTIONS)]
        lead = [] if mode == "without the blocks" else stable
        b.history = b.history + [{"role": "user", "content": lead + user_turn(words)["content"]}]
        out, result = queue.Queue(), {}
        t0 = time.perf_counter()
        th = threading.Thread(target=b._stream, args=(out, result, threading.Event()), daemon=True)
        th.start()
        while out.get(timeout=120) is not None:
            pass
        th.join(5)
        if i and "first_token_at" in result:                # the first run only writes the conversation's caches
            rows[mode].append((result["first_token_at"] - t0) * 1000)
    return {k: {"first_token": stats(v)} for k, v in rows.items()}


def _model_once(b, strict: bool, words: str) -> dict:
    b.settings.update({"provider.strict_tools": strict})
    b.history = [user_turn(words)]
    out, result = queue.Queue(), {}
    t0 = time.perf_counter()
    th = threading.Thread(target=b._stream, args=(out, result, threading.Event()), daemon=True)
    th.start()
    first_piece = None
    while True:
        s = out.get(timeout=120)
        if s is None:
            break
        if first_piece is None and isinstance(s, str) and s.strip():
            first_piece = (time.perf_counter() - t0) * 1000
    th.join(5)
    req = result.get("request_at", t0)
    u = getattr(result.get("message"), "usage", None)
    return {"first_token": (result["first_token_at"] - req) * 1000 if "first_token_at" in result else None,
            "first_piece": first_piece - (req - t0) * 1000 if first_piece is not None else None,
            "cached": getattr(u, "cache_read_input_tokens", None), "error": result.get("error")}


# ------------------------------------------------------------------ voice: Pocket TTS, files only
def bench_voice(runs: int) -> dict:
    from novakit.voice.speak import pocket
    tts = pocket.PocketVoice()
    if not tts.load():
        return {"skipped": pocket.missing_message()}
    list(tts.stream("Ready.", pocket.DEFAULT_VOICE))      # warm
    out = {}
    for label, text in (("clause", CLAUSE), ("sentence", REPLY)):
        first, second = [], []
        for _ in range(runs):
            t0, n = time.perf_counter(), 0
            for piece in tts.stream(text, pocket.DEFAULT_VOICE):
                if not len(piece):
                    continue
                n += 1
                if n == 1:
                    first.append((time.perf_counter() - t0) * 1000)
                if n == 2:
                    second.append((time.perf_counter() - t0) * 1000)
                    break
        out[label] = {"first_piece": stats(first), "second_piece": stats(second)}
    return out


# ------------------------------------------------------------------ step: between the tools and the next request
def bench_step(runs: int, model: str) -> dict:
    b = make_brain(model)
    b.decider = None
    b.road = None
    task = user_turn("search for flights to Lisbon in Chrome")
    b.history = [task]
    b.begin_run(task["content"])
    b.request_kwargs()
    times, parts = [], {"round_end": [], "notes": [], "round_start": [], "round_queue": [], "request": []}
    for i in range(max(runs, 1) * 10):
        b.history.append({"role": "assistant", "content": [{"type": "tool_use", "id": f"t{i}", "name": "act",
                                                            "input": {"steps": [{"do": "click", "id": "e2"}]}}]})
        b.run.note_dispatch([{"do": "click", "id": "e2"}])
        t = time.perf_counter()
        results = [{"type": "tool_result", "tool_use_id": f"t{i}", "content": "Done: click e2.\n\nNow:\nApp: Chrome\ne1 field Search\ne2 button Search"}]
        marks = [t]
        b.round_end()
        marks.append(time.perf_counter())
        results.extend(b.round_notes())
        b.history.append({"role": "user", "content": results})
        marks.append(time.perf_counter())
        b.round_start()
        marks.append(time.perf_counter())
        b.round_queue(False, False, "", threading.Event(), {})
        marks.append(time.perf_counter())
        b.request_kwargs()
        marks.append(time.perf_counter())
        times.append((marks[-1] - t) * 1000)
        for k, a, z in zip(parts, marks, marks[1:]):
            parts[k].append((z - a) * 1000)
    b.end_run()
    return {"prep": stats(times), **{k: stats(v) for k, v in parts.items()}}


# ------------------------------------------------------------------ report
def table(res: dict) -> str:
    lines = ["| stage | median ms | p90 ms | n |", "|---|---:|---:|---:|"]

    def row(name, s):
        if isinstance(s, dict) and "median" in s:
            lines.append(f"| {name} | {s['median']} | {s['p90']} | {s['n']} |")
    e = res.get("ears") or {}
    for k in ("end_of_speech", "transcription", "text_late"):
        row(f"ears: {k}", e.get(k))
    row("prompt: build", (res.get("prompt") or {}).get("build"))
    for name, m in (res.get("model") or {}).items():
        if isinstance(m, dict):
            row(f"model {name}: first token", m.get("first_token"))
            row(f"model {name}: first piece to the voice", m.get("first_piece"))
    for label, v in (res.get("voice") or {}).items():
        if isinstance(v, dict):
            row(f"voice {label}: first piece", v.get("first_piece"))
            row(f"voice {label}: playback starts (second piece)", v.get("second_piece"))
    for k, s in (res.get("step") or {}).items():
        row(f"step: {k}", s)
    return "\n".join(lines)


CLOCK_LINE = re.compile(r"\((time in ms|turn waits in ms|step time in ms): ([^)]*)\)")


def from_log(path: Path) -> dict:
    """{line kind: {part: [ms, ...]}} from the clock lines of a Nova log."""
    out: dict = {}
    for raw in path.read_text(errors="ignore").splitlines():
        m = CLOCK_LINE.search(raw)
        if not m:
            continue
        for section in m.group(2).split("; "):
            kind = m.group(1)
            if ": " in section:                        # "new prompt in tokens: view 700, said 30"
                kind, section = section.split(": ", 1)
            for part in section.split(", "):
                name, _, value = part.rpartition(" ")
                try:
                    out.setdefault(kind, {}).setdefault(name, []).append(float(value))
                except ValueError:
                    continue
    return out


def log_table(parts: dict) -> str:
    lines = ["| line | part | median | p90 | n |", "|---|---|---:|---:|---:|"]
    for kind, names in parts.items():
        for name, xs in sorted(names.items(), key=lambda kv: -statistics.median(kv[1])):
            s = stats(xs)
            lines.append(f"| {kind} | {name} | {s['median']} | {s['p90']} | {s['n']} |")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from-log", type=Path, help="summarise the clock lines of this Nova log; runs nothing")
    ap.add_argument("--only", default="ears,prompt,model,voice,step")
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--model", default=os.environ.get("NOVA_MODEL", "claude-haiku-5-5"))
    ap.add_argument("--label", default="now")
    a = ap.parse_args(argv)
    if a.from_log:
        print(log_table(from_log(a.from_log.expanduser())))
        return 0
    only = set(a.only.split(","))
    random.seed(a.seed)
    res: dict = {"when": time.strftime("%Y-%m-%d %H:%M"), "runs": a.runs, "model_id": a.model}
    if only & LOCAL and only & BRAIN:                   # the local models in a child process, outside the temp Nova
        import subprocess
        child = OUT_DIR / f"stage-{a.label}-local.json"
        subprocess.run([sys.executable, "-I", __file__, "--only", ",".join(sorted(only & LOCAL)), "--runs", str(a.runs),
                        "--seed", str(a.seed), "--label", f"{a.label}-local"], check=True)
        res.update({k: v for k, v in json.loads(child.read_text()).items() if k in LOCAL})
        only -= LOCAL
    for name, fn in (("ears", lambda: bench_ears(a.runs, a.seed)), ("prompt", lambda: bench_prompt(a.runs, a.model)),
                     ("warm", lambda: bench_warm(a.runs, a.model)),
                     ("model", lambda: bench_model(a.runs, a.model)), ("voice", lambda: bench_voice(a.runs)),
                     ("step", lambda: bench_step(a.runs, a.model))):
        if name in only:
            print(f"-- {name}", flush=True)
            res[name] = fn()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"stage-{a.label}.json"
    out.write_text(json.dumps(res, indent=1, default=str))
    print(table(res))
    print(f"raw results: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
