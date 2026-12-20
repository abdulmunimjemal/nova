#!/usr/bin/env python3
"""Compares the two sets of labels. Prints where they differ; `--write` joins them, with fixes.json, into tune.json and test.json.

Run:  .venv/bin/python bench/streams/check_cases.py [--write]"""
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
NEAR = 1                      # earliest words this close count as agreement; the later one is kept


def load():
    for f in sorted((HERE / "raw").glob("*.json")):
        s, second = json.loads(f.read_text()), f.with_suffix(".second")
        two = {x["case"]: x["steps"] for x in json.loads(second.read_text())} if second.exists() else {}
        for i, c in enumerate(s["cases"], 1):
            yield f.stem, i, s, c, two.get(i, [])


def real(steps):
    return [x for x in steps if not x["optional"]]


def compare(c, b):
    a = c["steps"]
    if [x["do"] for x in real(a)] != [x["do"] for x in real(b)]:
        return "other step"
    if any(abs(x["word"] - y["word"]) > NEAR for x, y in zip(real(a), real(b))):
        return "other moment"
    return "" if [x["do"] for x in a] == [x["do"] for x in b] else "other first choice"


def wrong(items, words, steps):
    """What makes a case unusable, or ""."""
    if not steps:
        return "no steps"
    for x in steps:
        if x["do"].isdigit():
            if not 1 <= int(x["do"]) <= len(items):
                return "no such item"
            if not items[int(x["do"]) - 1]["undo"]:
                x["word"] = len(words)                   # what cannot be undone waits for the end, whatever was marked
        elif x["do"] not in ("speak", "handoff", "stop", "ignore"):
            return "unknown step " + x["do"]
        if not 1 <= x["word"] <= len(words):
            return "word out of range"
    if len({i["text"] for i in items}) != len(items):
        return "two items with one name"
    return ""


def main():
    fixes = json.loads((HERE / "fixes.json").read_text()) if (HERE / "fixes.json").exists() else {}
    seen, out = Counter(), {"tune": [], "test": []}
    for name, i, s, c, b in load():
        key, how = f"{name}/{i}", compare(c, b)
        seen[how or "same"] += 1
        fix = fixes.get(key) or (fixes.get("*") if how else None)
        if how and fix is None and "--write" not in sys.argv:
            show = lambda st: [(x["do"], x["word"], c["words"][min(x["word"], len(c["words"])) - 1], *(["opt"] if x["optional"] else [])) for x in st]
            names = {x["do"]: s["items"][int(x["do"]) - 1]["text"] for x in c["steps"] + b if x["do"].isdigit() and 0 < int(x["do"]) <= len(s["items"])}
            print(f"{key} {c['kind']} {how} | {c['nova_state']} said: {c['nova_said']!r}\n   {' '.join(c['words'])}\n   A {show(c['steps'])}\n   B {show(b)}\n   {names}")
        if fix == "drop" or (how and fix is None):
            continue
        if how:
            fix = {"A": c["steps"], "B": b}.get(fix, fix) if isinstance(fix, str) else fix
        steps = fix or [{**x, "word": max([x["word"]] + [y["word"] for y in b if y["do"] == x["do"] and abs(y["word"] - x["word"]) <= NEAR])}
                        for x in c["steps"]]
        bad = wrong(s["items"], c["words"], steps)
        if bad:
            print("DROPPED", key, bad, " ".join(c["words"]), steps)
            seen["dropped"] += 1
            continue
        out[name.split("-")[0]].append({"id": key, "kind": c["kind"], "app": s["app"], "window": s["window"], "items": s["items"],
                                        "nova_state": c["nova_state"], "nova_said": c["nova_said"], "words": c["words"], "steps": steps})
    print(dict(seen), {k: len(v) for k, v in out.items()})
    if "--write" in sys.argv:
        for k, v in out.items():
            text = json.dumps(v, indent=1, ensure_ascii=False) + "\n"
            (HERE / f"{k}.json").write_text(text)
            print(k, len(v), "cases", hashlib.sha256(text.encode()).hexdigest()[:16], dict(Counter(x["kind"] for x in v)))


if __name__ == "__main__":
    main()
