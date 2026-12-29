"""Nova's learning loop: after a conversation ends, look back at it and learn.

One model call with a structured (JSON schema) answer gives: a title and short summary for the history view, memory
items (new ones, or how they relate to known ones: refine, change, correct), the known items that came up again, what
the person asked to forget, and optionally a skill to create or improve. Code checks every item (it must cite a line
the person said, dates must parse, a target must be one that was shown) before saving it. When a new item is of the
same kind and about the same entity as a current one, one small second call asks only whether it replaces it.

Portions adapted from Hermes Agent, Copyright (c) 2025 Nous Research, MIT License
(agent/background_review.py): the combined memory and skill review prompt, the grounding rule,
the "do not capture" list, read-before-write for skill updates, and limits on unattended
destructive memory edits.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Callable

from novakit.brain import providers
from novakit.core import user as user_profile
from novakit.brain.memory.render import stamp
from novakit.brain.memory.writer import Provenance
from novakit.brain.memory.memory import KINDS, Memory, scan_text, strip_date_mark
from novakit.brain.memory.skills import Skills, normalize_name
from novakit.brain.providers import runtime_errors, wire
from novakit.brain.memory.reflect_prompts import (
    REFLECT_PROMPT,
    SCHEMA,
)
from novakit.brain.memory.reflect_update import _day_of_month, _fold, _grain, _told, forget_rest, update_check
from novakit.brain.memory.reflect_update import _clip, _record

log = logging.getLogger("nova.reflect")

DEFAULT_MODEL = "claude-haiku-5-5"      # without settings; with them, providers.background_model()
MAX_TOKENS = 8000
MAX_TRANSCRIPT_CHARS = 60_000
MAX_ITEMS = 12
MAX_REWRITES = 5              # change or correct per conversation; every change is logged anyway
KNOWN_SHOWN = 40
MAX_ATTEMPTS = 3




def _transcript(messages: list[dict]) -> str:
    """The conversation, each line with its message id and its day and time, so relative times can be resolved from
    the line that said them."""
    lines = []
    for m in messages:
        role, text = m["role"], m.get("text") or ""
        head = f"[{m.get('id', '')}] {stamp(m.get('ts') or '')}"
        if role == "user":
            lines.append(f"{head} {user_profile.fill('{User}')}: {_clip(text, 3000)}")
        elif role == "nova":
            lines.append(f"{head} Nova: {_clip(text, 3000)}")
        elif role == "tool":
            meta = m.get("meta") or {}
            name = meta.get("tool") or meta.get("name") or "tool"
            lines.append(f"{head} (tool {name}) {_clip(text, 400)}")
        else:
            lines.append(f"{head} (event) {_clip(text, 400)}")
    out = "\n".join(lines)
    if len(out) > MAX_TRANSCRIPT_CHARS:
        keep = MAX_TRANSCRIPT_CHARS
        out = out[: keep // 4] + "\n... (middle of the conversation omitted) ...\n" + out[-(keep * 3 // 4):]
    return out


def _skills_in_play(messages: list[dict], skills: Skills) -> dict[str, str]:
    """Full text of skills that were loaded, saved or named in the conversation (read-before-write)."""
    names = {s["name"] for s in skills.index()}
    used: list[str] = []
    for m in messages:
        meta = m.get("meta") or {}
        tool = meta.get("tool") or meta.get("name")
        arg = (meta.get("input") or {}).get("name") if isinstance(meta.get("input"), dict) else None
        if tool in ("use_skill", "save_skill", "improve_skill") and arg:
            used.append(normalize_name(arg))
        text = (m.get("text") or "").lower()
        used.extend(n for n in names if n in text)
    out = {}
    for n in dict.fromkeys(used):
        if n in names and len(out) < 4:
            text = skills.read(n)
            if text:
                out[n] = text
    return out




EARLIER_SHOWN = 8


def _earlier(store, sid: int, messages: list[dict]) -> list[dict]:
    """Earlier conversations the learning step may rewrite when something is to be forgotten: the latest few and the
    ones whose words match what was said now."""
    try:
        here = store.lineage_root(sid)
        seen, out = set(), []
        said = " ".join(m.get("text") or "" for m in messages if m["role"] == "user")[:400]
        found = [store.get_session(h["session_id"]) for h in store.search(said, limit=5, skip=sid)] if said else []
        for s in store.recent_sessions(5 + 8) + found:
            if not s or s["id"] in seen or store.lineage_root(s["id"]) == here or not (s.get("summary") or s.get("title")):
                continue
            seen.add(s["id"])
            out.append(s)
        return out[:EARLIER_SHOWN]
    except Exception:
        return []


def _fallback_title(messages: list[dict]) -> str:
    first = next((m["text"] for m in messages if m["role"] == "user" and (m.get("text") or "").strip()), "")
    return _clip(" ".join(first.split()), 60) or "Short conversation"


_APPLIED_PREFIXES = ("Saved", "Updated", "Removed", "Improved")


def _without_forgotten(memory: Memory, data: dict) -> dict:
    """The model's answer, less what touches something forgotten after it read the conversation (by the one-way marks):
    such items are left out, and a title or summary holding it is left empty."""
    def gone(*texts) -> bool:
        return any(memory.forgotten_words(str(t or "")) for t in texts)
    out = dict(data)
    out["memories"] = [m for m in data.get("memories") or [] if not gone(
        m.get("text"), m.get("cues"), *(a.get("name") for a in m.get("about") or []))]
    for k in ("title", "summary"):
        if gone(data.get(k)):
            out[k] = "Conversation" if k == "title" else ""
    return out


def reflect(store, memory: Memory, skills: Skills, client_factory: Callable[[], Any], session_id: int,
            settings=None, model: str | None = None) -> dict:
    """Learn from one finished conversation. Never raises; returns what changed. Every write says it came from this
    learning step over this conversation."""
    with memory.by(Provenance("reflect", session_id=session_id, source="reflect")):
        return _reflect(store, memory, skills, client_factory, session_id, settings, model)


def _reflect(store, memory: Memory, skills: Skills, client_factory: Callable[[], Any], session_id: int,
             settings=None, model: str | None = None) -> dict:
    result: dict[str, Any] = {"ok": False, "session_id": session_id, "title": None, "summary": None,
                              "memory": [], "added": [], "skill": None}
    try:
        messages = store.session_messages(session_id)
    except Exception as e:
        result["error"] = f"could not read the conversation: {e}"
        return result
    cfg, model, min_user = _learning_setup(settings, model)

    user_turns = sum(1 for m in messages if m["role"] == "user" and (m.get("text") or "").strip())
    if user_turns < max(1, min_user):
        title = _fallback_title(messages) if messages else "Empty conversation"
        store.end_session(session_id, title=title)
        store.mark_reflected(session_id)
        result.update(ok=True, title=title, skipped="too short to learn from")
        return result

    in_play = _skills_in_play(messages, skills)
    earlier = _earlier(store, session_id, messages)
    known = memory.related(" ".join(m.get("text") or "" for m in messages if m["role"] in ("user", "nova")),
                           KNOWN_SHOWN)
    prompt = _build_prompt(messages, known, earlier, in_play, skills, cfg)

    attempts_key = f"reflect_attempts:{session_id}"
    if runtime_errors.TRACKER.deferred():
        # No connection or no credit: nothing is asked, no attempt is used up; the conversation stays for the next time.
        result["deferred"] = True
        return result
    gen = memory.forget_gen()           # something forgotten while the model reads must not come back
    try:
        client = client_factory()
        resp = client.messages.create(
            model=model,
            max_tokens=MAX_TOKENS,
            system=user_profile.fill(REFLECT_PROMPT),
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        )
    except Exception as e:  # network, auth, rate limit: try again next time, up to MAX_ATTEMPTS
        runtime_errors.note_failure("", e)
        return _failed(store, session_id, messages, result, attempts_key, f"{type(e).__name__}")

    result["usage"] = wire.usage_line(getattr(resp, "usage", None))
    stop = getattr(resp, "stop_reason", None)
    if stop == "refusal":
        store.end_session(session_id, title=_fallback_title(messages))
        store.mark_reflected(session_id)
        result["error"] = "the model declined to review this conversation"
        return result
    if stop not in ("end_turn", "stop_sequence"):
        return _failed(store, session_id, messages, result, attempts_key, f"stopped early ({stop})")
    text = next((b.text for b in getattr(resp, "content", []) if getattr(b, "type", "") == "text"), "")
    try:
        data = wire.loads_json(text)
    except ValueError:
        return _failed(store, session_id, messages, result, attempts_key, "the answer was not valid JSON")

    if memory.forget_gen() != gen:
        data = _without_forgotten(memory, data)
        messages = store.session_messages(session_id)
    title = _clip(" ".join(str(data.get("title") or "").split()), 80) or _fallback_title(messages)
    summary = _clip(str(data.get("summary") or "").strip(), 800)
    store.end_session(session_id, title=title, summary=summary)
    result.update(title=title, summary=summary)

    shown = {k["id"] for k in known}
    _apply_items(memory, data, messages, shown, session_id, result)
    _apply_follow_ups(memory, data, shown, result, messages, cfg, client, model)

    _apply_forgotten(store, memory, client, model, data, shown, earlier, messages, session_id, result)

    _apply_skill(skills, data, in_play, result)

    store.mark_reflected(session_id)
    _clear_attempts(store, attempts_key)
    result["ok"] = True
    return result


def _learning_setup(settings, model: str | None) -> tuple[dict, str, int]:
    """The settings, the model to ask and how many user messages a conversation needs to be learned from."""
    cfg = settings.get() if settings is not None else {}
    if not model and cfg:
        model = providers.background_model(cfg)
    min_user = int((cfg.get("learning") or {}).get("min_user_messages", 1))
    if cfg and not (cfg.get("learning") or {}).get("reflect_after_sessions", True):
        min_user = 10 ** 9  # learning turned off: keep titles, skip the Claude call
    return cfg, model or DEFAULT_MODEL, min_user


def _clear_attempts(store, attempts_key: str) -> None:
    try:
        store.set_state(attempts_key, None)
    except Exception:
        pass


def _apply_follow_ups(memory: Memory, data: dict, shown: set[int], result: dict, messages: list[dict], cfg: dict,
                      client, model: str) -> None:
    """What came up again, the follow-ups, and the check on what was just added or changed."""
    try:
        memory.came_up([i for i in data.get("came_up") or [] if i in shown])
        for f in data.get("follow_ups") or []:
            if f.get("id") in shown:
                memory.set_follow_up(int(f["id"]), f.get("state") or "")
    except Exception as e:
        log.warning("came_up or follow_ups failed: %s", e)
    if (result["added"] or result.get("changed")) and (cfg.get("learning") or {}).get("update_check", True):
        said = {o["id"]: o.get("said") or [] for o in result["memory"] if o.get("id")}
        text_of = {m["id"]: m.get("text") or "" for m in messages if m["role"] == "user"}
        lines = {mid: [text_of[i] for i in ids if i in text_of] for mid, ids in said.items()}
        result["update_check"] = update_check(memory, result["added"], client, model, result.get("changed"), lines)


def _build_prompt(messages: list[dict], known: list[dict], earlier: list[dict], in_play: dict, skills: Skills,
                  cfg: dict) -> str:
    """What the model reads to learn from one conversation: known items, earlier conversations, skills, rules, the
    transcript."""
    index = "\n".join(f"- {s['name']}: {s['description']}" for s in skills.index()) or "(none yet)"
    shown = "\n\n".join(f"=== skill '{n}' (full text) ===\n{t}" for n, t in in_play.items()) or "(none)"
    when = stamp(messages[0].get("ts") or "") if messages else ""
    return (f"THE CONVERSATION STARTED {when}\n\n"
              "KNOWN ITEMS (what Nova already knows that may bear on this; \"until\" marks one no longer true)\n"
              + ("\n".join(_record(k) for k in known) or "(none)") + "\n\n"
              "EARLIER CONVERSATIONS (title and summary; rewrite one only under forgotten)\n"
              + ("\n".join(json.dumps({"session_id": e["id"], "day": stamp(e["started_at"])[:15], "title": e["title"],
                                       "summary": e["summary"]}, ensure_ascii=False) for e in earlier) or "(none)")
              + "\n\n"
              f"ALL SKILLS (names and descriptions)\n{index}\n\n"
              f"SKILLS SHOWN IN FULL (the only ones you may update)\n{shown}\n\n"
              f"STANDING RULES {user_profile.name().upper()} SET\n" + ("\n".join(f"- {r}" for r in cfg.get("rules", [])) or "(none)") +
              f"\n\nTHE CONVERSATION\n{_transcript(messages)}")


def _apply_forgotten(store, memory: Memory, client, model: str, data: dict, shown: set[int], earlier: list[dict],
                     messages: list[dict], session_id: int, result: dict) -> None:
    """Carries out what the person asked to forget in this conversation, and fills result["forgotten"]."""
    earlier_ids = {e["id"] for e in earlier}
    result["forgotten"] = []
    for f in (data.get("forgotten") or [])[:5]:
        words = [str(w) for w in f.get("words") or []][:8]
        ids = [i for i in f.get("ids") or [] if i in shown]
        if words:      # an id must be about what the words pick out: forgetting the wrong thing cannot be undone
            ids = [i for i in ids if i in set(memory.holding(words))]
        gone = memory.forget(ids, source="reflect", words=words, sessions=[session_id])
        store.wipe_messages([i for i in f.get("said_in") or [] if i in {m["id"] for m in messages}])
        kept = [int(k["id"]) for k in (f.get("kept") or [])[:8] if int(k.get("id") or 0) in shown
                and int(k["id"]) not in ids and memory.scrub(int(k["id"]), k.get("text") or "", words)]
        rewritten = []
        for e in (f.get("earlier") or [])[:EARLIER_SHOWN]:
            esid = int(e.get("session_id") or 0)
            if esid in earlier_ids and esid != session_id:
                store.end_session(esid, title=_clip(" ".join(str(e.get("title") or "").split()), 80) or "Conversation",
                                  summary=_clip(str(e.get("summary") or "").strip(), 800))
                rewritten.append(esid)
        result["forgotten"].append({"what": str(f.get("what") or "")[:200], "items": gone, "words": words,
                                    "kept": kept, "rewritten": rewritten})
    if result["forgotten"]:
        result["forget_rest"] = forget_rest(memory, client, model, result["forgotten"], session_id)
        # a conversation that asked to forget keeps no summary: even one that leaves the thing out would tell of the
        # request, and a summary is what later conversations see of it
        store.end_session(session_id, title="Conversation", summary="")


def _apply_skill(skills: Skills, data: dict, in_play: dict, result: dict) -> None:
    """Creates or updates the one skill the model proposed, when the rules allow it."""
    sk = data.get("skill") or {}
    action = sk.get("action", "none")
    if action in ("create", "update") and (sk.get("name") or "").strip():
        name = normalize_name(sk["name"])
        if action == "update" and name not in in_play:
            msg = f"skipped: '{name}' was not shown in full, so it was not updated"
        elif action == "create" and skills.exists(name) and name not in in_play:
            msg = f"skipped: a skill named '{name}' already exists"
        else:
            msg = skills.save(name, sk.get("description", ""), sk.get("body", ""), source="reflect")
        result["skill"] = {"action": action, "name": name, "applied": msg.startswith(_APPLIED_PREFIXES),
                           "result": msg}


def _apply_items(memory: Memory, data: dict, messages: list[dict], shown: set[int], sid: int, result: dict) -> None:
    """Saves the items the model returned, after the structural checks; each outcome goes into result["memory"]."""
    said_by_user = {m["id"] for m in messages if m["role"] == "user"}
    all_ids = {m["id"] for m in messages}
    rewrites = 0
    for it in (data.get("memories") or [])[:MAX_ITEMS]:
        text = strip_date_mark(str(it.get("text") or ""))
        rel, target = it.get("relation") or "add", int(it.get("target_id") or 0)
        kind = it.get("kind") if it.get("kind") in KINDS else "fact"
        said = [i for i in it.get("said_in") or [] if i in all_ids]
        out = {"relation": rel, "target_id": target, "kind": kind, "text": text, "applied": False}
        result["memory"].append(out)
        if not text:
            out["result"] = "skipped: empty"
            continue
        if not said or (kind != "procedure" and not set(said) & said_by_user):
            out["result"] = "skipped: it cites no line the person said"
            continue
        if why := scan_text(text):
            out["result"] = why
            continue
        if rel != "add" and target not in shown:
            rel = out["relation"] = "add"
        if rel in ("change", "correct"):
            if rewrites >= MAX_REWRITES:
                out["result"] = "skipped: too many changes at once"
                continue
            rewrites += 1
        about = [{"name": a.get("name"), "type": a.get("type"), "relation": a.get("relation_to_user") or "",
                  "aliases": [str(x) for x in a.get("other_names") or [] if str(x).strip()][:4], "role": a.get("role")}
                 for a in it.get("about") or [] if (a.get("name") or "").strip()]
        fields = {"kind": kind, "about": [{"type": "self"}, *about], "importance": int(it.get("importance") or 2),
                  "private": bool(it.get("private")),
                  "happens_at": it.get("happens_at") or "", "ends_at": it.get("ends_at") or "", "cues": it.get("cues") or "",
                  "precision": it.get("precision") or "", "valid_from": it.get("valid_from") or "",
                  "session": sid, "messages": said}
        # a date stands only on the person's own words: date_from must be found in a line they said that it cites
        heard = " ".join(_fold(m.get("text") or "") for m in messages if m["id"] in said and m["id"] in said_by_user)
        dated = fields["happens_at"] or fields["ends_at"] or fields["valid_from"]
        if kind == "event" and not dated and _told(it.get("date_from") or "", heard):
            # a day of the month said with no month ("the 26th"): code counts it from the line that said it
            line = next((m.get("ts") or "" for m in messages if m["id"] in said and m["id"] in said_by_user), "")
            fields["happens_at"] = dated = _day_of_month(it.get("date_from") or "", line)
            fields["precision"] = "day" if dated else ""
        if dated and not _told(it.get("date_from") or "", heard):
            fields.update(happens_at="", ends_at="", valid_from="", precision="")
            out["undated"] = True
        elif dated and not fields["precision"]:
            fields["precision"] = _grain(it.get("date_from") or "", fields["happens_at"] or fields["valid_from"])
        out["said"] = said
        try:
            if rel == "add":
                same = memory._same_as(text)
                if same:
                    memory.came_up([same])
                    out.update(result="already known: came up", id=same)
                    continue
                fields.pop("kind")
                mid = memory.remember(text, kind=kind, source="reflect", **fields)
                result["added"].append(mid)
            else:
                mid = memory.relate(target, rel, text, source="reflect", **fields)
                if rel in ("change", "correct"):
                    result.setdefault("changed", []).append({"old": target, "new": mid, "relation": rel})
            out.update(applied=True, id=mid, result="saved")
        except ValueError as e:
            out["result"] = str(e)


def _failed(store, sid: int, messages: list[dict], result: dict, key: str, why: str) -> dict:
    attempts = int(store.get_state(key, 0) or 0) + 1
    store.set_state(key, attempts)
    if attempts >= MAX_ATTEMPTS:  # give up: keep a simple title so history still reads well
        store.end_session(sid, title=_fallback_title(messages))
        store.mark_reflected(sid)
    log.warning("reflect session %s failed (attempt %s): %s", sid, attempts, why)
    result["error"] = why
    result["attempts"] = attempts
    return result


def reflect_pending(store, memory: Memory, skills: Skills, client_factory: Callable[[], Any],
                    settings=None, limit: int = 5) -> list[dict]:
    """Catch up on ended conversations that were never reviewed (for Nova's startup)."""
    return [reflect(store, memory, skills, client_factory, s["id"], settings=settings)
            for s in store.pending_reflection(limit)]
