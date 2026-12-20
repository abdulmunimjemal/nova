#!/usr/bin/env python3
"""Replays a made-up meeting through the real window server: same endpoints, same events, no microphone, no model.

    .venv/bin/python scripts/meeting_demo.py                 # offer first, waits for yes
    .venv/bin/python scripts/meeting_demo.py --yes --speed 3 # starts by itself, three times as fast
    .venv/bin/python scripts/meeting_demo.py --loop          # offers again after the notes are ready
    .venv/bin/python scripts/meeting_demo.py --quiet         # nobody talks at the end: the warning, and Keep going
    .venv/bin/python scripts/meeting_demo.py --brief         # the brief before the meeting first, for a minute or until it is closed
    .venv/bin/python scripts/meeting_demo.py --unsure        # the offer asks whether this is a call at all

It writes ui.port and ui.token into its own data folder (printed at the start), so a window started with the same
NOVA_DATA_DIR finds it. Nothing of the real Nova is touched.
"""
import argparse
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from novakit import settings as settings_mod  # noqa: E402
from novakit.assistant.meeting import session  # noqa: E402
from novakit.assistant.meeting.brief import view  # noqa: E402
from novakit.core.store import Store  # noqa: E402
from novakit.settings import meetings as meetings_settings  # noqa: E402
from novakit.ui import dev_meeting as sample  # noqa: E402
from novakit.ui.control import ControlServer  # noqa: E402
from novakit.ui.server import start_server  # noqa: E402

AUTO = {6: ("say", sample.SAY), 10: ("explain", "From 200 to 400 dollars is a rise of 100 percent, not 50."),
        13: ("say", "I would start with a small group and watch the replies for a day.")}
ANSWERS = {
    "say": sample.SAY,
    "catch_up": "Alex's landing page is live and the first numbers look good.\n- Launch date: they suggest Thursday the 14th\n"
                "- Waiting for you: how long the payment page takes",
    "recap": "- Landing page: done\n- Payment page: about three days, needs the bank's test account\n- Launch: Thursday "
             "the 14th\nStill open: the cookie banner.",
    "questions": "- Who tells the customers if the date moves?\n- What do we do if the bank is late?",
    "explain": "GDPR is the European law on personal data. A cookie banner must let people refuse as easily as accept.",
    "ask": "The launch is planned for Thursday the 14th, if the bank sends the test account today.",
    "screen": "The screen shows the payment page with an empty card form. The button says Pay now.",
    "follow": "Three days, once the bank's test account is here.",
}


