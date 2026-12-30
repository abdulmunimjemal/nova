"""Time to first audio for each voice path, measured on this Mac.

    .venv/bin/python -I bench/voice_latency.py [--only private,model,live] [--runs 3]

Never uses a real person's audio: the request is a macOS `say` clip written to a file (never played), saved as
bench/fixtures/voice/latency-request.wav. Nothing is posted to any app and Nova is not touched.

private   Parakeet (speech_engines.Engine, warm) on the clip, and Pocket TTS's first piece for a short
          reply (warm), in this process. These are the two on-Mac stages of Private voice.
model     the model's time to first text and to the end of its first sentence, streaming (Anthropic, the
          provider set on this Mac; tiny replies, a fraction of a cent).
live      Gemini Live (gemini-4-live), the key on this Mac: a new session per run, the clip streamed in real
          time then silence; time from the end of speech to the first audio back. OpenAI Realtime is measured
          the same way when an OpenAI key is set (none on this Mac on 16 Dec 2026).

Results: bench/results/voice_latency.json (and printed).
"""
from __future__ import annotations

import argparse
import json
import platform
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

CLIP = ROOT / "bench" / "fixtures" / "voice" / "latency-request.wav"
TEXT = "What time is it in Tokyo right now?"
REPLY = "It's ten past nine in the evening in Tokyo."
OUT = ROOT / "bench" / "results" / "voice_latency.json"


def timed_first(chunks, clock=time.perf_counter) -> tuple[float | None, float, int]:
    """(ms to the first non-empty chunk, ms to the end, chunk count) of any chunk iterator."""
    t0 = clock()
    first, n = None, 0
    for c in chunks:
        if first is None and c is not None and len(c):
            first = (clock() - t0) * 1000
        n += 1
    return first, (clock() - t0) * 1000, n


