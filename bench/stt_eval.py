#!/usr/bin/env python3
"""Speech-to-text bench: Parakeet v2 (English only) against v3 (25 languages) on synthetic speech.

No microphone and no speakers: every clip is written to a file with macOS `say -o` (which never
plays sound when it writes a file) and optionally with Nova's voices, then mixed with noise
in numpy. Accented English is made by giving English text to non-English voices (Arabic Majed,
Russian Milena, Indian Rishi): the case where v3 heard an English speaker as Russian.

Run:  .venv/bin/python bench/stt_eval.py [--nova-voice] [--out bench/results/stt_eval.json]
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import soundfile as sf

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

SENTENCES = [
    "Hey Nova, open my email.",
    "What is on my calendar today?",
    "Send a message to Priya saying I will be ten minutes late.",
    "Stop.",
    "Yes.",
    "No, cancel that.",
    "Go to sleep.",
    "Open Slack and check my mentions.",
    "Remind me to call the bank at four thirty.",
    "Click the blue button at the top right.",
    "Scroll down a bit.",
    "Read me the last message from Maya.",
    "Set a timer for five minutes.",
    "Close this tab.",
    "What time is the next train?",
    "Draft a reply to the Northwind email.",
    "Turn the volume down.",
    "Search for flights to Lisbon next Friday.",
]
VOICES = ["Samantha", "Daniel", "Rishi", "Aman (English (India))", "Majed", "Milena", "Moira", "Karen"]
RATE = 16000


def norm(s: str) -> list[str]:
    s = s.lower().replace("’", "'")
    s = re.sub(r"[^\w' ]+", " ", s)
    nums = {"4": "four", "30": "thirty", "5": "five", "10": "ten", "four thirty": "four thirty"}
    return [nums.get(w, w) for w in s.split()]


def wer(ref: str, hyp: str) -> tuple[int, int]:
    r, h = norm(ref), norm(hyp)
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = d[j]
            d[j] = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev = cur
    return d[len(h)], len(r)


def non_latin(text: str) -> bool:
    return bool(re.search(r"[Ѐ-ӿ؀-ۿ一-鿿]", text))


def say_clip(voice: str, text: str, folder: Path) -> np.ndarray | None:
    f = folder / f"{abs(hash((voice, text)))}.wav"
    r = subprocess.run(["say", "-v", voice, "-o", str(f), "--file-format=WAVE", f"--data-format=LEF32@{RATE}", text],
                       capture_output=True, timeout=60)
    if r.returncode or not f.exists():
        return None
    a, sr = sf.read(str(f), dtype="float32")
    return a if a.ndim == 1 else a.mean(axis=1)


def nova_clips(texts, voice):
    from novakit.voice.speak.pocket import PocketVoice
    from novakit.voice.speak.resample import to_16k
    eng = PocketVoice()
    for t in texts:
        a = np.concatenate([np.asarray(c, dtype=np.float32) for c in eng.stream(t, voice)])
        yield t, to_16k(a)


def variants(a: np.ndarray, rng):
    yield "clean", a
    p = float(np.mean(a ** 2)) or 1e-6
    yield "noise15", a + rng.normal(0, np.sqrt(p / 10 ** 1.5), len(a)).astype(np.float32)
    t = np.arange(len(a)) / RATE
    hum = 0.5 * np.sin(2 * np.pi * 120 * t) + rng.normal(0, 0.3, len(a))
    hum = (hum / np.sqrt(np.mean(hum ** 2)) * np.sqrt(p / 10)).astype(np.float32)        # 10 dB SNR fan hum
    yield "hum10", a + hum
    yield "quiet", a * 0.05


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--nova-voice", action="store_true", help="also use Nova's own voices (uses the GPU for a minute)")
    ap.add_argument("--out", type=Path, default=HERE / "bench" / "results" / "stt_eval.json")
    ap.add_argument("--models", default="v2,v3")
    args = ap.parse_args()
    rng = np.random.default_rng(7)
    clips = []                                   # (source, variant, text, audio)
    with tempfile.TemporaryDirectory(prefix="nova-stt-eval-") as tmp:
        for v in VOICES:
            for t in SENTENCES:
                a = say_clip(v, t, Path(tmp))
                if a is None:
                    continue
                pad = np.zeros(int(0.2 * RATE), dtype=np.float32)
                a = np.concatenate([pad, a, pad])
                for name, x in variants(a, rng):
                    clips.append((v, name, t, x))
    if args.nova_voice:
        for voice in ("alba", "javert"):
            for t, a in nova_clips(SENTENCES, voice):
                for name, x in variants(a, rng):
                    clips.append((voice, name, t, x))
    print(f"{len(clips)} clips", flush=True)

    import mlx.core as mx
    from parakeet_mlx import from_pretrained
    from parakeet_mlx.audio import get_logmel
    from novakit.voice.listen import engines_backends, engines_models
    results = {}
    for tag in args.models.split(","):
        if tag.startswith("fluid"):
            # Fluid Speech Pro (FluidVoice-Labs/fluid-speech-pro-mlx, CC BY 4.0): Parakeet v3 plus one block, loaded
            # with its own one-file loader from the model folder; NeMo's audio features, as it was scored.
            folder = engines_models.model_dir("fluid-pro")
            fsm = engines_backends.load_loader("fluid-pro")           # by file path, only if its hash matches
            model = fsm.load(str(folder), bits=8, clean_mode=tag == "fluid-clean")

            def run(a, m=model, f=fsm):
                return m.generate(f.log_mel(a, m.preprocessor_config))[0].text.strip()
        else:
            local = engines_models.model_path(f"parakeet-{tag}")
            model = from_pretrained(str(local) if local else f"mlx-community/parakeet-tdt-0.6b-{tag}")

            def run(a, m=model):
                mel = get_logmel(mx.array(a, dtype=mx.float32), m.preprocessor_config)
                return m.generate(mel)[0].text.strip()
        run(np.zeros(RATE, dtype=np.float32))
        rows, times = [], []
        for src, var, ref, a in clips:
            t0 = time.perf_counter()
            hyp = run(a)
            ms = (time.perf_counter() - t0) * 1000
            times.append(ms / (len(a) / RATE))
            e, n = wer(ref, hyp)
            rows.append({"src": src, "var": var, "ref": ref, "hyp": hyp, "err": e, "n": n, "ms": round(ms, 1),
                         "non_latin": non_latin(hyp)})
        del model
        mx.clear_cache() if hasattr(mx, "clear_cache") else None
        results[tag] = rows
        e = sum(r["err"] for r in rows)
        n = sum(r["n"] for r in rows)
        print(f"{tag}: WER {e / n:.3f}  non-Latin outputs {sum(r['non_latin'] for r in rows)}/{len(rows)}  "
              f"median {np.median([r['ms'] for r in rows]):.0f} ms per clip, "
              f"{np.median(times):.0f} ms per second of audio", flush=True)

    summary = {}
    for tag, rows in results.items():
        by = {}
        for key in ("src", "var"):
            for r in rows:
                b = by.setdefault(f"{key}={r[key]}", [0, 0, 0])
                b[0] += r["err"]
                b[1] += r["n"]
                b[2] += r["non_latin"]
        short = [r for r in rows if r["n"] <= 2]
        summary[tag] = {
            "wer": round(sum(r["err"] for r in rows) / sum(r["n"] for r in rows), 4),
            "wer_short": round(sum(r["err"] for r in short) / max(1, sum(r["n"] for r in short)), 4),
            "non_latin": sum(r["non_latin"] for r in rows),
            "clips": len(rows),
            "median_ms": float(np.median([r["ms"] for r in rows])),
            "by": {k: {"wer": round(v[0] / max(1, v[1]), 4), "non_latin": v[2]} for k, v in sorted(by.items())},
        }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"summary": summary, "rows": results}, indent=1, ensure_ascii=False))
    print(json.dumps(summary, indent=1, ensure_ascii=False))
    for tag, rows in results.items():
        bad = [r for r in rows if r["non_latin"]][:8]
        for r in bad:
            print(f"  {tag} {r['src']}/{r['var']}: {r['ref']!r} -> {r['hyp']!r}")


if __name__ == "__main__":
    main()
