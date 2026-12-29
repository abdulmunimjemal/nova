"""A meeting as text: one line of it, what it came to, and the whole record, which is read in parts and never cut."""
from __future__ import annotations

from datetime import datetime

from novakit.assistant.meeting.context import clock, render
from novakit.assistant.meeting.notes import open_items
from novakit.assistant.meeting.pages import page_text
from novakit.brain.memory.wiki import Wiki

PART = 24_000                    # characters of one read
SECTIONS = (("left", "Where it was left"), ("open", "Still open"), ("ready", "Have ready"))


def index_line(row: dict) -> str:
    """number | day | title | people | result"""
    return (f"{row['id']} | {datetime.fromtimestamp(row['started']):%Y-%m-%d %A %H:%M} | {row['title'] or row['app']} | "
            f"{', '.join(row['people'][:8])} | {row['summary_line'][:200]}")


def result(store, row: dict) -> str:
    """What a meeting came to, for the one after it: summary, decisions, and what is open."""
    notes = store.notes(row["id"])
    body = (notes or {}).get("body") or {}
    out = [body.get("summary") or row["summary_line"]]
    out += [f"Decided: {p['text']}" for p in body.get("decisions") or []]
    done = [a for a in store.actions(row["id"]) if a["state"] != "no"]
    out += [f"Open then: {t}" for t in open_items(notes, done)]
    out += [f"The person took this on as a task: {a['text']}" for a in done if a["state"] == "accepted"]
    return "\n".join(x for x in out if x)


def brief_text(brief: dict) -> str:
    """A brief as lines, each with the sources it rests on."""
    body = brief["body"]
    names = {s["n"]: " ".join(x for x in (s["title"] or s["label"], str(s.get("when") or "")[:10]) if x) for s in body.get("sources") or []}

    def line(p, text):
        return f"- {text} ({'; '.join(names[n] for n in p['sources'])})"
    out = [body["about"]["text"]] * bool(body.get("about"))
    out += [line(p, f"{p['name']}: {p['text']}") for p in body.get("people") or []]
    for key, title in SECTIONS:
        if points := body.get(key):
            out += [f"{title}:", *(line(p, p["text"]) for p in points)]
    return "\n".join(out + [x for x in (body.get("line"), *body.get("missing", [])) if x])


def text(store, mid: int, wiki: Wiki | None = None) -> str:
    """Everything that is kept of a meeting. "" when there is no such meeting."""
    m = store.get(mid)
    if m is None:
        return ""
    notes, lines, speakers = store.notes(mid), store.lines(mid), store.speakers(mid)
    times = {ln["id"]: ln["t0"] for ln in lines}
    out = [page_text(m, notes or {"body": {}}, store.actions(mid), speakers, times).strip()]
    if not notes:
        out.append(m["notes_reason"] or "There are no notes yet.")
        if marks := store.marks(mid):
            out.append("## Own notes\n" + "\n".join(f"- {x['text']} ({clock(x['t'])})" for x in marks))
    if m["about"]:
        out.append(f"What the person says about it: {m['about']}")
    if voices := [f"- {s['name'] or f'person {s["id"]}'}{'' if s['sure'] or not s['name'] else ' (a guess)'}: {s['lines']} lines"
                  for s in speakers]:
        out.append("## Who spoke\n" + "\n".join(voices))
    if last := store.previous(m["series_key"], m["started"]):
        out.append(f"The meeting before it in the series: {index_line(last)}")
    if brief := store.brief_of(mid):
        out.append("## Brief before it\n" + brief_text(brief))
    if cards := [c for c in store.cards(mid) if c["text"]]:
        out.append("## Help on the screen during it (nobody said this)\n" + "\n".join(
            f"- {clock(c['t'])} {c['question'] or c['kind']}: {c['text']}" for c in cards))
    if wiki and m["page"]:
        page = wiki.rel(m["page"])
        linked = [p for p in wiki.pages() if p != page and page in wiki.targets(p, wiki.read(p))]
        out.append("## Pages (read them with memory_page)\n" + "\n".join(f"- {p}" for p in (page, *linked)))
    out.append("## Transcript\n" + (render(lines) or "It is not kept any more."))
    return "\n\n".join(out)


def parts(whole: str, size: int = PART) -> list[str]:
    """The text in pieces that end at a line's end. Together they are the whole text."""
    out, at = [], 0
    while len(whole) - at > size:
        end = whole.rfind("\n", at + 1, at + size) + 1 or at + size
        out.append(whole[at:end])
        at = end
    return out + [whole[at:]]
