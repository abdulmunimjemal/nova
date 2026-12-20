"""Cloud voices through OpenRouter's /audio/speech: time to the first sound, speed, and a sample of each.

For each candidate voice, three short Nova-style sentences go through cloud_voice.CloudVoice (the exact path
Nova uses: raw PCM, resampled to 48 kHz pieces). Reports the median time to the first piece, how much faster
than real time the audio arrives (above 1.0 means no gaps once playing), and the estimated cost from each
model's price per character. One sample sentence per voice is saved in bench/results/voices/ to listen to.
Runs only with an OpenRouter key (never printed). Spend is also read from the key's usage before and after.

  .venv/bin/python -I bench/cloud_voice_bench.py [model=voice ...]
"""
from __future__ import annotations

import json
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

CANDIDATES = [("elevenlabs/eleven-flash-v2.5", "brian"), ("elevenlabs/eleven-turbo-v2.5", "brian"),
              ("google/gemini-3.8-flash-lite-tts", "Charon"), ("google/gemini-3.8-flash-tts", "Charon"),
              ("microsoft/mai-voice-2.1-flash", "en-US-Grant:MAI-Voice-2.1-Flash"),
              ("deepgram/aura-2", "aura-2-arcas-en"), ("x-ai/grok-voice-tts-1.0", "rex"),
              ("hexgrad/kokoro-82m", "am_michael")]
SENTENCES = ["Sure, opening it now.", "Your next meeting is at three thirty with the design team.",
             "Done. The draft is in your mail, ready when you are."]


def prices() -> dict:
    import requests
    try:
        d = requests.get("https://openrouter.ai/api/v1/models?output_modalities=speech", timeout=20).json()["data"]
        return {m["id"]: float((m.get("pricing") or {}).get("prompt") or 0) for m in d}
    except Exception:
        return {}


def usage(key) -> float | None:
    import requests
    try:
        return float(requests.get("https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {key}"},
                                  timeout=20).json()["data"]["usage"])
    except Exception:
        return None


def main():
    import numpy as np
    import soundfile as sf
    from novakit.voice.speak import cloud as cv
    from novakit.brain.providers import keys
    key = keys.api_key("openrouter")
    if not key:
        print("No OpenRouter key: run `nova key openrouter` first. Nothing was sent.")
        return 1
    cands = [tuple(a.split("=", 1)) for a in sys.argv[1:]] or CANDIDATES
    price = prices()
    before = usage(key)
    voice = cv.CloudVoice(keys=cv.Keys(lookup=lambda v: key if v == "openrouter" else ""))
    cfg = {"timeout_s": 10.0, "rate": 0, "retry_s": 0}
    outdir = os.path.join(HERE, "results", "voices")
    os.makedirs(outdir, exist_ok=True)
    rows, est = [], 0.0
    for model, name in cands:
        pick = cv.Pick("openrouter", model, name, cv.ENGINES["openrouter"]["url"])
        firsts, speeds, err, sample = [], [], "", None
        for i, text in enumerate(SENTENCES):
            t0 = time.perf_counter()
            first, pieces = None, []
            try:
                for p in voice.stream(pick, text, cfg):
                    if first is None:
                        first = time.perf_counter() - t0
                    pieces.append(p)
            except Exception as e:
                err = str(e)
                break
            total = time.perf_counter() - t0
            audio = np.concatenate(pieces) if pieces else np.zeros(0, dtype=np.float32)
            secs = len(audio) / cv.OUT_RATE
            est += price.get(model, 0.0) * len(text)
            if first is None or not secs:
                err = "no audio"
                break
            firsts.append(first)
            speeds.append(secs / max(total - first, 1e-3))
            if i == 1:
                sample = audio
        if sample is not None:
            sf.write(os.path.join(outdir, f"{model.replace('/', '_')}-{name.split(':')[0]}.wav"), sample, cv.OUT_RATE)
        row = {"model": model, "voice": name, "error": err,
               "first_sound_ms": round(statistics.median(firsts) * 1000) if firsts else None,
               "first_sound_all_ms": [round(f * 1000) for f in firsts],
               "faster_than_real_time": round(statistics.median(speeds), 1) if speeds else None,
               "usd_per_1000_chars": round(price.get(model, 0.0) * 1000, 4)}
        rows.append(row)
        print(f"{model} ({name}): " + (f"error {err}" if err and not firsts else
              f"first sound {row['first_sound_ms']} ms {row['first_sound_all_ms']}, "
              f"{row['faster_than_real_time']}x real time, ${row['usd_per_1000_chars']} per 1,000 characters"))
    time.sleep(3)
    after = usage(key)
    spent = (after - before) if (after is not None and before is not None) else None
    print(f"estimated ${est:.4f}; key usage moved by {'unknown' if spent is None else f'${spent:.4f}'}")
    with open(os.path.join(HERE, "results", "cloud_voice.json"), "w") as f:
        json.dump({"date": time.strftime("%Y-%m-%d %H:%M"), "rows": rows, "estimated_usd": round(est, 5),
                   "key_usage_delta_usd": spent}, f, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
