"""Is this for us? Latency, accuracy and cost of the decision on every utterance (novakit/brain/decide/heard_gate.py).

Sends the same request Nova sends (decide.FastDecider's system prompt and JSON payload, the for_us question,
heard_gate's context) for labelled utterances, all invented: requests and replies, talk with other people, dictation to
another app, and the nonsense a recognizer writes for a language it does not know. Awake when Nova said something before, asleep otherwise.
Runs only with an OpenRouter key (providers.keys, never printed). Reports median and p90 latency, accuracy,
false "for us" (Nova would talk over the room) and missed requests, and the exact spend from OpenRouter's
usage.cost, then the cost per hour of continuous room talk.

  .venv/bin/python -I bench/heard_gate_bench.py [model ...]     (direct:claude-haiku-5-5 = Anthropic's API)
"""
from __future__ import annotations

import json
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

MODELS = ["anthropic/claude-haiku-5.5", "google/gemini-3.1-flash-lite", "google/gemini-3.5-flash-lite",
          "openai/gpt-5.4-nano", "google/gemini-2.5-flash-lite", "meta/muse-ember-1.1"]
URL = "https://openrouter.ai/api/v1/chat/completions"
UTTERANCES_PER_HOUR = 900          # continuous room talk: one utterance about every 4 s
CASES = [   # (what Nova said last, what was heard, is it for Nova?)
    ("", "Right, right, I think so too, more or less.", False),
    ("", "Shh, it is just getting exciting, let me see how it ends.", False),
    ("", "Is the report finished? Did we go through every section, and did somebody check the numbers against last year?", False),
    ("", "No, the other way round: take the chart from the old slides and put it into the new ones.", False),
    ("", "Yes, take that one and give it a try.", False),
    ("", "Would anybody really need this?", False),
    ("", "I mean the small model, the one that says what to press.", False),
    ("", "Mom, I'll call you back in five minutes.", False),
    ("", "Okay team, let's start the stand-up. Who wants to go first?", False),
    ("", "Hmm, where did I put that file.", False),
    ("", "Hand the solemn view, it is a bit of a desk.", False),              # a language the recognizer does not know
    ("", "Vast maxed two morgan, ick komma spayter.", False),
    ("", "In the garden a bell and I sit in the alley.", False),
    ("", "Kay pasa con la yave, no la veo.", False),
    ("Done. The email is sent.", "Alex, come here a moment, look at this.", False),
    ("Done. The email is sent.", "Thanks.", True),
    ("Want me to open the call?", "Yeah go ahead.", True),
    ("Should I send it?", "No, no.", True),
    ("I'm filling in the form now.", "Uh keep going.", True),
    ("I'm filling in the form now.", "Wait, hold on.", True),
    ("Scrolling the feed.", "Stop.", True),
    ("Opening Slack.", "Cancel that.", True),
    ("", "Open YouTube.", True),
    ("", "Scroll down a bit.", True),
    ("", "Go to sleep.", True),
    ("", "Send Maya a message saying I'll be ten minutes late.", True),
    ("", "Reply to Jordan's email and tell him Thursday works.", True),
    ("", "Move this window to the left half of the big monitor.", True),
    ("", "What's on my calendar tomorrow?", True),
    ("", "What's the weather in Lisbon?", True),
    ("", "When does the sun set today?", True),
    ("Here are three restaurants nearby.", "The second one, book it for eight.", True),
    ("", "How are you doing today?", True),
    ("Anything else?", "Nope, that's all.", True),
]


PRICE = {"claude-haiku-5-5": (0.10, 0.50)}   # $ per 1M tokens in / out (OpenRouter's listing, 16 Dec 2026)


def ask_direct(model, said, heard, _client={}):
    """Nova's own path to the Anthropic API (decide.FastDecider, thinking off). Cost from the token counts."""
    from novakit.brain.decide import decide
    from novakit.brain.decide import heard_gate
    if "c" not in _client:
        from novakit.brain.providers import get_client
        _client["c"] = get_client("anthropic")
    nova = type("N", (), {})()
    nova.recent_said = [said] if said else []
    nova._said_at = time.time() - 4 if said else 0.0
    state = heard_gate.state_for(nova, awake=bool(said), voice=None, user="Sam")
    q = decide.question("for_us")
    payload = {"text": heard, "state": state, "questions": [
        {"name": q.name, "type": q.kind, "instructions": q.instructions, "options": None, "levels": None}]}
    t = time.perf_counter()
    r = _client["c"].messages.create(model=model, max_tokens=300, system=decide._PROMPT, thinking={"type": "disabled"},
                                     messages=[{"role": "user", "content": json.dumps(payload)}], timeout=10)
    dt = time.perf_counter() - t
    raw = "".join(getattr(b, "text", "") for b in r.content)
    try:
        p = decide.answers([q], decide._rows(raw), model, t)[0].probability
    except decide.MalformedDecision:
        p = None
    pi, po = PRICE.get(model, (0.0, 0.0))
    cost = (r.usage.input_tokens * pi + r.usage.output_tokens * po) / 1e6
    return dt, p, cost, r.usage.input_tokens, r.usage.output_tokens


