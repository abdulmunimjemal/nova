"""Short-command intent bench: how well and how fast the local model sorts a short utterance into an intent.

It runs Nova's own code (novakit/brain/decide/local.py, intent question; prompt in novakit/brain/decide/intent.py):
one forward pass on the cached system text, Nova's state in the suffix, a softmax over the seven letter labels.
Every case is asked twice; the second pass is scored and timed (warm).

    .venv/bin/python bench/short_intent_bench.py [MODEL ...]      default: decider.intent_model's default

Measured 18 Dec 2026 on this Mac (zero-shot, no context, the first prompt): gemma-3-270m 7%, Qwen3-0.6B 29%,
LFM2.5-1.2B 19%, Qwen3-1.7B 83% at 18 ms median, Qwen3-4B 93% at 43 ms median (p90 80 ms).
"""
import json
import os
import statistics
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from novakit.brain.decide import intent as intent_mod  # noqa: E402
from novakit.brain.decide import local  # noqa: E402
from novakit.settings import decider as decider_settings  # noqa: E402

LABELS = dict(zip(intent_mod.LETTERS, intent_mod.NAMES))
Q = "Shall I send it to the team now?"
SPEAK = intent_mod.context(speaking=True)
WORK = intent_mod.context(working=True)
IDLE = intent_mod.context(awake=True)
ASLEEP = intent_mod.context(awake=False)
ASKED = intent_mod.context(awake=True, asked=Q)

# (utterance, wanted letter, Nova's state). The first 58 are the first bench's cases, each with a likely state.
CASES = [
    ("Stop.", "A", SPEAK), ("Stop it.", "A", SPEAK), ("Okay stop.", "A", WORK), ("Enough.", "A", SPEAK),
    ("Hold on.", "A", SPEAK), ("Wait, wait.", "A", WORK), ("Shut up.", "A", SPEAK), ("Nova stop.", "A", WORK),
    ("Stop talking.", "A", SPEAK), ("Cancel everything.", "A", WORK),
    ("Yes.", "B", ASKED), ("Yeah.", "B", ASKED), ("Sure.", "B", ASKED), ("Go ahead.", "B", ASKED),
    ("Do it.", "B", ASKED), ("Yep, send it.", "B", ASKED), ("Okay.", "B", ASKED), ("Yes please.", "B", ASKED),
    ("No.", "C", ASKED), ("Nope.", "C", ASKED), ("Don't.", "C", ASKED), ("Never mind.", "C", ASKED),
    ("No, cancel that.", "C", ASKED), ("Not now.", "C", ASKED),
    ("Go to sleep.", "D", IDLE), ("Goodnight Nova.", "D", IDLE), ("That's all for now.", "D", IDLE),
    ("Stop listening.", "D", IDLE),
    ("Open Safari.", "E", IDLE), ("Volume down.", "E", IDLE), ("Next slide.", "E", IDLE), ("Close this tab.", "E", IDLE),
    ("Scroll down a bit.", "E", IDLE), ("Remind me to call the bank at four.", "E", IDLE),
    ("Play some music.", "E", IDLE), ("Set a timer for five minutes.", "E", IDLE), ("Open my email.", "E", IDLE),
    ("Make it bold.", "E", IDLE), ("Mute.", "E", IDLE), ("Take a screenshot.", "E", IDLE),
    ("What time is it?", "F", IDLE), ("What's the weather like?", "F", IDLE),
    ("Who won the match last night?", "F", IDLE), ("How long until the next train?", "F", IDLE),
    ("What's on my calendar today?", "F", IDLE), ("Is it going to rain?", "F", IDLE),
    ("And they mean all the salam new, it's a bit of a desk.", "G", ASLEEP), ("Yalla shu bit ride takul hala.", "G", ASLEEP),
    ("In the gnome a ball and I sit in the alley.", "G", ASLEEP), ("Wallahi in the hab be the moon.", "G", ASLEEP),
    ("Can you pass me the salt?", "G", ASLEEP), ("Mom, I'll call you back later.", "G", ASLEEP),
    ("The river and the kitchen have a little bit of a lamp.", "G", ASLEEP),
    ("Boredom could be late to be table today.", "G", ASLEEP), ("This is the me or not.", "G", ASLEEP),
    ("Live from Washington, the senator said today.", "G", ASLEEP), ("Uh huh.", "G", IDLE),
    ("I think he left already.", "G", ASLEEP),
]
# Cases where the state matters: the same kind of words, a different answer.
EXTRA = [
    ("Okay, enough, enough.", "A", SPEAK), ("Hold on a second.", "A", WORK), ("Wait.", "A", SPEAK),
    ("Did you feed the cat?", "G", SPEAK), ("Mom, I'm on a call, give me a minute.", "G", WORK),
    ("Yeah, I'll be there at six.", "G", WORK), ("Uh huh, yeah, right.", "G", IDLE),
    ("Okay.", "B", ASKED), ("Yeah go for it.", "B", ASKED), ("Nah, leave it.", "C", ASKED),
    ("Thanks, that's it.", "D", IDLE), ("Open Slack.", "E", WORK), ("Click the second one.", "E", WORK),
    ("What's the capital of Kenya?", "F", ASLEEP), ("Turn the volume up.", "E", ASLEEP),
    ("And then the guy just walked out of the meeting.", "G", ASLEEP),
]

