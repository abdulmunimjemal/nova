"""Is an app that records and plays sound in a call, which event of the calendar is it, and which meeting does it go on from?

The small model on this Mac judges from the app's name and its window titles. When it is not sure, the offer asks the user,
and the answer is remembered: for the same window it decides, for another window of that app the model is told about it."""
from __future__ import annotations

from datetime import timedelta

from novakit.assistant import proactive as pro
from novakit.assistant import proactive_signals as PS
from novakit.voice.listen.own_voice import own_share, word_count

K_ANSWERS = "meeting.calls"          # [{app, titles, call}], the newest last
KEEP = 40
CALL_P, OTHER_P = 0.72, 0.55        # surer than the first: a call; below the second: not one; between: the user is asked
JUDGE_S = 4.0
EARLY = timedelta(minutes=10)        # people join before the start
TITLE = 0.8                          # so much of an event's title stands in a window's title: it is that event

WINDOW_P = 0.6                       # 25 made-up titles: windows with a call 0.64 to 0.87, others up to 0.56

WINDOW_QUESTION = ("Is the call itself in this window?", ["Yes", "No"])
QUESTION = ("Is the user in a call or an online meeting with other people?", ["Yes", "No"])


class Calls:
    """store: core/store.Store. choose as Parts.choose. titles(app): the titles of its windows, [] when they are private."""

    def __init__(self, store, choose, titles):
        self.store, self.choose, self.titles = store, choose, titles
        self._windows: dict[tuple, bool] = {}

    def judge(self, app: str) -> bool | None:
        """True: a call. False: not one. None: ask the user."""
        titles = self.titles(app)[:5]
        before = [a for a in self.store.get_state(K_ANSWERS, []) or [] if a["app"] == app]
        same = next((a for a in reversed(before) if a["titles"] == titles), None)
        if same and titles:
            return same["call"]
        state = "\n".join([f"The app {app} records from the microphone and plays sound."] +
                          [f'Its window: "{t[:120]}"' for t in titles] +
                          [f"Earlier, with the window \"{', '.join(a['titles'])[:120]}\", the user said this was "
                           f"{'a call' if a['call'] else 'not a call'}." for a in before[-4:]])
        asked = self.choose(state, {"call": QUESTION})
        got = asked.wait(JUDGE_S) if asked else None
        if not got:
            return None
        p = got["call"]["Yes"]
        return True if p >= CALL_P else False if p <= OTHER_P else None

    def in_window(self, app: str, title: str) -> bool:
        """Is the call in the window with this title? Another tab or window of the same app may be private, so it has to be
        clear: without an answer it is not."""
        if (app, title) not in self._windows:
            asked = self.choose(f'The user is in an online call in the app {app}. One of its windows is called "{title[:120]}".',
                                {"window": WINDOW_QUESTION}) if title else None
            got = asked.wait(JUDGE_S) if asked else None
            if not got:
                return False
            self._windows[app, title] = got["window"]["Yes"] >= WINDOW_P
        return self._windows[app, title]

    def remember(self, app: str, call: bool) -> None:
        old = self.store.get_state(K_ANSWERS, []) or []
        self.store.set_state(K_ANSWERS, (old + [{"app": app, "titles": self.titles(app)[:5], "call": call}])[-KEEP:])


def times(ev: dict) -> tuple[float, float] | None:
    """(start, end) of an event that is a meeting with a time, else None."""
    start, end = pro._parse_dt(ev.get("start")), pro._parse_dt(ev.get("end"))
    if start is None or ev.get("all_day") or not PS.event_is_meeting(ev):
        return None
    return start.timestamp(), (end or start + timedelta(minutes=30)).timestamp()


def event_key(ev: dict) -> str:
    """One event in two calendars has one key; each day of a series has its own."""
    return f"{ev.get('id') or ev.get('title')}@{times(ev)[0]:.0f}"


def event_now(events: list[dict], now: float, titles: list[str]) -> dict | None:
    """The one event this call can be. When two fit, the window's title decides; when it does not, nobody guesses."""
    fit = {}
    for ev in events or []:
        if (when := times(ev)) and when[0] - EARLY.total_seconds() <= now < when[1]:
            fit[(ev.get("title"), when[0])] = ev            # the same event stands in two calendars
    if len(fit) > 1:
        named = {k: ev for k, ev in fit.items() if ev.get("title") and own_share(ev["title"], titles) >= TITLE}
        fit = named or fit
    return next(iter(fit.values())) if len(fit) == 1 else None


def goes_on_from(rows: list[dict], titles: list[str], people: list[str]) -> dict | None:
    """The past meeting that a call without an event surely goes on from: the window is called like it, or the same people
    are in it and nobody else. rows: past meetings, the newest first. When more than one could be meant: None."""
    who = {p.casefold() for p in people}
    named = [r for r in rows if r["title_by"] != "app" and word_count(r["title"]) > 1 and own_share(r["title"], titles) >= TITLE]
    if named:
        return named[0] if len({r["title"].casefold() for r in named}) == 1 else None
    return next((r for r in rows if who and {p.casefold() for p in r["people"]} == who), None)