def ask(session, key, model, said, heard):
    if model.startswith("direct:"):
        return ask_direct(model.split(":", 1)[1], said, heard)
    from novakit.brain.decide import decide
    from novakit.brain.decide import heard_gate
    nova = type("N", (), {})()
    nova.recent_said = [said] if said else []
    nova._said_at = time.time() - 4 if said else 0.0
    state = heard_gate.state_for(nova, awake=bool(said), voice=None, user="Sam")
    q = decide.question("for_us")
    payload = {"text": heard, "state": state, "questions": [
        {"name": q.name, "type": q.kind, "instructions": q.instructions, "options": None, "levels": None}]}
    body = {"model": model, "max_tokens": 300, "temperature": 0,
            "messages": [{"role": "system", "content": decide._PROMPT},
                         {"role": "user", "content": json.dumps(payload)}],
            "reasoning": {"enabled": False}, "usage": {"include": True}}
    t = time.perf_counter()
    r = session.post(URL, json=body, timeout=30, headers={"Authorization": f"Bearer {key}", "User-Agent": "nova/1"})
    if r.status_code == 400:                    # a model whose reasoning cannot be turned off
        body.pop("reasoning")
        t = time.perf_counter()
        r = session.post(URL, json=body, timeout=30, headers={"Authorization": f"Bearer {key}", "User-Agent": "nova/1"})
    dt = time.perf_counter() - t
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    j = r.json()
    usage = j.get("usage") or {}
    raw = j["choices"][0]["message"].get("content") or ""
    try:
        p = decide.answers([q], decide._rows(raw), model, t)[0].probability
    except decide.MalformedDecision:
        p = None
    return dt, p, float(usage.get("cost") or 0.0), usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)


def main():
    import requests
    from novakit.brain.providers import keys
    key = keys.api_key("openrouter")
    models = sys.argv[1:] or MODELS
    if not key and not all(m.startswith("direct:") for m in models):
        print("No OpenRouter key: run `nova key openrouter` first (or name direct:claude-haiku-5-5). Nothing was sent.")
        return 1
    s = requests.Session()
    total_cost, rows = 0.0, []
    for model in models:
        try:
            ask(s, key, model, "", "warm up")
        except Exception as e:
            print(f"{model}: {e}")
            continue
        times, ok, false_yes, missed, bad, cost, ptok, ctok = [], 0, 0, 0, 0, 0.0, [], []
        wrong = []
        for said, heard, want in CASES:
            try:
                dt, p, c, pt, ct = ask(s, key, model, said, heard)
            except Exception as e:
                bad += 1
                wrong.append(f"  error {e}")
                continue
            times.append(dt)
            cost += c
            ptok.append(pt)
            ctok.append(ct)
            if p is None:
                bad += 1
                continue
            from novakit.brain.decide import heard_gate
            got = p >= heard_gate.threshold(heard_gate.DEFAULTS, awake=bool(said))
            ok += got == want
            false_yes += got and not want
            missed += want and not got
            if got != want:
                wrong.append(f"  {'awake' if said else 'asleep'} {heard[:58]!r}: p={p:.2f}, want {want}")
        n = len(CASES)
        total_cost += cost
        per = cost / max(1, len(times))
        row = {"model": model, "n": n, "correct": ok, "false_for_us": false_yes, "missed": missed, "unusable": bad,
               "median_ms": round(statistics.median(times) * 1000) if times else None,
               "p90_ms": round(sorted(times)[int(len(times) * 0.9)] * 1000) if times else None,
               "cost_usd": round(cost, 6), "usd_per_call": round(per, 7),
               "usd_per_hour_room_talk": round(per * UTTERANCES_PER_HOUR, 4),
               "prompt_tokens": round(statistics.mean(ptok)) if ptok else None,
               "completion_tokens": round(statistics.mean(ctok)) if ctok else None}
        rows.append(row)
        print(f"{model}: {ok}/{n} right ({false_yes} false for-us, {missed} missed, {bad} unusable), "
              f"median {row['median_ms']} ms, p90 {row['p90_ms']} ms, ${per:.6f} a call, "
              f"${row['usd_per_hour_room_talk']:.3f} an hour of room talk")
        print("\n".join(wrong))
    print(f"spent ${total_cost:.4f} in total")
    out = os.path.join(HERE, "results", "heard_gate.json")
    with open(out, "w") as f:
        json.dump({"date": time.strftime("%Y-%m-%d %H:%M"), "rows": rows, "spent_usd": round(total_cost, 6)}, f, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
