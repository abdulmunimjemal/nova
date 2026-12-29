"""What people ask of the meetings service: commands, help, briefs, what is coming, and the changes to a saved meeting."""
from __future__ import annotations

import threading
import uuid
from novakit.assistant.meeting.brief import view
from novakit.assistant.meeting.calls import event_key, times
from novakit.safety import redact


class MeetingsAsks:
    """What people ask of the meetings service: commands, help, briefs, what is coming, and the changes to a saved meeting."""

    # ---- what the window and the voice ask for
    def command(self, what: str) -> dict:
        with self._lock:
            if what in ("start", "notes_only"):
                if self.state == "paused":
                    self.m.resume()
                    self._set("live")
                elif self.state == "live":
                    self.m.helping = what == "start"
                elif not self.app:
                    return {"ok": False, "error": "There is no call right now."}
                elif self.m is not None and self.m.app == self.app:      # ended by hand, and now wanted again
                    self.m.helping = what == "start"
                    self.m.resume()
                    self._set("live", ended=None)
                else:
                    self._begin(what == "start")
            elif what in ("decline", "not_a_call") and self.state == "offered":
                if what == "not_a_call":
                    self.sure = False
                    self._is_call(False)
                self._set("off")
            elif what == "pause" and self.state == "live":
                self.m.pause()
                self._set("paused")
            elif what == "resume" and self.state == "paused":
                self.m.resume()
                self._set("live")
            elif what == "keep_going" and self.state == "live":
                self.m.keep_going()
            elif what == "end" and self.state in ("live", "paused", "ending"):
                self._finish()
            else:
                return {"ok": False, "error": "That does not fit now."}
            self.changed()
            return {"ok": True, "state": self.state}

    # ---- what comes up
    def ahead(self, days: bool = False) -> list[dict]:
        """The meetings that are on or still to come, in order: today's, or with `days` those of the next days, read now."""
        now, out = self.p.clock(), {}
        if days:
            read = self.p.upcoming()
            self.unread, events = read.note(), read.items
        else:
            events = self.p.events()
        for ev in events:
            if (when := times(ev)) and when[1] > now:
                out.setdefault(event_key(ev), ev)
        return sorted(out.values(), key=lambda ev: times(ev)[0])

    def coming(self) -> list[dict]:
        """Today's, as the window lists them."""
        return [{"key": event_key(ev), "title": ev.get("title") or "", "starts": times(ev)[0], "ends": times(ev)[1],
                 "people": ev.get("attendees") or [], "link": ev.get("link") or "", "brief": view(self.p.store.brief(event_key(ev)))}
                for ev in self.ahead()]

    def brief(self, key: str = "") -> dict | None:
        """The brief of this event, or of the next one; None when there is none. It waits until it is made, and shows it."""
        events = self.ahead()
        if not any(not key or event_key(ev) == key for ev in events):
            events = self.ahead(days=True)
        ev = next((ev for ev in events if not key or event_key(ev) == key), None)
        if ev is None:
            return None
        brief = self.briefs.get(ev)
        self.briefs.show(brief)
        return self.p.store.brief(brief["key"])

    def _brief_wanted(self, key: str) -> None:
        """From the window, which waits for the card."""
        try:
            self.brief(key)
        except Exception as e:
            self.p.log(f"  (meeting: no calendar: {redact.error_text(e)[:120]})")

    def help(self, kind: str, origin: str = "press", text: str = "", card_id: int | None = None, screen: bool = False,
             length: str = "", think: bool = False, confirm_cost: bool = False) -> dict:
        m = self.m
        if m is None or self.state not in ("live", "paused", "ending"):
            return {"ok": False, "error": "No meeting is being followed."}
        parent = m.answers.cards.get(card_id)
        if kind == "follow" and parent is None:
            return {"ok": False, "error": "There is no such card."}
        again = parent if parent and parent["error_code"] == "cost" and confirm_cost else None
        card = m.answers.start(again["kind"] if again else kind, origin, text or (again["question"] if again else ""),
                               parent=None if again or not parent else parent["id"], card_id=again["id"] if again else None,
                               screen=screen, length=length, think=think, confirm=confirm_cost)
        m.touched = self.p.clock()
        return {"ok": True, "card_id": card["id"], "run": card["run"]}

    def handle(self, c: dict) -> dict:
        """One {"cmd": "meeting"} from the window (ui/meetings_api.py)."""
        m, do = self.m, c.get("do")
        if do == "live":
            return self.live()
        if do == "command":
            return self.command(c["what"])
        if do == "help":
            return self.help(c["kind"], "typed" if c.get("text") else "press",
                             **{k: c[k] for k in ("text", "card_id", "screen", "length", "think", "confirm_cost") if k in c})
        if do == "coming":
            return {"ok": True, "meetings": self.coming()}
        if do == "brief":
            threading.Thread(target=self._brief_wanted, args=(c.get("key") or "",), name="meeting-brief", daemon=True).start()
            return {"ok": True}
        if do == "brief_away":
            self.briefs.put_away()
            return {"ok": True}
        if do == "forget":
            return self._forget(c.get("meeting_id"))
        if do == "ask":
            answer_id = uuid.uuid4().hex[:12]
            threading.Thread(target=self.ask.stream, args=(answer_id, c["text"], c.get("meeting_id")), name="meeting-ask",
                             daemon=True).start()
            return {"ok": True, "answer_id": answer_id}
        if do == "rewrite":
            return self._rewrite(c["meeting_id"], c.get("instruction") or "")
        if do == "edited":                                  # the user changed notes or a name in a finished meeting
            if self.pages:
                threading.Thread(target=self.pages.write, args=(c["meeting_id"], None, bool(c.get("others"))), name="meeting-pages",
                                 daemon=True).start()
            return {"ok": True}
        if m is None or c.get("meeting_id", m.id) != m.id:
            return {"ok": False, "error": "That meeting is not running."}
        if do == "lines":
            return {"ok": True, "lines": [ln for ln in m.lines if ln["id"] > c.get("after", 0)][: c.get("limit", 300)]}
        if do == "mark":
            return {"ok": True, "mark": m.mark(c["text"], c.get("t"))}
        if do == "card" and c["card_id"] in m.answers.cards:
            m.touched = self.p.clock()
            card = m.answers.act(c["card_id"], c["action"])
            return {"ok": True, "card": card, "card_id": card["id"], "run": card["run"]}
        if do == "speaker" and c["speaker_id"] in m.speakers:
            return {"ok": True, "speakers": m.call_speaker(c["speaker_id"], c["name"])}
        if do == "change":
            m.know(**c["changes"])
            self.changed()
            return {"ok": True}
        return {"ok": False, "error": "There is no such thing in this meeting."}

    def _rewrite(self, mid: int, instruction: str) -> dict:
        m = self.p.store.get(mid)
        if m is None or m["state"] != "done":
            return {"ok": False, "error": "That meeting has no notes to rewrite yet."}
        if not self.p.store.lines(mid, limit=1) and self.p.store.notes(mid) is None:
            return {"ok": False, "error": "The transcript of that meeting is gone."}
        self.notes.write(mid, instruction=instruction or "Write them again from the transcript.")
        return {"ok": True}

    def _forget(self, mid: int | None) -> dict:
        """The user deletes this meeting, or all: a running one stops and writes nothing more."""
        with self._lock:
            if self.m is not None and mid in (None, self.m.id):
                self.m.hearing.stop()
                self.m.id, self.m = 0, None
                self._set("off")
        return {"ok": True}
