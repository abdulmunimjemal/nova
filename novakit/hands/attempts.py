"""The attempt ledger: which routes Nova tried on the screen, per app or site, and how each ended.

Written by code from what the hands report (never by the model): one row per app (or web host) and route, where a
route is the tool plus a short descriptor of what it acted on (an element's role and label, keys, an address).
Rows merge: count, last seen, last outcome. Before Nova acts in an app, `block()` gives a few lines: routes that failed
there for a similar goal, and the route that last worked (a route a finished, checked task used). A checked success
raises the route's confidence; repeated failures retire it.

Privacy: only descriptors of controls are kept, never typed text, field values or message contents. A typing step
keeps the role of the field only; a secret field or a label that looks like an instruction keeps the role only.

Speed: a few small SQLite writes after a step, never before it; every failure is caught and logged, nothing here may
block or break a step.

SQLite at DATA/attempts.db (owner-only folder, like worktasks.py). Rows older than MAX_AGE_S are deleted, the table
is capped at MAX_ROWS."""
from __future__ import annotations

import re
import sqlite3
import threading
import time
from pathlib import Path

from novakit.brain import recipes
from novakit.brain.memory.memory import threat_reason
from novakit.core import paths
from novakit.core.log import log

MAX_AGE_S = 45 * 86400        # older rows decay away
MAX_ROWS = 1500
MAX_ROUTE = 90
RETIRE_AFTER = 3              # failures in a row retire a "last worked" route
SHOW_FAILED = 3
PRUNE_EVERY = 200

