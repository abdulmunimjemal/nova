"""The retrieval tier of the memory bench: no model, no cost, a few seconds.

A fixed store of about 2,000 invented memory items over twelve months (bench/memory_retrieval.json, built once by
bench/memory_retrieval_build.py) is written into a fresh Nova memory in a temp folder through its real write path,
each item on its own day. Then about 200 questions with a known gold item go through what Nova does on every turn (the
recall pack) and through the recall tool. Reported: recall at 6 (the gold item is among the first six), the gold item's
rank, and milliseconds per question, for all questions and for the paraphrases apart (half the questions share no
content word with their gold item's text).

This module touches nothing outside the folder it is given. The test suite runs it (tests/test_memory_retrieval.py);
the bench runs it with --retrieval. It decides whether a static embedding table is ever needed (docs/design/memory.md
3.6): the target is recall at 6 of 90% or more.
"""
from __future__ import annotations

import json
import statistics
import time
from pathlib import Path

FIXTURE = Path(__file__).resolve().parent / "memory_retrieval.json"
K = 6


def load(path: Path = FIXTURE) -> dict:
    return json.loads(path.read_text())


def available(memory) -> bool:
    return all(callable(getattr(memory, n, None)) for n in ("remember", "recall_items", "search_items"))


def fill(memory, store_mod, data: dict) -> dict[int, int]:
    """Every fixture item written through memory.remember on its own day. Returns fixture id -> memory id."""
    real_now = store_mod.now_iso
    ids = {}
    try:
        for it in data["items"]:
            store_mod.now_iso = lambda ts=it["created_at"]: ts
            about = [{"name": a["name"], "type": a["type"], "relation": a.get("relation", ""), "role": a.get("role",
                                                                                                         "about")}
                     for a in it["about"]]
            mid = memory.remember(it["text"], kind=it["kind"], about=about, importance=it["importance"],
                                  happens_at=it.get("happens_at") or "", cues=it.get("cues") or "", source="said")
            ids[it["id"]] = mid
    finally:
        store_mod.now_iso = real_now
    return ids


def evaluate(memory, store_mod, data: dict, ids: dict[int, int]) -> dict:
    real_now = store_mod.now_iso
    store_mod.now_iso = lambda: data["today"]
    rows = []
    try:
        for q in data["questions"]:
            gold = {ids[g] for g in q["gold"]}
            t = time.perf_counter()
            pack = [i["id"] for i in memory.recall_items(q["q"])]
            ms = (time.perf_counter() - t) * 1000
            deep = [i["id"] for i in memory.search_items([q["q"]])]
            rank = next((n for n, i in enumerate(pack, 1) if i in gold), None)
            deep_rank = next((n for n, i in enumerate(deep, 1) if i in gold), None)
            rows.append({"q": q["q"], "paraphrase": q["paraphrase"], "rank": rank, "deep_rank": deep_rank,
                         "ms": round(ms, 3), "pack": len(pack)})
    finally:
        store_mod.now_iso = real_now
    return summarize(rows)


def summarize(rows: list[dict]) -> dict:
    def block(rs):
        if not rs:
            return {}
        ms = sorted(r["ms"] for r in rs)
        return {"n": len(rs),
                "pack recall@6 %": round(100 * sum(1 for r in rs if r["rank"] and r["rank"] <= K) / len(rs), 1),
                "tool recall@6 %": round(100 * sum(1 for r in rs if r["deep_rank"] and r["deep_rank"] <= K) / len(rs),
                                         1),
                "mean rank found": round(statistics.mean(r["rank"] for r in rs if r["rank"]), 2)
                if any(r["rank"] for r in rs) else None,
                "ms p50": round(statistics.median(ms), 2), "ms p95": round(ms[int(round(0.95 * (len(ms) - 1)))], 2)}
    return {"all": block(rows), "direct": block([r for r in rows if not r["paraphrase"]]),
            "paraphrase": block([r for r in rows if r["paraphrase"]]),
            "missed": [r["q"] for r in rows if not (r["rank"] and r["rank"] <= K)]}


def run(memory, store_mod, path: Path = FIXTURE) -> dict:
    """Fill `memory` (empty, in a temp folder) from the fixture and measure it."""
    if not available(memory):
        return {"error": "this memory has no item store with a recall pack yet"}
    data = load(path)
    t = time.perf_counter()
    ids = fill(memory, store_mod, data)
    out = evaluate(memory, store_mod, data, ids)
    out["items"] = len(ids)
    out["fill s"] = round(time.perf_counter() - t, 1)
    return out
