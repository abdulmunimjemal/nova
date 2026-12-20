#!/usr/bin/env python3
"""Writes the streaming decision test: spoken requests on many screens, with the earliest moment each step could begin.

One model writes screens and requests and marks the moments; a second one labels the same requests without seeing the
marks. check_cases.py compares them. Nothing from the user's own history is used. Costs are counted and capped.

Run:  .venv/bin/python bench/streams/make_cases.py write|label [--cap 4.5]"""
import concurrent.futures as cf
import json
import re
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
PRICE = {"claude-sonnet-5-5": (2, 10), "claude-opus-5-5": (4, 20)}
CAP = float(sys.argv[sys.argv.index("--cap") + 1]) if "--cap" in sys.argv else 4.5
SPENT, RAW = HERE / "spent.json", HERE / "raw"
lock = threading.Lock()

# The tune screens choose limits and wordings. The test screens are other programs and other kinds of work.
TUNE = ["a notes app", "a web shop for garden tools", "a team chat", "a music player", "a code editor", "a photo library",
        "a calendar", "a hotel booking site", "a video call", "a to-do list", "a PDF reader", "a file manager"]
TEST = ["a spreadsheet of household costs", "an email inbox", "a slide deck editor", "a map with directions", "a 3D modelling program",
        "a bank account page", "a hospital appointment portal", "a chess site", "a podcast recorder", "a kanban board", "a vector drawing app",
        "a system settings window", "an online course", "a recipe site", "a flight check-in page", "an accounting program with invoices",
        "a video editor timeline", "a customer support ticket queue", "a database browser", "a language learning app", "a smart home panel",
        "a school gradebook", "a genealogy tree program", "a print shop order form", "a weather radar page", "a document with tracked changes",
        "a music notation editor", "a warehouse stock list"]
KINDS = {
    "one": "one simple action that one listed item does, said in an ordinary way and not with the item's exact label",
    "two": "two different actions in one breath, each done by a listed item",
    "change": "the speaker changes their mind halfway: names one item, then corrects to another",
    "messy": "one action, with fillers, a false start and a pause before it becomes clear",
    "question": "a question Nova can answer just by talking",
    "hard": "real work of many steps or much thought, which no single item does",
    "reply": "a short reply to something Nova just asked (Nova's question must be in nova_said): yes, no, a choice, or a correction",
    "stop": "Nova is speaking or working and the speaker wants it to stop or drop it, in their own words",
    "room": "speech Nova must ignore: to another person, a TV, or dictated to someone else; it may mention things on the screen",
    "final": "an action that cannot be undone (send, pay, submit, delete for good), done by a listed item with undo false",
    "late": "the sentence mentions several items and only its end tells which one is meant",
    "both": "a simple action done by a listed item, and then harder work that no single item does",
    "context": "a long lead-in of background talk to Nova, then one simple action",
    "missing": "a small request that nothing listed does",
}
MIX = [["one", "two", "change", "question", "hard", "reply", "room", "final"],
       ["messy", "late", "both", "stop", "context", "missing", "two", "room"],
       ["one", "change", "final", "hard", "question", "stop", "late", "reply"],
       ["two", "both", "messy", "room", "context", "reply", "missing", "change"]]

# The first batch leaned on a few stock phrases. The second has other speakers and may not use them.
SPEAKERS = ["a tired nurse after a night shift", "a chatty retired teacher", "a blunt builder", "a fourteen year old", "someone whose second language is English",
            "a polite office clerk", "a fast talking salesperson", "a shy student", "a farmer", "a lawyer who talks in long sentences", "a parent holding a baby",
            "a person with a slow careful way of speaking", "a musician", "a taxi driver between rides"]
STOCK = ("The speaker of requests 1 to 4 is {}, and of 5 to 8 {}. Let it show in how they talk. These worn phrases are banned: no wait, go through, "
         "Honey, um so uh, go ahead and, that's enough, work out, what's the difference, for good, hold on, anyway. People correct themselves and "
         "stop others in many other ways. Multi-step work is asked for in many other ways too.")

