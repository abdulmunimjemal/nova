"""In-memory stand-ins for Store, Memory, Skills and Settings (see ARCHITECTURE.md).

Used by the UI server for development, screenshots and tests when the real
modules are not importable (or when started with --fake). Same method names and
return shapes as the documented interfaces. Nothing here touches disk.
"""

from __future__ import annotations

import copy
import threading
import time
from datetime import datetime, timedelta

from novakit.core.store import Store
from novakit.ui import dev_meeting

_DAY = 86400


def _at(days_ago: int, hh: int, mm: int, now: float | None = None) -> float:
    base = datetime.fromtimestamp(now or time.time()).replace(hour=hh, minute=mm, second=0, microsecond=0)
    return (base - timedelta(days=days_ago)).timestamp()


class _Notifier:
    def __init__(self):
        self.listeners = []

    def changed(self, area: str):
        for fn in list(self.listeners):
            try:
                fn(area)
            except Exception:
                pass


# --------------------------------------------------------------------------- Store
class FakeStore:
    def __init__(self, notifier: _Notifier | None = None):
        self.lock = threading.RLock()
        self.notifier = notifier or _Notifier()
        self.sessions: dict[int, dict] = {}
        self.messages: list[dict] = []
        self.tasks: dict[int, dict] = {}
        self.notices: dict[int, dict] = {}
        self.state: dict = {}
        self._seen: set = set()
        self._ids = {"s": 0, "m": 0, "t": 0, "n": 0}
        self.meetings = Store(":memory:").meetings
        dev_meeting.seed(self.meetings)
        _seed_store(self)

    def _next(self, k):
        self._ids[k] += 1
        return self._ids[k]

    # sessions and messages
    def start_session(self, ts: float | None = None) -> int:
        with self.lock:
            sid = self._next("s")
            self.sessions[sid] = {"id": sid, "started_at": ts or time.time(), "ended_at": None,
                                  "title": None, "summary": None}
        self.notifier.changed("thread")
        return sid

    def end_session(self, sid, title=None, summary=None, ts: float | None = None):
        with self.lock:
            s = self.sessions[sid]
            s["ended_at"] = ts or time.time()
            if title:
                s["title"] = title
            if summary:
                s["summary"] = summary
        self.notifier.changed("thread")

    def add_message(self, sid, role, text, meta=None, ts: float | None = None) -> int:
        with self.lock:
            mid = self._next("m")
            self.messages.append({"id": mid, "session_id": sid, "ts": ts or time.time(),
                                  "role": role, "text": text, "meta": meta or {}})
        self.notifier.changed("thread")
        return mid

    def recent_sessions(self, limit=20):
        with self.lock:
            rows = sorted(self.sessions.values(), key=lambda s: s["started_at"], reverse=True)[:limit]
            out = []
            for s in rows:
                d = dict(s)
                d["message_count"] = sum(1 for m in self.messages if m["session_id"] == s["id"])
                out.append(d)
            return out

    def session_messages(self, sid):
        with self.lock:
            return [dict(m) for m in self.messages if m["session_id"] == int(sid)]

    def search(self, query, limit=8):
        q = (query or "").strip().lower()
        if not q:
            return []
        terms = q.split()
        hits = []
        with self.lock:
            for m in self.messages:
                low = m["text"].lower()
                if all(t in low for t in terms):
                    i = low.find(terms[0])
                    start = max(0, i - 50)
                    snip = ("..." if start else "") + m["text"][start:start + 160]
                    if start + 160 < len(m["text"]):
                        snip += "..."
                    s = self.sessions.get(m["session_id"], {})
                    hits.append({"session_id": m["session_id"], "message_id": m["id"], "ts": m["ts"],
                                 "role": m["role"], "snippet": snip, "session_title": s.get("title")})
        hits.sort(key=lambda h: h["ts"], reverse=True)
        return hits[:limit]

    # tasks
    def add_task(self, title, details="", status="active", source="nova", due_at=None) -> int:
        with self.lock:
            tid = self._next("t")
            now = time.time()
            self.tasks[tid] = {"id": tid, "title": title, "details": details, "status": status,
                               "source": source, "due_at": due_at, "created_at": now, "updated_at": now}
        self.notifier.changed("tasks")
        return tid

    def update_task(self, tid, **fields):
        with self.lock:
            t = self.tasks[int(tid)]
            for k, v in fields.items():
                if k in ("title", "details", "status", "due_at", "source"):
                    t[k] = v
            t["updated_at"] = time.time()
        self.notifier.changed("tasks")

    def list_tasks(self, status=None):
        with self.lock:
            rows = [dict(t) for t in self.tasks.values() if status is None or t["status"] == status]
        rows.sort(key=lambda t: t["updated_at"], reverse=True)
        return rows

    # notices
    def add_notice(self, kind, title, body, urgency="normal", meta=None, ts: float | None = None) -> int:
        with self.lock:
            nid = self._next("n")
            self.notices[nid] = {"id": nid, "kind": kind, "title": title, "body": body,
                                 "urgency": urgency, "meta": meta or {}, "created_at": ts or time.time(),
                                 "delivered_via": None, "read": False}
        self.notifier.changed("notices")
        return nid

    def list_notices(self, limit=50, unread_only=False):
        with self.lock:
            rows = [dict(n) for n in self.notices.values() if not (unread_only and n["read"])]
        rows.sort(key=lambda n: n["created_at"], reverse=True)
        return rows[:limit]

    def mark_notice(self, nid, delivered_via=None, read=False):
        with self.lock:
            n = self.notices[int(nid)]
            if delivered_via:
                n["delivered_via"] = delivered_via
            if read:
                n["read"] = True
        self.notifier.changed("notices")

    # misc
    def seen(self, source, item_id):
        return (source, item_id) in self._seen

    def mark_seen(self, source, item_id):
        self._seen.add((source, item_id))

    def get_state(self, key, default=None):
        return self.state.get(key, default)

    def set_state(self, key, value):
        self.state[key] = value