class Demo:
    def __init__(self, store, speed: float, settings, pages: Path, quiet: bool = False, unsure: bool = False):
        self.m, self.speed, self.settings, self.pages, self.quiet = store.meetings, speed, settings, pages, quiet
        self.unsure, self.publish = unsure, lambda kind, data: None
        self.next, self.card = sample.brief(self.m, time.time() + 300), None
        self.reset()

    def reset(self):
        self.mid, self.state, self.mode, self.problem = None, "offered", "help", ""
        self.cards, self.partial, self.level = {}, {"them": "", "me": ""}, {"them": False, "me": False}
        self.go, self.paused, self.t0, self.runs = threading.Event(), threading.Event(), 0.0, 0
        self.speakers: dict[int, dict] = {}
        self.ends_at = None

    def read_screens(self) -> bool:
        return meetings_settings.config(self.settings)["read_shared_screen"]

    def now(self) -> float:
        return (time.time() - self.t0) * self.speed if self.t0 else 0.0

    def snapshot(self) -> dict:
        offered = self.state == "offered"
        return {"id": self.mid, "state": self.state, "app": sample.APP, "title": sample.TITLE, "mode": self.mode,
                "started": self.t0 or None, "channels": dict(self.level), "muted": False, "problem": self.problem,
                "problem_code": "", "reading_screen": self.state == "live" and self.read_screens(), "ends_at": self.ends_at,
                "sure": not (offered and self.unsure), "consent_text": session.CONSENT,
                "note": session.offer_note(not self.unsure, self.read_screens()) if offered else ""}

    def changed(self):
        self.publish("meeting.state", self.snapshot())

    def who(self) -> list[dict]:
        return self.m.speakers(self.mid) if self.mid else []

    def heard_from(self, sid: int | None):
        """Somebody new speaks: first only a number, then the name when there is one."""
        if sid and sid not in self.speakers:
            s = self.speakers[sid] = next(x for x in sample.SPEAKERS if x["id"] == sid)
            for known in ({**s, "name": "", "sure": False, "source": "", "quote": ""}, s):
                self.m.save_speaker(self.mid, sid, known["name"], known["sure"], known["source"], known["quote"])
                self.publish("meeting.speakers", {"meeting_id": self.mid, "speakers": self.who()})
                time.sleep(1.5 / self.speed)

    def show_brief(self, brief: dict | None):
        self.card = brief
        self.publish("meeting.brief", {"brief": view(brief)})

    # ---- the script
    def play(self, yes: bool):
        self.changed()
        if yes:
            self.handle({"do": "command", "what": "start"})
        self.go.wait()
        for i, (t, length, channel, speaker, text) in enumerate(sample.LINES, 1):
            if channel == "screen" and not self.read_screens():
                continue
            while self.now() < t or self.paused.is_set():
                if self.state not in ("live", "paused"):
                    return
                time.sleep(0.05)
            side, words = "me" if channel == "me" else "them", text.split() if channel != "screen" else []
            self.level[side] = bool(words)
            self.changed()
            for n in range(2, len(words), 3):
                self.partial[side] = " ".join(words[:n])
                self.publish("meeting.partial", {"meeting_id": self.mid, "channel": side, "text": self.partial[side]})
                time.sleep(length / self.speed / max(1, len(words) / 3))
            self.partial[side], self.level[side] = "", False
            ln = sample.line(i)
            self.m.add_lines(self.mid, [ln])
            self.publish("meeting.line", {"meeting_id": self.mid, "line": ln})
            self.changed()
            self.heard_from(speaker)
            if i in AUTO and self.mode == "help":
                kind, answer = AUTO[i]
                self.run(kind, "auto", text, answer, lines=[i])
        while self.quiet and self.state == "live":         # --quiet: nobody talks any more
            self.ends_at = time.time() + 20
            self.changed()
            while self.ends_at and time.time() < self.ends_at and self.state == "live":
                time.sleep(0.2)
            if self.ends_at:
                break
            time.sleep(15)
        self.ends_at = None
        self.end()

    def run(self, kind, origin, question, answer, lines=(), parent=None, cid=None) -> dict:
        self.runs += 1
        cid = cid or len(self.cards) + 1
        c = self.cards[cid] = {"id": cid, "run": self.runs, "kind": kind, "origin": origin, "question": question,
                               "text": "", "status": "thinking", "sources": [], "lines": list(lines),
                               "t": round(self.now(), 1), "pinned": False, "parent_id": parent, "meeting_id": self.mid}
        threading.Thread(target=self.stream, args=(c, answer), daemon=True).start()
        return {"ok": True, "card_id": cid, "run": self.runs}

    def stream(self, c, answer):
        run = c["run"]
        self.publish("meeting.card", dict(c))
        time.sleep(0.7)
        words = answer.split(" ")
        for n in range(1, len(words) + 1):
            if c["status"] == "cancelled" or c["run"] != run:
                return
            c.update(status="streaming", text=" ".join(words[:n]))
            if n % 2 == 0:
                self.publish("meeting.card", dict(c))
            time.sleep(0.05)
        if c["kind"] in ("ask", "explain"):
            c["status"] = "checking"
            self.publish("meeting.card", dict(c))
            time.sleep(1.5)
            c["sources"] = [{"title": "Example encyclopedia", "url": "https://example.com/topic"}]
        c["status"] = "done"
        self.m.save_card(self.mid, c)
        self.publish("meeting.card", dict(c))

    def end(self):
        if self.state in ("writing", "done"):
            return
        mid, self.state = self.mid, "writing"
        self.m.update(mid, state="writing", ended=time.time(), notes_state="writing")
        self.changed()
        self.publish("meeting.notes", {"meeting_id": mid, "state": "writing", "version": None})
        time.sleep(4)
        v = self.m.add_notes(mid, sample.NOTES)
        self.m.set_actions(mid, v["id"], sample.ACTIONS)
        page = self.pages / f"website-launch-{mid}.md"
        page.write_text(sample.page_text())
        self.m.update(mid, state="done", notes_state="ready", summary_line=sample.NOTES["summary_line"], cost_usd=0.21,
                      page=str(page))
        self.publish("meeting.notes", {"meeting_id": mid, "state": "ready", "version": v["version"]})
        self.state = "done"
        self.changed()

    # ---- commands from the window, as Nova would answer them
    def handle(self, c: dict) -> dict:
        match c.get("do"):
            case "live":
                return {"ok": True, "meeting": self.m.get(self.mid) if self.mid else None, **self.snapshot(),
                        "partial": dict(self.partial), "cards": list(self.cards.values()), "speakers": self.who(),
                        "brief": view(self.card)}
            case "coming":
                v = view(self.next)
                return {"ok": True, "meetings": [{k: v[k] for k in ("key", "title", "starts", "ends", "people", "link")} | {"brief": v}]}
            case "brief":
                self.show_brief(self.next)
                return {"ok": True}
            case "brief_away":
                self.show_brief(None)
                return {"ok": True}
            case "command":
                return self.command(c["what"])
            case "help" if self.mid:
                old = self.cards.get(c.get("card_id")) or {}
                kind = c["kind"]
                return self.run(kind, "typed" if c.get("text") else "press", c.get("text") or old.get("question") or "",
                                ANSWERS[kind], parent=old.get("id"))
            case "mark" if self.mid:
                t = c.get("t") if c.get("t") is not None else round(self.now(), 1)
                return {"ok": True, "mark": {"id": self.m.add_mark(self.mid, t, c["text"]), "t": t, "text": c["text"]}}
            case "card" if c["card_id"] in self.cards:
                card = self.cards[c["card_id"]]
                match c["action"]:
                    case "dismiss":
                        card["dismissed_at"] = round(self.now(), 1)
                    case "pin" | "unpin":
                        card["pinned"] = c["action"] == "pin"
                    case "cancel":
                        card["status"] = "cancelled"
                    case "retry":
                        return self.run(card["kind"], card["origin"], card["question"], ANSWERS[card["kind"]],
                                        cid=card["id"])
                self.publish("meeting.card", dict(card))
                return {"ok": True, "card": card}
            case "ask":
                aid = f"a{time.time_ns()}"
                threading.Thread(target=self.answer, args=(aid, c.get("meeting_id")), daemon=True).start()
                return {"ok": True, "answer_id": aid}
            case "rewrite":
                threading.Thread(target=self.rewrite, args=(c["meeting_id"], c.get("instruction", "")), daemon=True).start()
                return {"ok": True}
        return {"ok": False, "error": "There is no such thing in this meeting."}

    def command(self, what: str) -> dict:
        if what in ("start", "notes_only") and self.state == "offered":
            self.t0, self.state, self.mode = time.time(), "live", "help" if what == "start" else "notes_only"
            self.mid = self.m.create(app=sample.APP, title=sample.TITLE, title_by="calendar", people=sample.PEOPLE,
                                     started=self.t0, help="on" if what == "start" else "notes_only")
            self.next = sample.brief(self.m, self.t0, self.next["key"], self.mid)
            self.go.set()
        elif what in ("decline", "not_a_call"):
            self.state = "off"
        elif what == "pause" and self.state == "live":
            self.state = "paused"
            self.paused.set()
        elif what in ("start", "resume") and self.state == "paused":
            self.state = "live"
            self.paused.clear()
        elif what == "start" and self.state == "live":
            self.mode = "help"
        elif what == "keep_going":
            self.ends_at = None
        elif what == "end" and self.mid:
            threading.Thread(target=self.end, daemon=True).start()
            return {"ok": True}
        self.changed()
        return {"ok": True, "state": self.state}

    def answer(self, aid, mid):
        mid = mid or (self.m.page(limit=1) or [{}])[0].get("id")
        words = "You agreed to launch on Thursday the 14th. The payment page has to be ready before that.".split(" ")
        for n in range(3, len(words) + 1, 3):
            self.publish("meeting.answer", {"answer_id": aid, "text": " ".join(words[:n]), "status": "streaming",
                                            "sources": []})
            time.sleep(0.15)
        self.publish("meeting.answer", {"answer_id": aid, "text": " ".join(words), "status": "done", "sources": [
            {"meeting_id": mid, "line_id": 8, "title": sample.TITLE, "t": 54.0}]})

    def rewrite(self, mid, instruction):
        self.publish("meeting.notes", {"meeting_id": mid, "state": "writing", "version": None})
        time.sleep(3)
        body = {**sample.NOTES, "summary": sample.NOTES["summary_line"]}
        v = self.m.add_notes(mid, body, instruction=instruction)["version"]
        self.publish("meeting.notes", {"meeting_id": mid, "state": "ready", "version": v})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", help="data folder (default: a new temporary one)")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--yes", action="store_true", help="start without waiting for the offer to be answered")
    ap.add_argument("--loop", action="store_true", help="offer the meeting again when it is over")
    ap.add_argument("--quiet", action="store_true", help="at the end nobody talks: shows the warning before it ends")
    ap.add_argument("--brief", action="store_true", help="show the brief before the meeting first")
    ap.add_argument("--unsure", action="store_true", help="the offer asks whether this is a call at all")
    args = ap.parse_args()
    data = args.data or tempfile.mkdtemp(prefix="nova-demo-")
    os.environ["NOVA_DATA_DIR"] = data
    store = Store(Path(data) / "nova.db")
    pages, settings = Path(data) / "pages", settings_mod.Settings(Path(data) / "settings.json")
    if not store.meetings.page(limit=1):
        sample.seed(store.meetings, folder=pages)
    demo = Demo(store, args.speed, settings, pages, args.quiet, args.unsure)

    def on_command(cmd):
        if cmd["cmd"] == "meeting":
            return demo.handle(cmd)
        return {"ok": True, "running": True, "listening": True, "state": "sleeping"}
    control = ControlServer(on_command).start()
    server = start_server(store=store, settings=settings, port=args.port)
    demo.publish = server.publish
    print(f"NOVA_DATA_DIR={data}\nserver {server.url}\ntoken  {server.token}", flush=True)
    try:
        if args.brief:
            demo.state = "off"
            demo.show_brief(demo.next)
            end = time.time() + 60
            while demo.card and time.time() < end:
                time.sleep(0.2)
            demo.show_brief(None)
            demo.reset()
        while True:
            demo.play(args.yes)
            while demo.state in ("live", "paused", "ending", "writing"):
                time.sleep(0.2)
            if not args.loop:
                break
            time.sleep(5)
            demo.reset()
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
        control.stop()


if __name__ == "__main__":
    main()
