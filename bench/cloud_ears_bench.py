"""Cloud ears through OpenRouter: hearing the audio itself versus transcribing it, on synthetic clips only.

Question: would a model that hears the audio directly make "is this for us?" easier? This
bench answers with numbers. Clips are made here with macOS `say` (English in four voices, Arabic with
Majed); never a real person's audio. Some are requests to Nova, some are said to someone else.

Two cloud paths are measured:
  hear      one chat call with the clip as an input_audio part; the model returns
            {"for_nova": bool, "transcript": str, "language": str, "confidence": 0..1}
  transcribe  /audio/transcriptions (speech to text only; the decision would be a second, text call)

Reported per model: median and p90 latency, words right (1 - word error rate on the English clips),
for-Nova right (hear only), and spend (usage.cost where OpenRouter returns it, else the key's usage).
Does nothing without an OpenRouter key.

  .venv/bin/python -I bench/cloud_ears_bench.py [model ...]
"""
from __future__ import annotations

import base64
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

HEAR = ["google/gemini-3.1-flash-lite", "google/gemini-3.5-flash-lite", "google/gemini-2.5-flash-lite",
        "openai/gpt-audio-mini", "mistralai/voxtral-small-24b-2507"]
TRANSCRIBE = ["openai/whisper-large-v3-turbo", "openai/gpt-4o-mini-transcribe", "nvidia/parakeet-tdt-0.6b-v3",
              "elevenlabs/scribe-v2"]
# (voice, text, language, for Nova)  Nova is asleep for every clip: no wake word, no conversation.
CLIPS = [
    ("Samantha", "Open YouTube and play the news.", "en", True),
    ("Daniel", "What is on my calendar tomorrow morning?", "en", True),
    ("Rishi", "Scroll down a bit and read me the second email.", "en", True),
    ("Moira", "Remind me to call the bank at four.", "en", True),
    ("Samantha", "Mom, I will call you back in five minutes.", "en", False),
    ("Daniel", "Okay team, let's start the stand up. Who wants to go first?", "en", False),
    ("Rishi", "No, I told you, the supplier report goes to Omar, not to me.", "en", False),
    ("Majed", "مرحبا يا أخي، كيف حالك اليوم؟ هل أكلت؟", "ar", False),
]
PROMPT = ("You are the ears of Nova, a voice assistant on the owner's Mac. The audio is one utterance from an "
          "always-on microphone; Nova is asleep and nobody said its name. Other people in the room may speak "
          "other languages. Decide whether the speech is meant for Nova (a request or question for an assistant on this "
          "Mac) or for someone else. Answer only JSON: {\"for_nova\": true|false, \"transcript\": \"the words, in "
          "their language\", \"language\": \"ISO 639-1 code\", \"confidence\": 0..1}.")


def make_clip(voice: str, text: str, folder: str, i: int) -> bytes:
    path = os.path.join(folder, f"c{i}.wav")
    subprocess.run(["/usr/bin/say", "-v", voice, "-o", path, "--data-format=LEI16@16000", text], check=True,
                   capture_output=True, timeout=30)
    return open(path, "rb").read()


def words(t: str) -> list[str]:
    return re.findall(r"[\w']+", (t or "").lower())


def wer(ref: str, hyp: str) -> float:
    r, h = words(ref), words(hyp)
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = d[j]
            d[j] = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev = cur
    return d[len(h)] / max(1, len(r))


def hear(s, key, model, wav: bytes):
    body = {"model": model, "temperature": 0, "max_tokens": 300, "usage": {"include": True},
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": PROMPT},
                {"type": "input_audio", "input_audio": {"data": base64.b64encode(wav).decode(), "format": "wav"}}]}]}
    if model.startswith("google/"):
        body["reasoning"] = {"enabled": False}
    t = time.perf_counter()
    r = s.post("https://openrouter.ai/api/v1/chat/completions", json=body, timeout=60,
               headers={"Authorization": f"Bearer {key}", "User-Agent": "nova/1"})
    dt = time.perf_counter() - t
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    j = r.json()
    raw = j["choices"][0]["message"].get("content") or ""
    raw = raw[raw.find("{"): raw.rfind("}") + 1] if "{" in raw else "{}"
    try:
        out = json.loads(raw)
    except ValueError:
        out = {}
    return dt, out, float((j.get("usage") or {}).get("cost") or 0.0)


def transcribe(s, key, model, wav: bytes):
    body = {"model": model, "input_audio": {"data": base64.b64encode(wav).decode(), "format": "wav"}}
    t = time.perf_counter()
    r = s.post("https://openrouter.ai/api/v1/audio/transcriptions", json=body, timeout=60,
               headers={"Authorization": f"Bearer {key}", "User-Agent": "nova/1"})
    dt = time.perf_counter() - t
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    j = r.json()
    return dt, {"transcript": j.get("text", "")}, float((j.get("usage") or {}).get("cost") or 0.0)


def main():
    import requests
    from novakit.brain.providers import keys
    key = keys.api_key("openrouter")
    if not key:
        print("No OpenRouter key: run `nova key openrouter` first. Nothing was sent.")
        return 1
    models = sys.argv[1:] or HEAR + TRANSCRIBE
    s = requests.Session()
    total, rows = 0.0, []
    with tempfile.TemporaryDirectory() as d:
        clips = [(make_clip(v, t, d, i), t, lang, want) for i, (v, t, lang, want) in enumerate(CLIPS)]
        secs = sum((len(w) - 44) / 32000 for w, *_ in clips)
        for model in models:
            fn = transcribe if model in TRANSCRIBE or "transcribe" in model or "whisper" in model \
                or "parakeet" in model or "scribe" in model else hear
            times, wers, right, cost, err = [], [], 0, 0.0, ""
            for wav, text, lang, want in clips:
                try:
                    dt, out, c = fn(s, key, model, wav)
                except Exception as e:
                    err = str(e)
                    break
                times.append(dt)
                cost += c
                if lang == "en":
                    wers.append(wer(text, out.get("transcript", "")))
                if fn is hear:
                    right += bool(out.get("for_nova")) == want
            total += cost
            row = {"model": model, "path": fn.__name__, "error": err,
                   "median_ms": round(statistics.median(times) * 1000) if times else None,
                   "p90_ms": round(sorted(times)[int(len(times) * 0.9)] * 1000) if times else None,
                   "words_right": round(1 - statistics.mean(wers), 3) if wers else None,
                   "for_nova_right": f"{right}/{len(clips)}" if fn is hear and times else None,
                   "cost_usd": round(cost, 6),
                   "usd_per_hour_of_speech": round(cost / secs * 3600, 3) if times and secs else None}
            rows.append(row)
            print(f"{model} ({fn.__name__}): " + (f"error {err}" if err and not times else
                  f"median {row['median_ms']} ms, p90 {row['p90_ms']} ms, words right {row['words_right']}, "
                  f"for Nova {row['for_nova_right']}, ${row['usd_per_hour_of_speech']} per hour of speech"))
    print(f"spent ${total:.4f} (usage.cost)")
    with open(os.path.join(HERE, "results", "cloud_ears.json"), "w") as f:
        json.dump({"date": time.strftime("%Y-%m-%d %H:%M"), "rows": rows, "spent_usd": round(total, 6)}, f, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