# Held out: written after the prompt was settled and never used to tune it.
HELD_OUT = [
    ("Okay, that's enough now.", "A", SPEAK), ("Hang on.", "A", WORK), ("Stop, stop, stop.", "A", SPEAK),
    ("Quiet please.", "A", SPEAK), ("Cancel that.", "A", WORK),
    ("Yes, do that.", "B", ASKED), ("Sounds good.", "B", ASKED), ("Absolutely.", "B", ASKED),
    ("No thanks.", "C", ASKED), ("Don't send it.", "C", ASKED), ("Maybe later.", "C", ASKED),
    ("Goodnight.", "D", IDLE), ("Okay, I'm done, thanks.", "D", IDLE), ("You can go to sleep now.", "D", WORK),
    ("Open Finder.", "E", ASLEEP), ("Pause the music.", "E", IDLE), ("Go back.", "E", WORK),
    ("Send Sara a message saying I'm late.", "E", ASLEEP), ("Zoom in.", "E", IDLE), ("Read me the last email.", "E", IDLE),
    ("What's the time in Dubai?", "F", ASLEEP), ("How do I say thank you in Arabic?", "F", IDLE),
    ("When is sunset today?", "F", ASLEEP), ("How much battery is left?", "F", IDLE),
    ("Habibi come here, the food is ready.", "G", ASLEEP), ("He said he would bring the car tomorrow.", "G", ASLEEP),
    ("And now for the weather in your area.", "G", ASLEEP), ("Did you call your brother?", "G", SPEAK),
    ("The the and then so.", "G", ASLEEP), ("I'll be down in five minutes.", "G", WORK),
    ("Mm-hmm.", "G", IDLE), ("Okay bye, talk later.", "G", ASLEEP),
]


def run(model: str) -> dict:
    tmp = tempfile.mkdtemp(prefix="intent-bench-")
    d = local.LocalDecider({"decider": {"mode": "off", "intent": "live", "intent_model": model}},
                           log_path=os.path.join(tmp, "shadow.jsonl"))
    first = d.intent("Stop.", SPEAK, timeout=600)
    if not first or first.get("status") != "ok":
        return {"model": model, "error": (first or {}).get("status") or "no answer"}
    out = {"model": model, "load_ms": round(d.load_ms or 0)}
    for name, cases in (("cases", CASES), ("state_cases", EXTRA), ("held_out", HELD_OUT)):
        right, times, wrong = 0, [], []
        for i, (text, want, ctx) in enumerate(cases * 2):
            r = d.intent(text, ctx, timeout=60)
            if i < len(cases):
                continue                          # first pass: warm up
            times.append(r["ms"])
            got = r["label"]
            right += got == LABELS[want]
            if got != LABELS[want]:
                wrong.append(f"{text!r} [{ctx.splitlines()[0]}] {LABELS[want]}->{got} p={r['p']:.2f}")
            if got == "other" and LABELS[want] != "other" and r["p"] >= intent_mod.OTHER_DROP_P:
                out["would_drop_wrongly"] = out.get("would_drop_wrongly", 0) + 1
        n = len(cases)
        out[name] = {"right": right, "of": n, "acc": round(right / n, 3), "median_ms": round(statistics.median(times), 1),
                     "p90_ms": round(sorted(times)[int(0.9 * (n - 1))], 1), "wrong": wrong}
    return out


if __name__ == "__main__":
    for m in sys.argv[1:] or [decider_settings.DEFAULT_MODEL]:
        try:
            print(json.dumps(run(m), indent=1), flush=True)
        except Exception as e:
            print(json.dumps({"model": m, "error": f"{type(e).__name__}: {str(e)[:200]}"}), flush=True)