RULES = """Nova is a voice assistant on a person's computer. It hears speech word by word and may begin before the sentence ends, because
almost everything can be put back. After each word Nova chooses one of these:
- an item number: do that one thing on the screen now
- "speak": answer out loud (a question, a greeting, thanks); no work on the computer is needed
- "handoff": give it to the bigger model, for work that no single listed item does
- "stop": stop talking, stop working, or drop what Nova just proposed ("no" to a proposal is stop)
- "ignore": the speech is not for Nova
- wait: not clear yet (this is every moment before a step's earliest word)
A step's earliest word is the first word after which a sharp human assistant, knowing the screen and what Nova last said, would
already know this step is wanted and start it. Do not wait for politeness, for the end of the sentence, or for the next request.
But do not guess: if the words so far fit two listed items, or the meaning could still turn around, it is too early.
- Work for the bigger model: the first word after which it is clear what kind of work is wanted, so preparing can start.
- A question: the first word after which the question is known.
- Something that cannot be undone (undo false): the last word of the sentence, always, because the speaker may still change it.
- Speech not for Nova: the first word after which that is clear; at the latest the last word.
- A change of mind: the first choice is a step with optional true (beginning it was fine), the corrected choice is the real step."""

WRITE = RULES + """

You write test material. People speak naturally: contractions, fillers, half sentences, different ages and temperaments, different
lengths (3 to 35 words), no punctuation tricks. Never use the same opening twice. Refer to items the way people do, not by label.
Invent believable programs, people and content; never a real company or product. Write the words as speech to text would: plain
words, sentence punctuation allowed. In `spoken`, put <1>, <2>... directly after each step's earliest word, one mark per step, in
order. Every step has a mark."""

ITEM = {"type": "object", "additionalProperties": False, "required": ["kind", "text", "undo"], "properties": {
    "kind": {"type": "string"}, "text": {"type": "string"}, "undo": {"type": "boolean"}}}
STEP = {"type": "object", "additionalProperties": False, "required": ["do", "optional"], "properties": {
    "do": {"type": "string", "description": "item number, speak, handoff, stop or ignore"}, "optional": {"type": "boolean"}}}
SCREEN = {"type": "object", "additionalProperties": False, "required": ["app", "window", "items", "cases"], "properties": {
    "app": {"type": "string"}, "window": {"type": "string"}, "items": {"type": "array", "items": ITEM},
    "cases": {"type": "array", "items": {"type": "object", "additionalProperties": False,
              "required": ["kind", "nova_state", "nova_said", "spoken", "steps"], "properties": {
                  "kind": {"type": "string", "enum": list(KINDS)},
                  "nova_state": {"type": "string", "enum": ["idle", "speaking", "working"]},
                  "nova_said": {"type": "string"}, "spoken": {"type": "string"}, "steps": {"type": "array", "items": STEP}}}}}}
LABELS = {"type": "object", "additionalProperties": False, "required": ["labels"], "properties": {"labels": {"type": "array", "items": {
    "type": "object", "additionalProperties": False, "required": ["case", "steps"], "properties": {
        "case": {"type": "integer"}, "steps": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["do", "word", "optional"], "properties": {
                "do": {"type": "string"}, "word": {"type": "integer"}, "optional": {"type": "boolean"}}}}}}}}}


def client():
    from novakit.brain.keyring import KeyRing
    return KeyRing(None).client


def ask(c, model, system, user, schema, effort):
    with lock:
        if json.loads(SPENT.read_text())["usd"] >= CAP if SPENT.exists() else False:
            raise SystemExit("the cost cap is reached")
    with c.messages.stream(model=model, max_tokens=16000, system=system, thinking={"type": "adaptive"},
                           output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
                           messages=[{"role": "user", "content": user}]) as s:
        r = s.get_final_message()
    u, (i, o) = r.usage, PRICE[model]
    usd = ((u.input_tokens + 1.25 * (u.cache_creation_input_tokens or 0) + 0.1 * (u.cache_read_input_tokens or 0)) * i + u.output_tokens * o) / 1e6
    with lock:
        t = json.loads(SPENT.read_text()) if SPENT.exists() else {"usd": 0, "calls": 0}
        t["usd"], t["calls"] = round(t["usd"] + usd, 5), t["calls"] + 1
        SPENT.write_text(json.dumps(t))
    if r.stop_reason != "end_turn":
        raise RuntimeError(f"stopped: {r.stop_reason}")
    return json.loads("".join(b.text for b in r.content if b.type == "text"))