def _seed_store(st: FakeStore):
    now = time.time()

    def session(days, hh, mm, title, summary, lines):
        t0 = _at(days, hh, mm, now)
        if t0 > now:
            t0 = now - 600
        sid = st.start_session(ts=t0)
        t = t0
        for role, text, *meta in lines:
            t += 9 if role in ("event", "tool") else 22
            st.add_message(sid, role, text, meta[0] if meta else None, ts=t)
        st.end_session(sid, title=title, summary=summary, ts=t + 30)

    session(3, 18, 42, "Weekend plans with family",
            "Checked the weather for Saturday and added a reminder to book a table.",
            [("user", "Hey Nova, is Saturday going to be nice for the beach?"),
             ("tool", "Checked the weather for Lisbon", {"tool": "weather"}),
             ("nova", "Saturday looks good: sunny, 26 degrees, light wind until about 4 PM."),
             ("user", "Great. Remind me Friday to book a table at the usual place."),
             ("tool", "Added a task: Book a table for Saturday", {"tool": "add_task"}),
             ("nova", "Done. It's on your list for Friday morning.")])
    session(2, 9, 5, "Planning the week",
            "Went through the week's meetings and blocked Thursday afternoon for deep work.",
            [("user", "Hey Nova, what does my week look like?"),
             ("tool", "Read your work and personal calendars", {"tool": "calendar"}),
             ("nova", "You have eleven meetings this week. Wednesday is the busy one: stand-up at 10, "
                      "the Contoso review at 2 and a call with Alex at 6. Thursday afternoon is free."),
             ("user", "Block Thursday afternoon for deep work."),
             ("tool", "Created an event: Deep work, Thursday 1 PM to 5 PM", {"tool": "calendar"}),
             ("nova", "Blocked. Thursday 1 to 5 is now Deep work on your personal calendar.")])
    session(2, 15, 40, "Domain renewal invoice",
            "Found the domain renewal invoice and added a task to pay it before the 20th.",
            [("user", "Did the domain renewal invoice come in?"),
             ("tool", "Searched personal mail for \"renewal invoice\"", {"tool": "check_mail"}),
             ("nova", "Yes, it came this morning: 14 dollars 98 for the yearly renewal, due on the 20th. "
                      "Want me to remind you?"),
             ("user", "Yes, put it on my list."),
             ("tool", "Added a task: Pay the domain renewal", {"tool": "add_task"}),
             ("nova", "Added. I'll bring it up again on the 19th if it's still open.")])
    session(1, 11, 20, "Milestone update for Priya",
            "Drafted and, after approval, sent a reply to Priya moving the onboarding milestone to Friday.",
            [("user", "Draft a reply to Priya saying the onboarding milestone moves to Friday."),
             ("tool", "Drafted a reply in work mail (not sent)", {"tool": "draft_reply"}),
             ("nova", "Here's the draft: \"Hi Priya, quick update: the onboarding milestone moves to Friday "
                      "so we can finish the last round of testing. Everything else is on track.\" "
                      "Should I send it?"),
             ("user", "Send it."),
             ("tool", "Sent the draft to Priya, with your approval", {"tool": "send_draft"}),
             ("nova", "Sent.")])
    session(1, 21, 10, "Exporting app icons",
            "Opened Figma and exported the six app icons as PNG files to Downloads.",
            [("user", "Open Figma and export the app icons as PNG."),
             ("nova", "On it. Opening Figma now."),
             ("event", "On screen: opened Figma", {"tool": "freefall"}),
             ("event", "On screen: selected the Icons frame", {"tool": "freefall"}),
             ("event", "On screen: exported 6 PNG files to Downloads", {"tool": "freefall"}),
             ("nova", "All six icons are in your Downloads folder."),
             ("user", "Perfect, thanks."),
             ("nova", "Anytime.")])
    session(0, 8, 31, "Morning brief",
            "Gave the morning brief and moved stand-up prep to after lunch.",
            [("nova", "Good morning. You have four meetings today, the first at 10. Two things need you: "
                      "Maya is waiting on the contract dates, and the Google Workspace card payment failed. "
                      "Everything else can wait."),
             ("user", "Move the stand-up prep to after lunch."),
             ("tool", "Moved \"Stand-up prep\" to 1:30 PM", {"tool": "calendar"}),
             ("nova", "Moved it to 1:30.")])
    session(0, 10, 2, "Weather this evening",
            "Quick weather check for the evening.",
            [("user", "Hey Nova, what's the weather like later?"),
             ("tool", "Checked the weather for Lisbon", {"tool": "weather"}),
             ("nova", "Clear and 27 degrees this afternoon, dropping to 21 tonight. Good evening for a walk.")])

    made = datetime.fromtimestamp(now - 86400).isoformat(timespec="seconds")
    st.set_state("schedules", [
        {"id": 1, "title": "Read me my day", "do": "Open the calendar and read me today.", "times": ["08:30"],
         "days": ["mon", "tue", "wed", "thu", "fri"], "made": made, "last": made, "done": []},
        {"id": 2, "title": "Walk before sunset", "find_times": "twenty minutes before sunset", "source": "a sunset calendar",
         "dates": [{"at": datetime.fromtimestamp(now + 5 * 3600).isoformat(timespec="minutes"), "say": "Time for your walk."}],
         "made": made, "last": made, "done": []},
        {"id": 3, "title": "Call mom", "say": "Time to call your mom.", "times": ["10:00"], "days": ["sat", "sun"],
         "paused": True, "made": made, "last": made, "done": []}])

    def task(title, details, status, source, due_days=None, age_h=5):
        tid = st.add_task(title, details, status, source, _at(-due_days, 17, 0, now) if due_days is not None else None)
        st.tasks[tid]["created_at"] = st.tasks[tid]["updated_at"] = now - age_h * 3600
        return tid

    task("Prepare notes for the Contoso review", "Pull last week's decisions and the open questions.",
         "active", "nova", 0, 20)
    task("Pay the domain renewal", "14.98 USD, due on the 20th. Invoice is in personal mail.",
         "active", "nova", 4, 40)
    task("Book a table for Saturday", "The usual place, four people, around 7 PM.", "active", "user", 2, 70)
    task("Finish the onboarding test pass", "", "active", "user", 2, 26)
    task("Approve the reply to Maya about contract dates",
         "Draft is ready in work mail. Proposes 5 January as the start date.", "waiting_on_user", "nova", None, 3)
    task("Fix the Google Workspace card payment", "The card on file was declined this morning.",
         "waiting_on_user", "nova", 1, 2)
    task("Pick a date for the team dinner", "Alex suggested the 23rd or the 27th.",
         "waiting_on_user", "nova", None, 30)
    task("Send Priya the milestone update", "", "done", "user", None, 28)
    task("Export the app icons", "Six PNG files in Downloads.", "done", "user", None, 14)
    task("Block Thursday afternoon for deep work", "", "done", "user", None, 50)

    brief = ("Good morning, Sam. Here's your Wednesday.\n\n"
             "Today\n"
             "- 10:00 Stand-up (work), 15 minutes\n"
             "- 14:00 Contoso review, notes are on your list\n"
             "- 18:00 Call with Alex, now at 19:00\n\n"
             "Needs you\n"
             "- Maya is waiting for the contract dates. A reply is drafted.\n"
             "- The Google Workspace card payment failed.\n\n"
             "Can wait\n"
             "- 23 new emails overnight, none urgent. Three newsletters skipped.\n"
             "- Thursday afternoon is blocked for deep work.")
    st.add_notice("brief", "Your Wednesday", brief, "normal", ts=_at(0, 8, 30, now))
    n = st.add_notice("alert", "Card payment failed",
                      "Google Workspace could not charge your card for December. Service continues for 7 days.",
                      "high", ts=_at(0, 7, 55, now))
    st.add_notice("alert", "Alex moved tonight's call",
                  "The call with Alex is now at 7 PM instead of 6 PM. Your calendar is updated.",
                  "normal", ts=_at(0, 9, 48, now))
    m = st.add_notice("nudge", "Two drafts are waiting for you",
                      "Replies to Maya and to the landlord are drafted and need your approval.",
                      "low", ts=_at(1, 16, 5, now))
    st.mark_notice(m, read=True)
    b = st.add_notice("brief", "Your Tuesday", "Good morning. A lighter day: two meetings, both after 2 PM.",
                      "normal", ts=_at(1, 8, 30, now))
    st.mark_notice(b, read=True)
    del n


