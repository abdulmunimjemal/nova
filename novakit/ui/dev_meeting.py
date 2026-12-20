"""A made-up meeting for the window's sample data and for scripts/meeting_demo.py. Invented people and companies."""
from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

TITLE, PEOPLE, APP = "Website launch", ["Sam", "Maya", "Alex"], "zoom.us"
# (seconds since the start, length, channel, speaker id, text)
LINES = [
    (2, 4, "them", 1, "Good morning everyone, thanks for joining on time."),
    (7, 3, "me", None, "Morning, happy to be here."),
    (11, 7, "them", 1, "So, the plan for today is the launch date, the payment page and who writes to the customers."),
    (19, 6, "them", 1, "Alex finished the new landing page on Tuesday and the first numbers look good."),
    (27, 5, "them", 2, "I can send the numbers around after the call."),
    (34, 6, "them", 1, "Sam, how long would it take you to finish the payment page?"),
    (46, 6, "me", None, "About three days, if the bank sends us the test account today."),
    (54, 6, "them", 1, "Great, then let us say we launch on Thursday the fourteenth."),
    (61, 1, "screen", None, "A table of hosting costs: 200 dollars in October, 400 dollars in November. The November row is "
                            "marked in red."),
    (62, 7, "them", 2, "One thing, the hosting bill went from two hundred to four hundred dollars, that is a fifty percent rise."),
    (72, 8, "them", 3, "And we should check whether the cookie banner is fine under the GDPR before we go live."),
    (83, 5, "me", None, "I will ask Maya to look at the banner tomorrow."),
    (90, 6, "them", 1, "Good. Last thing, what do you think about sending the mail to the old customers first?"),
    (104, 7, "me", None, "I would start with a small group and watch the replies for a day."),
    (113, 4, "them", 1, "Makes sense. Thank you all, talk on Monday."),
]
# One name that is sure, one that is a guess, and one person nobody could name.
SPEAKERS = [
    {"id": 1, "name": "Maya", "sure": True, "source": "window", "quote": "The call window showed Maya speaking."},
    {"id": 2, "name": "Alex", "sure": False, "source": "talk", "quote": "I can send the numbers around after the call."},
    {"id": 3, "name": "", "sure": False, "source": "", "quote": ""},
]
NOTES = {
    "title": TITLE,
    "summary_line": "Launch on Thursday the 14th if the bank sends the test account today.",
    "summary": "The landing page is done. The payment page needs about three days and depends on a test account from the "
               "bank. The team agreed to launch on Thursday the 14th and to write to a small group of old customers "
               "first.",
    "topics": [
        {"title": "Launch date", "points": [
            {"text": "Launch is planned for Thursday the 14th.", "lines": [8],
             "quote": "we launch on Thursday the fourteenth"},
            {"text": "The payment page needs three days and the bank's test account.", "lines": [7],
             "quote": "About three days, if the bank sends us the test account today"}]},
        {"title": "Costs", "points": [
            {"text": "Hosting went from 200 to 400 dollars, which is a rise of 100 percent.", "lines": [9, 10],
             "quote": "200 dollars in October, 400 dollars in November"}]},
    ],
    "decisions": [{"text": "Launch on Thursday the 14th.", "lines": [8], "quote": "we launch on Thursday the fourteenth"},
                  {"text": "Write to a small group of old customers first.", "lines": [14],
                   "quote": "I would start with a small group"}],
    "questions": [{"text": "Is the cookie banner fine under the GDPR?", "lines": [11],
                   "quote": "check whether the cookie banner is fine under the GDPR"}],
    "still_open": [],
    "my_notes": [{"text": "Ask the bank again at noon", "t": 52}],
}
ACTIONS = [
    {"text": "Finish the payment page", "owner": "Sam", "mine": True, "due": None, "stated": True, "confirmed": True,
     "quote": "About three days, if the bank sends us the test account today", "lines": [7]},
    {"text": "Ask Maya to check the cookie banner", "owner": "Sam", "mine": True, "due": None, "stated": True,
     "confirmed": True, "quote": "I will ask Maya to look at the banner tomorrow", "lines": [12]},
    {"text": "Send the landing page numbers", "owner": "Alex", "mine": False, "due": None, "stated": True,
     "confirmed": False, "quote": "I can send the numbers around after the call", "lines": [5]},
]
BRIEF = {
    "about": {"text": "Agree on the launch date and who writes to the customers.", "sources": [1]},
    "people": [{"name": "Alex", "text": "built the landing page; waits for your payment page", "sources": [2]}],
    "left": [{"text": "The landing page was to go live before the launch date is fixed.", "sources": [2]}],
    "open": [{"text": "You promised Maya an estimate for the payment page.", "sources": [2]},
             {"text": "The bank has not sent the test account yet; they wrote that it comes this week.", "sources": [3]}],
    "ready": [{"text": "How many days the payment page still needs, and what it depends on.", "sources": [2, 3]}],
    "missing": ["Slack could not be read: the token no longer works."],
    "sources": [
        {"n": 1, "id": "event", "kind": "event", "label": "Invitation", "title": TITLE, "who": "Sam, Maya, Alex", "when": "",
         "text": "Launch date, payment page, who writes to the customers.", "link": "", "used": True},
        {"n": 2, "id": "page:projects/launch.md", "kind": "page", "label": "Nova's pages", "title": "Website launch plan", "who": "",
         "when": "", "text": "Sam estimates the payment page.", "link": "", "used": True},
        {"n": 3, "id": "Gmail (work):1", "kind": "mail", "label": "Gmail (work)", "title": "Your test account", "who": "The bank to Sam",
         "when": "2026-12-01T09:10:00", "text": "We will send the test account this week.", "link": "https://example.com/mail/1",
         "used": True}],
}
SAY = "About three days. I need the bank's test account first, so if it comes today, Thursday works."