OUTCOMES = ("worked", "failed", "refused", "stopped")
REASON_WORDS = {
    "no_change": "changed nothing on screen",
    "step_failed": "a step did not work",
    "refused": "refused by a rule",
    "stopped": "stopped",
}
SKIP_VERBS = {"wait", "noop", "scroll", "move", "hover", "point", "release", "release_mouse", "hold_mouse"}
_KEYS = re.compile(r"^[\w+\- ,]{1,40}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS routes (
  app TEXT NOT NULL,
  route TEXT NOT NULL,
  goal TEXT NOT NULL DEFAULT '',
  fail_goal TEXT NOT NULL DEFAULT '',
  outcome TEXT NOT NULL,
  reason TEXT NOT NULL DEFAULT '',
  count INTEGER NOT NULL DEFAULT 0,
  fails INTEGER NOT NULL DEFAULT 0,
  wins INTEGER NOT NULL DEFAULT 0,
  streak INTEGER NOT NULL DEFAULT 0,
  conf REAL NOT NULL DEFAULT 0,
  first REAL NOT NULL,
  last REAL NOT NULL,
  last_win REAL NOT NULL DEFAULT 0,
  PRIMARY KEY (app, route)
);
"""


goal_words, similar = recipes.goal_words, recipes.similar        # one way to compare goals


def _label(text: str) -> str:
    text = " ".join(str(text or "").split())[:60]
    return "" if not text or threat_reason(text) else text


def _target(step: dict, els: dict) -> str:
    """The element a step acts on, as role and label; the role alone for a field Nova types into or a secret."""
    el = els.get(str(step.get("id") or ""))
    if not el:
        return ""
    role = str(el.get("role") or "element")[:30]
    if el.get("secret") or str(step.get("do")) == "type" or not el.get("label"):
        return role
    label = _label(el["label"])
    return f"{role} '{label}'" if label else role


def routes_of(steps, view: str) -> tuple[str, list[str]]:
    """(the app or web host `view` shows, one route descriptor per step worth remembering), in step order."""
    app, pairs = route_steps(steps, view)
    return app, [r for _i, r in pairs]


def route_steps(steps, view: str) -> tuple[str, list[tuple[int, str]]]:
    """Like routes_of, but each route comes with the index of the step it describes."""
    parsed = recipes.parse_view(view or "")
    ctx = parsed.get("ctx") or {}
    app = str(ctx.get("app") or ctx.get("host") or "")
    els = {e["id"]: e for e in parsed.get("els") or []}
    out: list[tuple[int, str]] = []
    for i, st in enumerate(steps if isinstance(steps, list) else []):
        if not isinstance(st, dict):
            continue
        do = str(st.get("do") or "")
        if not do or do in SKIP_VERBS:
            continue
        if do == "key":
            keys = " ".join(str(st.get("keys") or "").split())
            r = f"key {keys}" if _KEYS.match(keys) else ""
        elif do == "open":
            r = f"open {_label(st.get('name'))}".strip()
            r = r if r != "open" else ""
        else:
            t = _target(st, els)
            r = f"{do} {t}" if t else (f"{do} in the focused field" if do == "type" else "")
        if r:
            out.append((i, r[:MAX_ROUTE]))
    return app, out


def outcomes_for(routes: list[str], status: str, no_change: bool = False, steps_at: list[int] | None = None,
                 broke_at: int | None = None, why: str = "") -> list[tuple[str, str, str]]:
    """[(route, outcome, reason)] for one act call. The steps before the last one ran; a call that failed, was
    refused, stopped or changed nothing puts the blame on the last step. Calls that did not run say nothing.
    When the batch says which step it stopped at (broke_at, with steps_at the step index of each route), that
    step takes the blame, the steps before it worked and the ones after it never ran, so they say nothing."""
    if not routes or status not in ("done", "failed", "refused", "stopped"):
        return []
    if broke_at is not None and steps_at is not None and len(steps_at) == len(routes):
        ran = [(r, i) for r, i in zip(routes, steps_at) if i <= broke_at]
        if not ran:
            return []
        reason = why or ("step_failed" if status == "failed" else status)
        head = [(r, "worked", "") for r, i in ran if i < broke_at]
        blamed = [(r, "failed" if status in ("failed", "done") else status, reason) for r, i in ran if i == broke_at]
        return head + blamed
    last = routes[-1]
    head = [(r, "worked", "") for r in routes[:-1]]
    if status == "done":
        tail = (last, "failed", "no_change") if no_change else (last, "worked", "")
    elif status == "failed":
        tail = (last, "failed", "step_failed")
    else:
        tail = (last, status, status)
    return [*head, tail]


class Ledger:
    def __init__(self, path: str | Path | None = None, clock=time.time):
        path = Path(path) if path else paths.data_dir() / "attempts.db"
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.clock = clock
        self.lock = threading.RLock()
        self.writes = 0
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        with self.lock:
            try:
                self.db.execute("PRAGMA journal_mode=WAL")
                self.db.execute("PRAGMA synchronous=OFF")
            except sqlite3.Error:
                pass
            self.db.executescript(SCHEMA)
        self.prune()

    # ---- writing
    def note(self, app: str, goal: str, route: str, outcome: str, reason: str = "") -> None:
        """One try of `route` in `app` for the task `goal` ended as `outcome`. Never raises."""
        app, route = str(app or "").strip().lower(), str(route or "").strip()[:MAX_ROUTE]
        if not app or not route or outcome not in OUTCOMES:
            return
        now, words = self.clock(), goal_words(goal)
        bad = outcome in ("failed", "refused")
        try:
            with self.lock:
                row = self.db.execute("SELECT streak, wins FROM routes WHERE app=? AND route=?", (app, route)).fetchone()
                if row is None:
                    self.db.execute(
                        "INSERT INTO routes (app, route, goal, fail_goal, outcome, reason, count, fails, streak, first, last)"
                        " VALUES (?,?,?,?,?,?,1,?,?,?,?)",
                        (app, route, words, words if bad else "", outcome, reason, int(bad), int(bad), now, now))
                else:
                    streak = row[0] + 1 if bad else (0 if outcome == "worked" else row[0])
                    self.db.execute(
                        "UPDATE routes SET goal=?, outcome=?, reason=?, count=count+1, fails=fails+?, streak=?, last=?,"
                        " fail_goal=CASE WHEN ? THEN ? ELSE fail_goal END WHERE app=? AND route=?",
                        (words, outcome, reason, int(bad), streak, now, int(bad), words, app, route))
                    if streak >= RETIRE_AFTER:                    # a route that keeps failing is no longer "last worked"
                        self.db.execute("UPDATE routes SET wins=0, conf=0, last_win=0 WHERE app=? AND route=?",
                                        (app, route))
                self.db.commit()
            self._maybe_prune()
        except Exception as e:
            log(f"attempts: note failed ({type(e).__name__})")

    def verified(self, app: str, routes: list[str]) -> None:
        """A task ended checked and done: these routes worked. Each becomes (or stays) the one that last worked
        in the app, with more confidence every time it is checked again."""
        app, now = str(app or "").strip().lower(), self.clock()
        try:
            with self.lock:
                for r in dict.fromkeys(str(x)[:MAX_ROUTE] for x in routes):
                    self.db.execute(
                        "UPDATE routes SET wins=wins+1, last_win=?, streak=0, conf=conf+(1-conf)*0.5 "
                        "WHERE app=? AND route=?", (now, app, r))
                self.db.commit()
        except Exception as e:
            log(f"attempts: verified failed ({type(e).__name__})")

    def prune(self) -> None:
        try:
            with self.lock:
                self.db.execute("DELETE FROM routes WHERE last < ?", (self.clock() - MAX_AGE_S,))
                self.db.execute("DELETE FROM routes WHERE rowid IN (SELECT rowid FROM routes ORDER BY last DESC "
                                "LIMIT -1 OFFSET ?)", (MAX_ROWS,))
                self.db.commit()
        except Exception as e:
            log(f"attempts: prune failed ({type(e).__name__})")

    def _maybe_prune(self) -> None:
        self.writes += 1
        if self.writes % PRUNE_EVERY == 0:
            self.prune()

    # ---- reading
    def block(self, app: str, goal: str) -> str:
        """At most 5 lines for the first screen result in `app`: routes that failed there for a similar goal, and the
        route that last worked. "" when there is nothing to say."""
        app = str(app or "").strip().lower()
        if not app:
            return ""
        old = self.clock() - MAX_AGE_S
        words = goal_words(goal)
        try:
            with self.lock:
                fails = self.db.execute(
                    "SELECT route, reason, fails, fail_goal FROM routes WHERE app=? AND outcome IN ('failed','refused')"
                    " AND last>=? ORDER BY last DESC", (app, old)).fetchall()
                won = self.db.execute(
                    "SELECT route, wins FROM routes WHERE app=? AND wins>0 AND conf>0 AND last_win>=?"
                    " ORDER BY last_win DESC LIMIT 1", (app, old)).fetchone()
        except Exception as e:
            log(f"attempts: block failed ({type(e).__name__})")
            return ""
        lines = []
        for route, reason, n, fg in [f for f in fails if words and similar(words, f[3])][:SHOW_FAILED]:
            lines.append(f"- failed for a similar task: {route} ({REASON_WORDS.get(reason, 'did not work')}"
                         + (f", {n} times" if n > 1 else "") + ")")
        if won:
            lines.append(f"- worked last time, checked{f' {won[1]} times' if won[1] > 1 else ''}: {won[0]}")
        if not lines:
            return ""
        return "Routes tried in this app before (kept by Nova; do not repeat a failed one, try another):\n" + "\n".join(lines)