# -------------------------------------------------------------------------- Memory
SECTION_LIMIT = 2500


class FakeMemory:
    SECTIONS = ("user", "people", "projects", "tools", "nova")

    def __init__(self, notifier: _Notifier | None = None):
        self.lock = threading.RLock()
        self.notifier = notifier or _Notifier()
        self.data = {
            "user": [
                "Sam. Software engineer, based in Lisbon (Western European Time).",
                "Likes short spoken answers; put the details on screen.",
                "Mornings are for deep work. Avoid meetings before 10 when possible.",
                "Never use long dashes in anything written for them.",
                "Morning brief at 8:30 when the laptop is open.",
            ],
            "people": [
                "Alex: co-founder and CTO. Quick things go over chat.",
                "Priya and Jordan: team leads at work. Milestones need their approval.",
                "Maya: client contact for the contract. Prefers email, formal tone.",
            ],
            "projects": [
                "Nova: this assistant. Voice first, runs locally on the Mac.",
                "Contoso: client project. Review every Wednesday at 2 PM.",
                "Onboarding milestone: moved to Friday 18 December.",
            ],
            "tools": [
                "Claude Code: the work account has the ticket tracker, the normal one has the mail.",
            ],
            "nova": [
                "When they say \"later\" they usually mean after 5 PM.",
                "Newsletters are never urgent. Skip them in checks.",
                "Ask before opening apps that play sound while they are on a call.",
                "Exporting from Figma works best with the frame selected first.",
            ],
        }

    def prompt_block(self):
        return "\n".join(f"[{k}]\n" + "\n".join(f"- {e}" for e in v) for k, v in self.data.items())

    def _check(self, section):
        if section not in self.data:
            raise ValueError(f"Unknown section {section!r}")

    def add(self, section, entry):
        with self.lock:
            self._check(section)
            entry = entry.strip()
            if not entry:
                return "Nothing to add."
            used = sum(len(e) for e in self.data[section])
            if used + len(entry) > SECTION_LIMIT:
                return f"Section {section} is full ({used}/{SECTION_LIMIT} chars). Merge or replace entries first."
            self.data[section].append(entry)
        self.notifier.changed("memory")
        return f"Added to {section}."

    def replace(self, section, old_substring, new_entry):
        with self.lock:
            self._check(section)
            matches = [i for i, e in enumerate(self.data[section]) if old_substring in e]
            if not matches:
                return f"No entry in {section} contains that text."
            if len(matches) > 1:
                return "More than one entry matches. Use a longer piece of text."
            self.data[section][matches[0]] = new_entry.strip()
        self.notifier.changed("memory")
        return f"Updated an entry in {section}."

    def remove(self, section, old_substring):
        with self.lock:
            self._check(section)
            matches = [i for i, e in enumerate(self.data[section]) if old_substring in e]
            if not matches:
                return f"No entry in {section} contains that text."
            if len(matches) > 1:
                return "More than one entry matches. Use a longer piece of text."
            del self.data[section][matches[0]]
        self.notifier.changed("memory")
        return f"Removed an entry from {section}."

    def as_dict(self):
        with self.lock:
            return {k: {"entries": list(v), "chars": sum(len(e) for e in v), "limit": SECTION_LIMIT}
                    for k, v in self.data.items()}


