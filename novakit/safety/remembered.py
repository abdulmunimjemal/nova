"""Yeses the user already gave: Nova asked about a step, they said yes, and the same step runs next time unasked.

What is kept is the kind of step, from facts the gate already has: the app or web host, what is done (press, key,
quit), the control's role and name or the key combination, and why Nova asked. Never screen text, typed text or
a message; a name that redaction would change is not kept at all.

A yes is kept only when those facts say what will happen: closing or quitting (a key chord or the quit command),
or a control press that the judge model said does the same kind of thing every time (the same form, save or export,
nothing deciding who or what it reaches). The judge reads that, not a word list. For the rest Nova keeps asking:
- a send, a payment, a delete: what it reaches differs each time;
- typed text and terminal commands: the text decides, and text is never kept;
- what only the risk score asked about: nobody can say what the risk was.
Passwords and signatures always ask. A block never gets here.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from novakit.safety import appkind, redact, rules
from novakit.safety import rules_elements as Relements
from novakit.safety import rules_keys as Rkeys

MAX_YESES = 300
FACTS = ("place", "do", "role", "name", "keys", "why")     # what makes two steps the same kind


def step_for(name: str, inp: dict, ctx: dict, verdict: dict, page_of=lambda app: ()) -> dict | None:
    """The kind of step an ask is about, or None when a yes to it must not be kept. page_of(app) gives a browser
    page's (host, title), or () when it cannot be told."""
    if verdict.get("verdict") != "ask" or not (verdict.get("closes") or verdict.get("control")):
        return None
    text = str(inp.get("text") or inp.get("key") or "")
    if name == "quit_app":
        return _kept({"place": text, "do": "quit", "why": "closes"})
    place, title = str(ctx.get("front_app") or "").strip(), str(ctx.get("window_title") or "")
    if not place or appkind.settings(ctx) or Rkeys.platform_of(ctx) != "macos":
        return None                             # inside a remote desktop the app in front is not the one acted on
    if appkind.browser(ctx):
        place, title = page_of(place) or ("", "")
    if verdict.get("closes"):
        keys = Rkeys.keys_of(text) | Rkeys.held_keys(ctx)
        if name != "key" or keys not in Rkeys.CLOSE_COMBOS:
            return None                         # a wider chord does more: every window, or logging out
        return _kept({"place": place, "do": "key", "keys": "+".join(sorted(keys)), "why": "closes"})
    el = ctx.get("target") if name == "left_click" else ctx.get("focused") if name == "key" else None
    if ctx.get("held") or not verdict.get("repeatable") or not _plain_control(el, ctx):
        return None                             # the judge says what the step reaches or costs may differ next time
    return _kept({"place": place, "do": "press", "role": str(el.get("role") or ""), "name": Relements.own_name(el),
                  "why": "repeats"})


def _plain_control(el, ctx: dict) -> bool:
    """`el` is a named control, not a signature box, and no password is being filled in."""
    if not isinstance(el, dict) or not Relements.own_name(el) or rules.names_signature(el):
        return False
    secure = ctx.get("secure_input")
    return not (rules._is_secure(ctx.get("focused") or {}) or (rules.secure_input_on() if secure is None else secure))


def _kept(step: dict) -> dict | None:
    """The step, when every fact in it is one short plain line that redaction leaves alone."""
    ok = all(v.strip() and len(v) <= 120 and v.isprintable() and redact.redact(v) == v for v in step.values())
    return step if ok else None


def say(step: dict) -> str:
    what = {"quit": "quit {place}", "key": "press {keys} in {place}", "press": 'press "{name}" in {place}'}
    return what[step["do"]].format(**step)


# ---- Other programs drive Nova's hands through the same gate (the MCP server): the user's yes is not theirs ----
_caller = threading.local()


@contextmanager
def another_program():
    _caller.other = True
    try:
        yield
    finally:
        _caller.other = False


def for_another_program() -> bool:
    return getattr(_caller, "other", False)


class Yeses:
    """The store: a small JSON file, read again for every question (there are few), so every window agrees."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.lock = threading.RLock()

    def all(self) -> list[dict]:
        try:
            got = json.loads(self.path.read_text(encoding="utf-8"))["yeses"]
            return [y for y in got if y.get("do") in ("quit", "key", "press") and y.get("place")]
        except Exception:
            return []

    def _save(self, yeses: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".yeses-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"version": 1, "yeses": yeses}, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    @staticmethod
    def _same(a: dict, b: dict) -> bool:
        return all(a.get(k) == b.get(k) for k in FACTS)

    def learn(self, step: dict) -> None:
        with self.lock:
            yeses = self.all()
            if not any(self._same(y, step) for y in yeses):
                yeses.append({**step, "uses": 0, "last_used": date.today().isoformat()})
                # full: the one unused for longest goes
                self._save(sorted(yeses, key=lambda y: str(y.get("last_used")))[-MAX_YESES:])

    def use(self, step: dict) -> bool:
        """True when the user said yes to this kind of step before; counted."""
        with self.lock:
            yeses = self.all()
            for y in yeses:
                if self._same(y, step):
                    y.update(uses=int(y.get("uses") or 0) + 1, last_used=date.today().isoformat())
                    try:
                        self._save(yeses)
                    except OSError:
                        pass                    # only the count is lost; the yes stands
                    return True
        return False

    def forget(self, step: dict) -> bool:
        return bool(self._drop(lambda y: self._same(y, step)))

    def _drop(self, which) -> list[dict]:
        with self.lock:
            yeses = self.all()
            gone = [y for y in yeses if which(y)]
            if gone:
                self._save([y for y in yeses if y not in gone])
            return gone

    def ask_again(self, text: str) -> str:
        """Forget the yeses `text` names (part of the app, site, button or keys; "all" for every one). With no match,
        what is remembered."""
        t = " ".join(str(text or "").lower().split())
        gone = self._drop(lambda y: t == "all" or t in say(y).lower()) if t else []
        if gone:
            return "I will ask again before I " + "; ".join(say(y) for y in gone) + "."
        listing = "\n".join(f"- {say(y)} (done {y.get('uses', 0)} times, last {y.get('last_used')})" for y in self.all())
        return ("Nothing forgotten. " if t else "") + ("Steps they said yes to, done without asking:\n" + listing
                                                      if listing else "No yes is remembered: every risky step asks.")
