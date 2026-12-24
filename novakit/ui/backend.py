"""Backend: the data behind the window's API. Reads and edits go through the store, memory, skills and settings; every
change bumps a version, so open windows know what to load again. The Mac side of it is in backend_app.py."""
from __future__ import annotations

import importlib
import os
import re
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

from novakit.assistant import schedule as schedule_mod
from novakit.ui import api_shapes, control, dev_fake, settings_view, window_edits
from novakit.ui.api_errors import BadRequest, NotFound, Unavailable
from novakit.ui.backend_app import AppMixin

TASK_STATUSES = ("active", "waiting_on_user", "done", "dropped")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,80}$")


def _construct(klass, kwargs, explicit):
    if not explicit:
        try:
            return klass()
        except TypeError:
            pass
    try:
        return klass(**kwargs)
    except TypeError:
        return klass(*kwargs.values())


class Backend(AppMixin):
    """Adapts the data modules for the API and tracks changes for live updates."""

    def __init__(self, store, memory, skills, settings, *, fake=False, sources=None, data_dir_path=None):
        self.store, self.memory, self.skills, self.settings = store, memory, skills, settings
        self.fake = fake
        self.sources = sources or {}
        self.data_dir = Path(data_dir_path) if data_dir_path else None
        self.version = 1
        self.cond = threading.Condition()
        self.events: deque = deque(maxlen=300)
        self.nova_state: dict = {}
        self._watch_stop = threading.Event()
        self._watch_thread = None
        # for the parts in backend_app.py, each made on first use
        self._cached: dict = {}            # key -> (time, answer)
        self._history = self._prefs = self._setup = None
        self._fake_listening = self._fake_login = True
        for obj in (store, memory, skills, settings):
            notifier = getattr(obj, "notifier", None)
            if notifier is not None and hasattr(notifier, "listeners"):
                if self._on_fake_change not in notifier.listeners:
                    notifier.listeners.append(self._on_fake_change)
                break

    # -- construction ----------------------------------------------------------
    @classmethod
    def auto(cls, force_fake: bool = False) -> "Backend":
        if force_fake or os.environ.get("NOVA_UI_FAKE") == "1":
            return cls.fake_backend()
        ddir = control.data_dir()
        specs = [
            ("store", "novakit.core.store", "Store", {"path": ddir / "nova.db"}),
            ("memory", "novakit.brain.memory.memory", "Memory", {"dir": ddir / "memory"}),
            ("skills", "novakit.brain.memory.skills", "Skills", {"dir": ddir / "skills"}),
            ("settings", "novakit.settings", "Settings", {"path": ddir / "settings.json"}),
        ]
        objs, sources = {}, {}
        for key, modname, clsname, kwargs in specs:
            try:
                mod = importlib.import_module(modname)
                klass = getattr(mod, clsname)
                objs[key] = _construct(klass, kwargs, explicit=bool(os.environ.get("NOVA_DATA_DIR")))
                sources[key] = "real"
            except Exception as exc:
                objs[key] = None
                sources[key] = f"missing ({type(exc).__name__}: {exc})"[:200]
        if all(v is None for v in objs.values()):
            return cls.fake_backend()
        return cls(objs["store"], objs["memory"], objs["skills"], objs["settings"],
                   sources=sources, data_dir_path=ddir)

    @classmethod
    def fake_backend(cls) -> "Backend":
        st, mem, sk, se, _ = dev_fake.make_fake()
        b = cls(st, mem, sk, se, fake=True,
                sources={k: "sample" for k in ("store", "memory", "skills", "settings")})
        b.nova_state = {"state": "sleeping"}
        return b

    # -- change tracking -------------------------------------------------------
    def _on_fake_change(self, area):
        self.bump(area)

    def bump(self, area: str, kind: str = "changed", data=None) -> int:
        with self.cond:
            self.version += 1
            self.events.append({"v": self.version, "kind": kind, "area": area, "data": data, "ts": time.time()})
            self.cond.notify_all()
            return self.version

    def publish(self, kind: str, data=None) -> int:
        if kind == "state" and isinstance(data, dict):
            self.nova_state = dict(data)
        area = {"message": "thread", "notice": "notices", "task": "tasks"}.get(kind, kind)
        return self.bump("meeting" if area.startswith("meeting.") else area, kind=kind, data=data)

    def wait(self, since: int, timeout: float) -> dict:
        deadline = time.monotonic() + max(0.0, min(timeout, 60.0))
        with self.cond:
            while self.version <= since:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self.cond.wait(left)
            evs = [e for e in self.events if e["v"] > since]
            # some events are gone (the ring is full) or will not fit in this answer: the window reloads
            if since and evs and (evs[0]["v"] > since + 1 or len(evs) > 40):
                areas = ["all"]
            else:
                areas = sorted({e["area"] for e in evs})
            return {"version": self.version, "areas": areas, "events": evs[-40:], "state": self.nova_state}

    def start_watching(self, interval: float = 0.8):
        if self.fake or self.data_dir is None or self._watch_thread:
            return
        self._watch_thread = threading.Thread(target=self._watch, args=(interval,), name="ui-watch", daemon=True)
        self._watch_thread.start()

    def stop_watching(self):
        self._watch_stop.set()

    def _paths(self):
        d = self.data_dir
        out = {"thread": [d / "nova.db", d / "nova.db-wal"], "settings": [d / "settings.json"]}
        mem = Path(getattr(self.memory, "dir", None) or d / "memory")
        sk = Path(getattr(self.skills, "dir", None) or d / "skills")
        out["memory"] = sorted(mem.glob("*")) if mem.is_dir() else []
        out["skills"] = sorted(sk.glob("*/SKILL.md")) if sk.is_dir() else []
        return out

    @staticmethod
    def _sig(paths):
        sig = []
        for p in paths:
            try:
                st = p.stat()
                sig.append((str(p), st.st_mtime_ns, st.st_size))
            except OSError:
                sig.append((str(p), 0, 0))
        return tuple(sig)

    def _watch(self, interval):
        last = {k: self._sig(v) for k, v in self._paths().items()}
        while not self._watch_stop.wait(interval):
            try:
                now = {k: self._sig(v) for k, v in self._paths().items()}
            except Exception:
                continue
            for area, sig in now.items():
                if sig != last.get(area):
                    if area == "thread":
                        for a in ("thread", "tasks", "notices"):
                            self.bump(a)
                    else:
                        self.bump(area)
            last = now

    # -- reads -----------------------------------------------------------------
    def _need(self, name):
        obj = getattr(self, name)
        if obj is None:
            raise Unavailable(f"Nova's {name} is not available yet.")
        return obj

    def control(self, cmd: str, timeout: float = 3.0) -> dict:
        """Send a command to Nova over the control socket (sample mode answers itself)."""
        reply = control.send({"cmd": cmd}, timeout=timeout)
        if reply.get("unreachable") and self.fake:
            if cmd == "pause_listening":
                self._fake_listening = False
            elif cmd == "resume_listening":
                self._fake_listening = True
            return {"ok": True, "running": True, "listening": self._fake_listening,
                    "state": self.nova_state.get("state", "sleeping"), "sample": True}
        return reply

    def status(self) -> dict:
        reply = self.control("status", timeout=0.6)
        return {
            "fake": self.fake,
            "sources": self.sources,
            "version": self.version,
            "nova": {k: v for k, v in reply.items() if k != "unreachable"} if reply.get("ok") else
                    {"ok": False, "running": False},
            "state": self.nova_state,
        }

    def thread(self, offset: int, limit: int) -> dict:
        store = self._need("store")
        rows = store.recent_sessions(limit=offset + limit + 1)
        page = rows[offset:offset + limit]
        sessions = []
        for s in reversed(page):
            ns = api_shapes.norm_session(s)
            ns["messages"] = [api_shapes.norm_message(m) for m in store.session_messages(ns["id"])]
            ns["messages"].sort(key=lambda m: (m["ts"] or 0, m["id"] or 0))
            if ns["started"] is None and ns["messages"]:
                ns["started"] = ns["messages"][0]["ts"]
            sessions.append(ns)
        return {"sessions": sessions, "has_more": len(rows) > offset + limit, "offset": offset}

    def sessions(self, limit: int) -> list:
        return [api_shapes.norm_session(s) for s in self._need("store").recent_sessions(limit=limit)]

    def session_messages(self, sid: int) -> list:
        msgs = [api_shapes.norm_message(m) for m in self._need("store").session_messages(sid)]
        msgs.sort(key=lambda m: (m["ts"] or 0, m["id"] or 0))
        return msgs

    def search(self, q: str, limit: int) -> list:
        q = q.strip()
        if not q:
            return []
        return [api_shapes.norm_hit(h) for h in self._need("store").search(q, limit=limit)]

    def tasks(self, status: str | None) -> list:
        if status and status not in TASK_STATUSES:
            raise BadRequest("Unknown task status.")
        return [api_shapes.norm_task(t) for t in self._need("store").list_tasks(status=status)]

    def schedules(self) -> list:
        """What the user scheduled, the next one first (novakit/assistant/schedule.py)."""
        now = datetime.now()
        rows = [schedule_mod.view(i, now) for i in schedule_mod.Schedules(self._need("store"), lambda *a: None).items()]
        return sorted(rows, key=lambda r: (r["paused"], r["next"] or float("inf")))

    def change_schedule(self, n: int, action: str) -> dict:
        if action not in ("pause", "resume", "remove"):
            raise BadRequest("Pause, resume or remove it here; say anything else to Nova.")
        sch = schedule_mod.Schedules(self._need("store"), lambda *a: None)
        if sch.get(n) is None:
            raise NotFound("That is no longer scheduled.")
        sch.run_tool({"action": action, "id": n})
        self.bump("tasks")
        return {"id": n}

    def notices(self, limit: int, unread_only: bool) -> list:
        return [api_shapes.norm_notice(n) for n in self._need("store").list_notices(limit=limit, unread_only=unread_only)]

    def memory_items(self, past: bool = False) -> list:
        """What Nova knows, newest first; with past, also what faded or is no longer true."""
        mem = self._need("memory")
        return [api_shapes.norm_memory_item(i, mem.strength(i)) for i in reversed(mem.items())
                if i["status"] != "merged" and (past or (i["status"] == "live" and not i["valid_until"]))]

    def skills_index(self) -> list:
        return [api_shapes.norm_skill(s) for s in self._need("skills").index()]

    def skill_text(self, name: str) -> str:
        if not NAME_RE.match(name):
            raise BadRequest("That is not a valid skill name.")
        sk = self._need("skills")
        reader = getattr(sk, "read", None)
        if callable(reader):
            text = reader(name)
            if text is not None:
                return text
        base = getattr(sk, "dir", None) or getattr(sk, "path", None) or getattr(sk, "root", None)
        if base:
            f = Path(base) / name / "SKILL.md"
            try:
                if f.resolve().is_relative_to(Path(base).resolve()) and f.is_file():
                    return f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                pass
        if name not in {s["name"] for s in self.skills_index()}:
            raise NotFound("No skill with that name.")
        return sk.load(name)

    def settings_view(self) -> dict:
        se = self._need("settings")
        raw = se.get()
        try:
            desc = se.describe() if hasattr(se, "describe") else ""
        except Exception:
            desc = ""
        history = None
        if hasattr(se, "history"):
            try:
                history = se.history(limit=20)
            except Exception:
                history = None
        return settings_view.view(raw, desc, history)

    # -- writes ----------------------------------------------------------------
    def add_task(self, title: str, details: str = "", status: str = "active") -> dict:
        title = (title or "").strip()
        if not title:
            raise BadRequest("A task needs a title.")
        if len(title) > 300 or len(details or "") > 4000:
            raise BadRequest("That task is too long.")
        if status not in TASK_STATUSES:
            raise BadRequest("Unknown task status.")
        try:
            tid = self._need("store").add_task(title, details=details or "", status=status, source="user")
        except ValueError as exc:
            raise BadRequest(str(exc)) from None
        self.bump("tasks")
        return {"id": tid}

    def update_task(self, tid: int, fields: dict) -> dict:
        allowed = {k: v for k, v in fields.items() if k in ("title", "details", "status", "due_at")}
        if not allowed:
            raise BadRequest("Nothing to change.")
        if "status" in allowed and allowed["status"] not in TASK_STATUSES:
            raise BadRequest("Unknown task status.")
        if "title" in allowed:
            allowed["title"] = str(allowed["title"]).strip()
            if not allowed["title"] or len(allowed["title"]) > 300:
                raise BadRequest("A task needs a short title.")
        if "details" in allowed:
            allowed["details"] = str(allowed["details"] or "")[:4000]
        if "due_at" in allowed and allowed["due_at"] is not None:
            if api_shapes.to_ts(allowed["due_at"]) is None:
                raise BadRequest("That due date is not readable.")
        try:
            self._need("store").update_task(tid, **allowed)
        except KeyError:
            raise NotFound("No task with that id.") from None
        except ValueError as exc:
            raise BadRequest(str(exc)) from None
        self.bump("tasks")
        return {"id": tid}

    def memory_add(self, body: dict) -> dict:
        text = " ".join(str(body.get("text", "")).split())
        if not text:
            raise BadRequest("Write something to remember.")
        mem = self._need("memory")
        before = len(mem.items())
        try:
            mem.remember(text, importance=3, pinned=True, source="window")
        except ValueError as exc:
            raise BadRequest(str(exc)) from None
        changed = len(mem.items()) != before
        if changed:
            self.bump("memory")
        return {"ok": changed, "message": "" if changed else "Nova already remembers that."}

    def memory_item_action(self, mid: int, body: dict) -> dict:
        """edit (text), pin, unpin or forget one thing Nova knows."""
        mem = self._need("memory")
        if mem.item(mid) is None:
            raise NotFound("Nova does not know that any more.")
        action = body.get("action")
        try:
            if action == "edit":
                text = " ".join(str(body.get("text", "")).split())
                if not text:
                    raise BadRequest("Write the corrected text, or forget it instead.")
                mem.relate(mid, "correct", text, source="window")
            elif action in ("pin", "unpin"):
                mem.pin(mid, action == "pin")
            elif action == "forget":
                mem.forget([mid], "window")
            else:
                raise BadRequest("Action must be edit, pin, unpin or forget.")
        except ValueError as exc:
            raise BadRequest(str(exc)) from None
        self.bump("memory")
        return {"ok": True, "message": ""}

    def update_settings(self, body: dict) -> dict:
        se = self._need("settings")
        before = se.get()
        before.pop("changes", None)
        if isinstance(body.get("add_rule"), str):
            rule = " ".join(body["add_rule"].split())
            if not rule or len(rule) > 600:
                raise BadRequest("Write the rule as one short sentence.")
            if hasattr(se, "add_rule"):
                msg = window_edits.call_with_source(se.add_rule, rule)
            else:
                msg = window_edits.call_with_source(se.update, {"rules": list(before.get("rules", [])) + [rule]})
        elif isinstance(body.get("remove_rule"), str):
            rule = body["remove_rule"]
            rules = list(before.get("rules", []))
            if rule not in rules:
                raise NotFound("That rule is not there anymore.")
            msg = window_edits.call_with_source(se.remove_rule, rule) if hasattr(se, "remove_rule") else ""
            after = se.get().get("rules", [])
            if rule in after:  # substring matched several rules, so set the list directly
                msg = window_edits.call_with_source(se.update, {"rules": [r for r in rules if r != rule]})
        else:
            changes = body.get("set")
            if not isinstance(changes, dict) or not changes:
                raise BadRequest("Send the settings to change under \"set\".")
            try:
                patch = settings_view.build_patch(before, changes)
            except ValueError as exc:
                raise BadRequest(str(exc)) from None
            msg = window_edits.call_with_source(se.update, patch)
        after = se.get()
        after.pop("changes", None)
        changed = after != before
        if changed:
            self.bump("settings")
        msg = str(msg or "")
        ok = changed or "already" in msg.lower()
        return {"ok": ok, "changed": changed,
                "message": "" if changed else window_edits.friendly_settings_message(msg),
                "settings": self.settings_view()}

    def mark_notice_read(self, nid: int):
        try:
            self._need("store").mark_notice(nid, read=True)
        except KeyError:
            raise NotFound("No notice with that id.") from None
        self.bump("notices")
