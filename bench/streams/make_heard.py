#!/usr/bin/env python3
"""Turns part of the streaming test into sound and writes down what Nova's own speech model hears every half second.

Nothing is played and no microphone is used: macOS `say -o` and Nova's voice write to files or memory. The result,
heard.json, has the same requests with the real partial transcripts, mistakes included, in place of clean words.

Run:  .venv/bin/python bench/streams/make_heard.py [--cases 112]"""
import difflib
import json
import re
import sys
import tempfile
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent.parent), str(HERE.parent)]
RATE, STEP_S = 16000, 0.5
VOICES = ["Samantha", "Daniel", "Rishi", "Karen", "Moira", "nova"]


def plain(words) -> list[str]:
    return [re.sub(r"[^\w']", "", w.lower().replace("\u2019", "'")) for w in words]


def covered(said: list[str], heard: str) -> int:
    """How many of the spoken words this partial transcript reaches."""
    m = difflib.SequenceMatcher(None, plain(said), plain(heard.split()), autojunk=False).get_matching_blocks()
    return max((b.a + b.size for b in m if b.size), default=0)


def main():
    from stt_eval import say_clip
    from novakit.voice.listen.ears import Ears
    from novakit.voice.speak.pocket import PocketVoice
    from novakit.voice.speak.resample import to_16k
    many = int(sys.argv[sys.argv.index("--cases") + 1]) if "--cases" in sys.argv else 112
    cases = json.loads((HERE / "test.json").read_text())
    cases = cases[::max(1, len(cases) // many)][:many]
    noise, clips, voice = np.random.default_rng(7), [], PocketVoice()
    with tempfile.TemporaryDirectory() as tmp:
        for i, c in enumerate(cases):
            text, who = " ".join(c["words"]), VOICES[i % len(VOICES)]
            a = None if who == "nova" else say_clip(who, text, Path(tmp))
            if a is None:
                who, a = "nova", to_16k(voice.generate(text))
            loud = np.flatnonzero(np.abs(a) > 0.01)
            a = a[max(0, loud[0] - 1600):loud[-1] + 1600]
            if i // len(VOICES) % 2:                                                     # a fan in the room, for half of them
                a = a + noise.normal(0, float(np.sqrt(np.mean(a ** 2))) / 10, len(a)).astype(np.float32)
            clips.append((who, a))
    del voice
    ears, out, exact = Ears("fluid-pro"), [], 0
    for c, (who, a) in zip(cases, clips):
        heard, at = [], []
        for end in [*range(int(RATE * STEP_S), len(a), int(RATE * STEP_S)), len(a)]:
            t = (ears.transcribe(a[:end]) or "").strip()
            if t and (not heard or t != heard[-1] or end == len(a)):
                heard.append(t), at.append(covered(c["words"], t))
        if not heard:
            print("nothing heard:", c["id"])
            continue
        at[-1] = len(c["words"])
        steps = [{**s, "word": next(k for k, n in enumerate(at, 1) if n >= s["word"])} for s in c["steps"]]
        exact += plain(heard[-1].split()) == plain(c["words"])
        out.append({**c, "said": c["words"], "words": heard, "partials": True, "steps": steps, "voice": who})
    (HERE / "heard.json").write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
    print(len(out), "requests,", exact, "heard word for word,", sum(len(c["words"]) for c in out), "partial transcripts")


if __name__ == "__main__":
    main()