# -------------------------------------------------------------------------- Skills
class FakeSkills:
    def __init__(self, notifier: _Notifier | None = None):
        self.lock = threading.RLock()
        self.notifier = notifier or _Notifier()
        now = time.time()
        self.items = {
            "export-figma-icons": {
                "description": "Export app icons or any frame from Figma as PNG or SVG into Downloads.",
                "uses": 3, "updated": now - 1 * _DAY,
                "body": "# Export icons from Figma\n\n1. Open Figma and the file the user names. If unsure, ask.\n"
                        "2. Select the frame first (Icons, App icon), then open Export in the right panel.\n"
                        "3. Pick PNG at 1x and 2x unless told otherwise.\n"
                        "4. Export to ~/Downloads and say how many files were written.\n\n"
                        "## Lessons\n- Exports fail silently if nothing is selected. Check the selection first.\n",
            },
            "weekly-planning": {
                "description": "Walk through the week's calendar on both accounts and protect time for deep work.",
                "uses": 5, "updated": now - 2 * _DAY,
                "body": "# Weekly planning\n\n1. Read both calendars for Monday to Friday.\n"
                        "2. Say the total meetings and name the busiest day.\n"
                        "3. Point out free half days and offer to block them as Deep work.\n"
                        "4. Keep the spoken answer under 30 seconds; put the list on screen.\n",
            },
            "reply-to-client-email": {
                "description": "Draft a formal reply to a client email and wait for approval before sending.",
                "uses": 2, "updated": now - 1 * _DAY,
                "body": "# Reply to a client email\n\n1. Read the whole thread, not just the last message.\n"
                        "2. Draft in a formal, warm tone. Short paragraphs.\n"
                        "3. Read the draft back and ask before sending. Never send without a clear yes.\n",
            },
            "morning-brief": {
                "description": "Build the morning brief from calendar, mail, tasks and anything waiting on Sam.",
                "uses": 12, "updated": now - 6 * _DAY,
                "body": "# Morning brief\n\nToday, Needs you, Can wait. Spoken version under 40 seconds.\n",
            },
        }

    def index(self):
        with self.lock:
            return [{"name": k, "description": v["description"], "uses": v["uses"], "updated": v["updated"]}
                    for k, v in sorted(self.items.items(), key=lambda kv: -kv[1]["uses"])]

    def load(self, name):
        with self.lock:
            it = self.items.get(name)
            if not it:
                return f"No skill named {name}."
            it["uses"] += 1
            return f"---\nname: {name}\ndescription: {it['description']}\n---\n\n{it['body']}"

    def read(self, name):
        """Like load() but without counting a use (for the UI)."""
        with self.lock:
            it = self.items.get(name)
            if not it:
                return None
            return f"---\nname: {name}\ndescription: {it['description']}\n---\n\n{it['body']}"

    def save(self, name, description, body):
        with self.lock:
            self.items[name] = {"description": description, "uses": self.items.get(name, {}).get("uses", 0),
                                "updated": time.time(), "body": body}
        self.notifier.changed("skills")
        return f"Saved skill {name}."

    def delete(self, name):
        with self.lock:
            self.items.pop(name, None)
        self.notifier.changed("skills")
        return f"Deleted skill {name}."