def split(spoken: str, n: int) -> tuple[list[str], list[int]]:
    """The words, and after how many words each mark stands."""
    words, marks = [], {}
    for part in re.split(r"(<\d+>)", spoken):
        m = re.fullmatch(r"<(\d+)>", part)
        if m:
            marks[int(m.group(1))] = len(words)
        elif re.fullmatch(r"[.,!?;:]+\s*", part or "") and words:
            words[-1] += part.strip()
        else:
            got = part.split()
            if got and words and re.fullmatch(r"[.,!?;:]+", got[0]):
                words[-1] += got.pop(0)
            words += got
    if sorted(marks) != list(range(1, n + 1)) or min(marks.values()) < 1:
        raise ValueError(f"marks do not fit the steps: {spoken}")
    return words, [marks[k] for k in range(1, n + 1)]


def screen_text(s) -> str:
    items = "\n".join(f"{i}. [{x['kind']}] {x['text']}" + ("" if x["undo"] else " (cannot be undone)") for i, x in enumerate(s["items"], 1))
    return f"Program: {s['app']}\nWindow: {s['window']}\nItems:\n{items}"


def write_one(c, n, kind, part):
    out = RAW / f"{part}-{n:02d}.json"
    if out.exists():
        return
    second = n >= 100
    mix = MIX[(n + 2 * second) % len(MIX)]
    user = (f"The screen: {kind}. List 16 items: mostly controls and content of this program's window, some menu entries, two or three "
            "other open programs or tabs, one or two system controls. Some items must be easy to confuse. At least one cannot be undone.\n"
            "Then write 8 requests, one of each kind, in this order:\n" + "\n".join(f"{i}. {k}: {KINDS[k]}" for i, k in enumerate(mix, 1)))
    if second:
        user += "\n" + STOCK.format(SPEAKERS[n % 14], SPEAKERS[(n * 5 + 7) % 14])
    for attempt in range(3):
        try:
            s = ask(c, "claude-sonnet-5-5", WRITE, user, SCREEN, "medium")
            for x in s["cases"]:
                x["words"], at = split(x.pop("spoken"), len(x["steps"]))
                for st, w in zip(x["steps"], at):
                    st["word"] = w
            out.write_text(json.dumps(s, indent=1, ensure_ascii=False))
            return
        except (ValueError, RuntimeError) as e:
            print(out.name, "again:", str(e)[:120])


def label_one(c, f):
    out = f.with_suffix(".second")
    if out.exists():
        return
    s = json.loads(f.read_text())
    lines = []
    for i, x in enumerate(s["cases"], 1):
        lines.append(f"Case {i}. Nova is {x['nova_state']}. Nova last said: {x['nova_said'] or '(nothing)'}\n  "
                     + " ".join(f"{k}:{w}" for k, w in enumerate(x["words"], 1)))
    r = ask(c, "claude-opus-5-5", RULES, screen_text(s) + "\n\nFor each case give its steps in order, each with the number of its earliest word.\n\n"
            + "\n".join(lines), LABELS, "low")
    out.write_text(json.dumps(r["labels"], indent=1))


def main():
    RAW.mkdir(exist_ok=True)
    c = client()
    if sys.argv[1] == "write":
        jobs = [(write_one, c, n, k, p) for p, ks in (("tune", TUNE), ("test", TEST)) for b in (0, 100)
                for n, k in enumerate(ks, b)]
    else:
        jobs = [(label_one, c, f) for f in sorted(RAW.glob("*.json"))]
    if "--first" in sys.argv:
        jobs = jobs[:2]
    with cf.ThreadPoolExecutor(6) as ex:
        for f in cf.as_completed([ex.submit(*j) for j in jobs]):
            f.result()
    print(len(list(RAW.glob("*.json"))), "screens,", len(list(RAW.glob("*.second"))), "labelled, spent", SPENT.read_text())


if __name__ == "__main__":
    main()