def line(i: int) -> dict:
    t, length, channel, speaker, text = LINES[i - 1]
    name = next((s["name"] for s in SPEAKERS if s["id"] == speaker), "")
    return {"id": i, "t0": float(t), "t1": float(t + length), "channel": channel, "speaker_id": speaker, "speaker": name,
            "text": text, "flags": []}


def event(starts: float, minutes: int = 30) -> dict:
    """The calendar's entry for the sample meeting."""
    day = [datetime.fromtimestamp(t).astimezone().isoformat() for t in (starts, starts + minutes * 60)]
    return {"id": "sample", "title": TITLE, "start": day[0], "end": day[1], "link": "https://example.com/join/launch",
            "attendees": PEOPLE, "about": BRIEF["sources"][0]["text"]}


def brief(meetings, starts: float, key: str = "", mid: int | None = None) -> dict:
    """The sample brief in the store, for a meeting at this time."""
    return meetings.save_brief(key or f"sample@{starts:.0f}", meeting_id=mid, starts=starts, event=event(starts), body=BRIEF, state="ready",
                               t=time.time())


def page_text() -> str:
    """The memory page of this meeting, as Nova would write it."""
    points = [f"- {p['text']} (line {p['lines'][0]})" for t in NOTES["topics"] for p in t["points"]]
    return "\n".join([f"# {TITLE}", "", NOTES["summary"], "", "## Notes", *points, "", "## Decisions",
                      *(f"- {d['text']} (line {d['lines'][0]})" for d in NOTES["decisions"]), ""])


def seed(meetings, started: float | None = None, folder: Path | None = None) -> int:
    """One finished meeting with everything in it. folder: where its memory page is written."""
    started = started or time.time() - 26 * 3600
    page = None
    if folder is not None:
        folder.mkdir(parents=True, exist_ok=True)
        page = folder / "website-launch.md"
        page.write_text(page_text())
    mid = meetings.create(app=APP, title=TITLE, title_by="calendar", people=PEOPLE, started=started,
                          ended=started + 118, state="done", notes_state="ready", cost_usd=0.21,
                          summary_line=NOTES["summary_line"], page=str(page) if page else None)
    for s in SPEAKERS:
        meetings.save_speaker(mid, s["id"], s["name"], s["sure"], s["source"], s["quote"])
    meetings.add_lines(mid, [line(i + 1) for i in range(len(LINES))])
    meetings.add_mark(mid, 52, "Ask the bank again at noon")
    meetings.save_card(mid, {"id": 1, "run": 1, "kind": "say", "origin": "auto", "question": LINES[5][4], "text": SAY,
                             "status": "done", "sources": [], "lines": [6], "t": 41.0, "pinned": False})
    meetings.add_notes(mid, {**NOTES, "summary": NOTES["summary_line"]})
    meetings.set_actions(mid, meetings.add_notes(mid, NOTES, instruction="With more detail")["id"], ACTIONS)
    brief(meetings, started, mid=mid)
    return mid