# ------------------------------------------------------------------------ Settings
DEFAULT_SETTINGS = {
    "brief": {
        "enabled": True,
        "time": "08:30",
        "rule": "At brief time if the laptop is open and in use, otherwise the first time the laptop "
                "is used after that time. At most once a day.",
    },
    "quiet_hours": ["22:00", "07:00"],
    "urgent_breaks_quiet_hours": True,
    "checks": {
        "enabled": True,
        "busy_days": ["Mon", "Tue", "Wed", "Thu", "Fri"],
        "busy_start": "09:00",
        "busy_end": "19:00",
        "busy_every_min": 30,
        "other_every_min": 120,
    },
    "speak_policy": "Speak only if urgent. Never during a call or meeting. Otherwise a notification and the mascot.",
    "accounts": {
        "google": {"enabled": True, "config_dir": "~/.config/gws"},
        "slack": {"enabled": False, "token_file": "~/.config/voice-assistant/keys/slack"},
        "notion": {"enabled": False, "token_file": "~/.config/voice-assistant/keys/notion"},
    },
    "rules": [
        "Never bother me about newsletters.",
        "Anything from Alex counts as important.",
        "During focus time, no speech. A notification is fine.",
    ],
    "model": "claude-opus-5-5",
    "background_model": "claude-opus-5-5",
}