def make_clip() -> np.ndarray:
    if not CLIP.exists():
        CLIP.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as d:
            aiff = Path(d) / "c.aiff"
            subprocess.run(["/usr/bin/say", "-o", str(aiff), TEXT], check=True, timeout=30)
            subprocess.run(["/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(aiff), str(CLIP)],
                           check=True, timeout=30)
    with wave.open(str(CLIP)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768.0


def med(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs), 1) if xs else None


def bench_private(audio, runs):
    from novakit.voice.listen import engines as speech_engines
    from novakit.voice.speak import pocket
    eng = speech_engines.Engine("auto", "en")
    eng.transcribe(audio)                                  # warm
    stt, text = [], ""
    for _ in range(runs):
        t = time.perf_counter()
        text = eng.transcribe(audio)
        stt.append((time.perf_counter() - t) * 1000)
    t = time.perf_counter()
    tts = pocket.PocketVoice()
    load_ms = (time.perf_counter() - t) * 1000
    list(tts.stream("Ready."))                             # warm
    first, total = [], []
    for _ in range(runs):
        f, tot, _n = timed_first(tts.stream(REPLY, pocket.DEFAULT_VOICE))
        first.append(f)
        total.append(tot)
    return {"stt_engine": getattr(eng, "name", "auto"), "stt_ms": [round(x, 1) for x in stt], "stt_median_ms": med(stt),
            "transcript": text, "clip_s": round(len(audio) / 16000, 2), "tts_load_ms": round(load_ms),
            "tts_first_audio_ms": [round(x, 1) for x in first], "tts_first_audio_median_ms": med(first),
            "tts_full_reply_median_ms": med(total)}


def bench_model(runs, models):
    import anthropic
    from novakit.brain.providers import keys
    k = keys.api_key("anthropic")
    if not k:
        return {"skipped": "no Anthropic key on this Mac"}
    client = anthropic.Anthropic(api_key=k)
    out = {}
    tokens = {"in": 0, "out": 0}
    for model in models:
        firsts, sentences = [], []
        for _ in range(runs):
            t = time.perf_counter()
            first = sent = None
            buf = ""
            with client.messages.stream(model=model, max_tokens=40, system="Answer in one short sentence.",
                                        messages=[{"role": "user", "content": TEXT}]) as s:
                for ev in s.text_stream:
                    now = (time.perf_counter() - t) * 1000
                    if first is None and ev:
                        first = now
                    buf += ev
                    if sent is None and any(c in buf for c in ".!?"):
                        sent = now
                msg = s.get_final_message()
            tokens["in"] += msg.usage.input_tokens
            tokens["out"] += msg.usage.output_tokens
            firsts.append(first)
            sentences.append(sent or (time.perf_counter() - t) * 1000)
        out[model] = {"first_text_ms": [round(x, 1) for x in firsts if x], "first_text_median_ms": med(firsts),
                      "first_sentence_median_ms": med(sentences)}
    out["tokens"] = tokens
    return out


def bench_live(audio, runs):
    from novakit.brain.providers import keys
    res = {}
    k = keys.api_key("gemini")
    if not k:
        res["gemini"] = {"skipped": "no Gemini key on this Mac"}
    else:
        from novakit.voice.live.gemini import create
        rows, usage_in, usage_out = [], 0, 0
        for _ in range(runs):
            be = create("gemini-4-live", api_key=k, silence_ms=300)
            t0 = time.perf_counter()
            try:
                be.connect("You are a voice assistant. Answer in one short sentence.", [])
            except Exception as e:                       # no billing, bad model, offline: recorded, not raised
                from novakit.brain.providers import keydoctor, runtime_errors
                d = runtime_errors.diagnose("gemini", e)
                rows.append({"error": keydoctor.scrub(str(e))[:240], "problem": d.code if d else ""})
                break
            connect_ms = (time.perf_counter() - t0) * 1000
            pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
            voiced = np.nonzero(np.abs(audio) > 0.02)[0]
            end_sample = int(voiced[-1]) if len(voiced) else len(audio)
            mark = {}

            def feed():
                step = 320                                       # 20 ms at 16 kHz
                for i in range(0, len(pcm) // 2, step):
                    be.send_audio(pcm[i * 2:(i + step) * 2], 16000)
                    if i <= end_sample < i + step:
                        mark["end"] = time.perf_counter()
                    time.sleep(0.02)
                silence = b"\0\0" * step
                for _ in range(100):                             # 2 s of silence for the server's end of turn
                    if "first" in mark:
                        break
                    be.send_audio(silence, 16000)
                    time.sleep(0.02)
            th = threading.Thread(target=feed, daemon=True)
            th.start()
            transcript, n_audio = "", 0
            deadline = time.perf_counter() + 20
            for ev in be.events():
                if ev.kind == "audio_out" and "first" not in mark:
                    mark["first"] = time.perf_counter()
                if ev.kind == "audio_out":
                    n_audio += len(ev.audio)
                if ev.kind == "transcript_out":
                    transcript += ev.text
                if ev.kind == "usage" and ev.usage:
                    usage_in += ev.usage.in_audio + ev.usage.in_text
                    usage_out += ev.usage.out_audio + ev.usage.out_text
                if ev.kind in ("turn_complete", "closed", "error") or time.perf_counter() > deadline:
                    break
            th.join(timeout=3)
            be.close()
            ttfa = (mark["first"] - mark["end"]) * 1000 if "first" in mark and "end" in mark else None
            rows.append({"connect_ms": round(connect_ms), "end_of_speech_to_first_audio_ms": round(ttfa) if ttfa else None,
                         "reply": transcript.strip()[:120], "audio_s": round(n_audio / 2 / 24000, 2)})
        res["gemini"] = {"model": "gemini-4-live", "runs": rows,
                         "median_ms": med([r.get("end_of_speech_to_first_audio_ms") for r in rows]),
                         "connect_median_ms": med([r.get("connect_ms") for r in rows]),
                         "tokens": {"in": usage_in, "out": usage_out}}
    res["openai"] = {"skipped": "no OpenAI key on this Mac"} if not keys.api_key("openai") else {"skipped": "not run"}
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="private,model,live")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--models", default="claude-haiku-5-5,claude-opus-5-5")
    a = ap.parse_args(argv)
    only = set(a.only.split(","))
    audio = make_clip()
    try:
        prev = json.loads(OUT.read_text())
    except (OSError, ValueError):
        prev = {}
    res = dict(prev)
    res.update({"when": time.strftime("%Y-%m-%d %H:%M"), "mac": platform.machine(), "clip": TEXT, "reply": REPLY})
    if "private" in only:
        res["private"] = bench_private(audio, a.runs)
    if "model" in only:
        res["model"] = bench_model(a.runs, a.models.split(","))
    if "live" in only:
        res["live"] = bench_live(audio, a.runs)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