class FakeSettings:
    def __init__(self, notifier: _Notifier | None = None):
        self.lock = threading.RLock()
        self.notifier = notifier or _Notifier()
        self.data = copy.deepcopy(DEFAULT_SETTINGS)
        now = time.time()
        self._history = [
            {"ts": now - 2 * _DAY, "source": "nova", "key": "rules",
             "added": "During focus time, no speech. A notification is fine."},
            {"ts": now - 4 * _DAY, "source": "nova", "key": "checks.busy_every_min", "old": 60, "new": 30},
            {"ts": now - 5 * _DAY, "source": "nova", "key": "brief.time", "old": "08:00", "new": "08:30"},
        ]

    def get(self):
        with self.lock:
            return copy.deepcopy(self.data)

    def update(self, patch, source="nova"):
        if not isinstance(patch, dict) or not patch:
            return "Nothing changed: no settings were given."
        with self.lock:
            for k in patch:
                if k not in self.data:
                    return f"Nothing changed: '{k}' is not a setting."
            before = copy.deepcopy(self.data)
            for k, v in patch.items():
                if isinstance(v, dict) and isinstance(self.data.get(k), dict):
                    _deep_merge(self.data[k], v)
                else:
                    self.data[k] = copy.deepcopy(v)
            if self.data == before:
                return "Nothing changed: those settings already had those values."
            for k in patch:
                if before[k] != self.data[k]:
                    self._history.insert(0, {"ts": time.time(), "source": source, "key": k,
                                             "old": before[k], "new": self.data[k]})
        self.notifier.changed("settings")
        return "Changed " + ", ".join(patch) + "."

    def history(self, limit=50):
        with self.lock:
            return list(self._history[:limit])

    def describe(self):
        d = self.data
        return (f"Morning brief at {d['brief']['time']}. Quiet hours {d['quiet_hours'][0]} to {d['quiet_hours'][1]}. "
                f"{len(d['rules'])} rules.")


def _deep_merge(dst, src):
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _deep_merge(dst[k], v)
        else:
            dst[k] = copy.deepcopy(v)


def make_fake():
    """Return (store, memory, skills, settings, notifier) sharing one change notifier."""
    n = _Notifier()
    return FakeStore(n), FakeMemory(n), FakeSkills(n), FakeSettings(n), n


# ---- the menu bar box and History -------------------------------------------------------------------
def sample_live_task() -> dict:
    t0 = getattr(sample_live_task, "t0", None) or time.time()
    sample_live_task.t0 = t0
    el = (time.time() - t0) % 14
    steps = [("Read Slack", "done", 420), ("Click e14, the thread with Sara", "done", 180),
             ("Type 38 characters into e22", "active" if el < 9 else "done", min(el, 9) * 100),
             ("Press return", "waiting" if el >= 9 else "todo", 0)]
    return {"id": "sample", "title": "Tell Sara the deck is ready", "source": "typed", "mode": "live",
            "started": t0, "elapsed": round(6 + el, 2), "waiting": el >= 9,
            "steps": [{"text": a, "status": b, "ms": c, "tool": "act"} for a, b, c in steps]}


def sample_history() -> list[dict]:
    now = time.time()
    out = []
    samples = [("Open the Q3 deck and go to slide 4", "done", 3.8, now - 600),
               ("Reply to Sara that the deck is ready", "done", 6.2, now - 3600),
               ("Turn on Do Not Disturb", "done", 1.4, now - 7200),
               ("Book the room for Thursday at 10", "failed", 11.9, now - 90000),
               ("Find the invoice from Lamar and download it", "stopped", 8.1, now - 95000)]
    for i, (title, state, dur, started) in enumerate(samples):
        acts = []
        for j, (cmd, row) in enumerate([("see Slack", (310, 180, 0, 0, 0, 40)),
                                         ("act click e14", (40, 210, 820, 60, 380, 120)),
                                         ("act type into e22", (55, 190, 640, 120, 260, 90))][: 2 + i % 2], 1):
            clocks = dict(zip(("observation", "transport", "inference", "dispatch", "app_response", "feedback"),
                              [float(x) for x in row]))
            clocks["line"] = 90.0
            clocks["total"] = sum(v for k, v in clocks.items() if k not in ("feedback", "line"))
            acts.append({"turn": 1, "index": j, "command": cmd, "clocks": clocks, "ok": not (state != "done" and j > 1),
                         "text": cmd.split(" ", 1)[1], "waited_ms": 2400.0 if (i == 1 and j == 2) else None})
        out.append({"id": f"sample{i}", "title": title, "source": "voice" if i % 2 else "typed", "mode": "live",
                    "started": started, "ended": started + dur, "duration": dur, "state": state,
                    "steps": [{"text": a["text"].capitalize(), "tool": "act",
                               "status": "done" if a["ok"] else "failed", "ms": a["clocks"]["total"]}
                              for a in acts],
                    "notes": [] if state == "done" else ["The page did not answer in time."], "actions": acts})
    return list(reversed(out))
