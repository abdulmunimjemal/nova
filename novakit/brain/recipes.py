"""Recipes: repeated multi-step tasks replayed in milliseconds, without the model.

When a run of act steps succeeds for a spoken request, the recorder saves it as a recipe. Each step's
element is kept as a stable descriptor, never as its id (ids change on every read): where it was (the page
host and path, or the app), its role, its label, and its place among elements with the same role and label.
When a similar request comes again, match() finds the recipe and replay() resolves every step against the
live view, runs the steps through the hands, and checks each result. Anything unclear stops the replay and
the model takes over from the state so far.

Limits (by design, precision first):
- Typed text becomes a slot only when it appears word for word in the request; other text is replayed as is.
- A request with slots matches only when its fixed words are the same and in the same order; a request
  without slots matches when its words are the same (other words for it are the job of direct.py).
- An element resolves only when the screen shows as many elements with its role and label as when it was
  recorded, so growing lists (search results, inboxes) stop the replay. Unlabelled elements must be unique.
- Text fields whose label is their own value (Accessibility shows the value when there is no name) do not
  resolve once their value changes.
- Password and secret fields are never stored: a recipe ends before them. For a task the model judged to have
  lasting consequences (it sends, pays, deletes: acting.finish_recording asks, no word list does), the step that
  commits is left out too; the replay stops there and the model asks the user.

Routine privacy (ported from Freefall tasks/routines.py):
- Typed text is never stored. A typed value is kept only as a slot that points at words of the request; a
  recording that typed anything else is not saved. The stored request keeps its slots as {s0}, {s1}, not the
  values, and slot values that look like keys or credentials are refused.
- Labels are redacted: a step whose label (or page address) would change under redaction, is not one
  printable line, or is too long makes the whole recording unsavable. A request that holds what was typed
  into a secret field (the field says so itself) is never saved, whatever its words; whether a task keeps a
  secret some other way (a code pressed on a keypad) is the fast model's judgment before anything is kept
  (acting.finish_recording, decide.keeps_secret).
- Dialog and cut-off steps: a step aimed at an element inside a dialog or sheet, or at an element that was not
  the one clear enabled match, is not replayed: the recipe ends there and the model takes over with a fresh
  look. A view filled to its cap may be cut off, so nothing resolves in it.
- One enabled match: a step resolves only to exactly one enabled element with its role and label.
"""
from __future__ import annotations

import copy
import json
import os
import re
import tempfile
import threading
import time
from typing import NamedTuple
from pathlib import Path

from novakit.hands import act_result
from novakit.brain.memory import words
from novakit.brain.recipe_lines import (
    DIALOG_LAYERS,
    build,
    clean,
    ctx_ok,
    cut_off,
    describe,
    goal_words,
    parse_view,
    resolve,
    similar,
    tokens,
    url_ctx,
)

PATH = Path.home() / "Library/Application Support/Nova/recipes.json"
ACTIONS = {"click", "type", "key", "scroll", "focus", "select", "wait", "menu", "menu_pick"}
KEEP = ("do", "text", "replace", "submit", "keys", "direction", "amount", "seconds", "select", "repeat", "path")


class Replayed(NamedTuple):
    ok: bool            # every step ran and checked out
    text: str           # what ran, and the screen at the end, for the model
    whole: bool = False  # that was the whole request: nothing is left for a yes or a hand-over


NOT_COUNTED = ("NeedsApproval",)      # waiting for the user: not the recipe's fault
MAX_FAILS = 2
MAX_RECIPES = 300
MAX_IDLE_S = 60 * 86400       # a routine not used or learned for this long expires


# ------------------------------------------------------------------ recording
class Recorder:
    """Collects the steps of one request. Call step() before each act step, finish() when the task ends."""

    def __init__(self, store: "Recipes", request: str):
        self.store, self.request = store, request
        self.steps: list = []
        self.why = ""                                   # set when this run cannot become a recipe
        self.failed: list[str] = []                     # routes that failed on the way (the attempt ledger's words)
        self._last_view = None

    def step(self, app: str, url: str | None, view_text: str, step: dict):
        """`view_text` is the view the step's id came from (a see() result or the view after "Now:")."""
        if self.why:
            return
        s = dict(step or {})
        do = str(s.get("do") or s.get("action") or "")
        if do not in ACTIONS:
            self.why = f"a {do or 'blank'} step cannot be replayed"
            return
        if do == "menu_pick":                           # an app's own command: found again by its path, whatever the screen shows
            path = s.get("path") or s.get("name") or s.get("menu") or ""
            s["path"] = " > ".join(map(str, path)) if isinstance(path, (list, tuple)) else str(path)
        v = parse_view(view_text)
        ctx = v["ctx"] or (url_ctx(url) if url else None)
        out = {k: s[k] for k in KEEP if k in s}
        out.update(do=do, app=app or "", ctx=ctx, new_view=view_text != self._last_view)
        self._last_view = view_text
        tid = str(s.get("id") or "")
        el = next((e for e in v["els"] if e["id"] == tid), None) if tid else None
        if tid and (el is None or ctx is None):
            self.why = f"{tid} is not in the view it came from"
            return
        if el:
            out["target"] = describe(el, v["els"])
            why = ("a step inside a dialog" if el.get("layer") in DIALOG_LAYERS else
                   "a step on a disabled control" if el.get("disabled") else
                   "a step on a list that may be cut off" if cut_off(v["els"]) else
                   "a step whose target was not one clear match" if out["target"]["count"] != 1 else "")
            if why:                                     # never replayed: the model takes over here
                self.steps.append({"do": "plan", "why": why, "app": app or "", "ctx": ctx,
                                   "new_view": out["new_view"]})
                return
        if do == "type" and (el["secret"] if el else v["focus_secret"]):
            typed = str(out.pop("text", None) or "").strip()     # a password is never stored
            out["secret"] = True
            if typed and re.search(r"(?<!\w)" + re.escape(typed) + r"(?!\w)", self.request, re.I):
                self.why = "the request holds what went into a secret field"     # their words keep the secret
                return
        self.steps.append(out)

    def fail(self, route: str):
        """A route (the attempt ledger's descriptor, never typed text) that failed during this request."""
        if route and route not in self.failed:
            self.failed.append(route)

    def finish(self, success: bool, final_view: str | None = None, lasting: bool = False) -> bool:
        """Saves the recipe when the task succeeded; True when one was saved. lasting: the model judged that the
        task has lasting consequences (it sends, pays or deletes), so the step that commits is not kept."""
        if not success or self.why:
            return False
        end = parse_view(final_view)["ctx"] if final_view else None
        return self.store.add(build(self.request, self.steps, end, lasting, self.failed))


# ------------------------------------------------------------------ the store
class Recipes:
    def __init__(self, path: Path | str = PATH, retry_wait: float = 0.3):
        self.path = Path(path)
        self.retry_wait = retry_wait                    # pause before one more look when a step does not resolve
        self.lock = threading.RLock()
        try:
            self.data = json.loads(self.path.read_text())
            assert isinstance(self.data.get("recipes"), list)
        except Exception:
            self.data = {"version": 1, "recipes": []}
        words.live(self, self.path)

    def scrub(self, req) -> int:
        """Forgetting: routines whose words hold what went are dropped (words.WordsStore)."""
        with self.lock:
            self.data, n = words.scrub_value(self.data, req.matches)
            if n:
                self._save()
            return n

    def holds(self, matches) -> int:
        with self.lock:
            return words.scrub_value(self.data, matches)[1]

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".recipes-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def all(self) -> list[dict]:
        with self.lock:
            return copy.deepcopy(self.data["recipes"])

    def recorder(self, request: str) -> Recorder:
        return Recorder(self, request)

    def _prune(self):
        """Routines that failed twice in a row, or were not used or learned for MAX_IDLE_S, expire."""
        old = time.time() - MAX_IDLE_S
        keep = [r for r in self.data["recipes"]
                if r.get("fails", 0) < MAX_FAILS and max(r.get("last_ok") or 0, r.get("created") or 0) >= old]
        if len(keep) != len(self.data["recipes"]):
            self.data["recipes"] = keep
            self._save()

    def add(self, recipe: dict | None) -> bool:
        if not recipe:
            return False
        key = recipe["pattern"] or recipe["tokens"]
        with self.lock:
            same = [r for r in self.data["recipes"] if (r["pattern"] or r["tokens"]) == key]
            rs = [r for r in self.data["recipes"] if r not in same]
            if same:
                recipe["uses"] = same[0].get("uses", 0)
            rs.append(recipe)
            rs.sort(key=lambda r: (r.get("fails", 0) < MAX_FAILS, r.get("last_ok") or r.get("created", 0)))
            self.data["recipes"] = rs[-MAX_RECIPES:]
            self._save()
            self._prune()
        return True

    def was_wrong(self, recipe_id: str):
        """It ran, and the person says that was not it: not replayed again until the task is learned anew."""
        with self.lock:
            for r in self.data["recipes"]:
                if r["id"] == recipe_id:
                    r["fails"] = MAX_FAILS
                    self._save()

    def forget(self, recipe_id: str) -> bool:
        with self.lock:
            kept = [r for r in self.data["recipes"] if r["id"] != recipe_id]
            if len(kept) == len(self.data["recipes"]):
                return False
            self.data["recipes"] = kept
            self._save()
            return True

    def match(self, request: str) -> tuple[dict, dict] | None:
        """(recipe, slot values) for a request that clearly asks for a saved task, else None."""
        req = clean(request)
        if not req:
            return None
        toks, best = tokens(req), None
        with self.lock:
            for r in self.data["recipes"]:
                fails = r.get("fails", 0)
                if fails >= MAX_FAILS:
                    continue
                slots = {}
                if r["pattern"]:
                    m = re.match(r["pattern"], req, re.I | re.S)
                    if not m:
                        continue
                    slots = {n: v.strip(" ,;:\"'") for n, v in zip(r["slots"], m.groups())}
                    if not all(slots.values()):
                        continue
                elif not (req.lower() == r["request"].lower() if fails else toks == r["tokens"]):
                    continue                            # a demoted recipe needs the very same words
                rank = (fails == 0, r.get("uses", 0), r.get("last_ok", 0.0))
                if best is None or rank > best[0]:
                    best = (rank, copy.deepcopy(r), slots)
        return (best[1], best[2]) if best else None

    def _result(self, recipe: dict, ok: bool, msg: str, view: str, count: bool = True, whole: bool = False) -> Replayed:
        with self.lock:
            r = next((x for x in self.data["recipes"] if x["id"] == recipe["id"]), None)
            if r is not None:
                r["uses"] = r.get("uses", 0) + 1
                if ok:
                    r["fails"], r["last_ok"] = 0, time.time()
                elif count:
                    r["fails"] = r.get("fails", 0) + 1
                self._save()
            self._prune()
        head = "Replayed a saved recipe: " if ok else "A saved recipe stopped: "
        return Replayed(ok, head + msg + ("\n\nNow:\n" + view if view else ""), ok and whole)

    # ------------------------------------------------------------------ offering to the model
    def offer(self, where: str, request: str, view: str) -> tuple[str, str] | None:
        """(recipe id, text for the model) when a saved routine for this app or site has a goal close to the request:
        its steps as one act call, every step with an expect, so the call stops at the first step that no longer fits
        and the model takes over from that view. The first screen's steps carry element ids from `view`; the rest
        name their controls by words (act's `then`). None when nothing fits or the first step does not resolve."""
        where, req = str(where or "").strip().lower(), clean(request)
        words_ = goal_words(req)
        if not where or not words_:
            return None
        now = time.time() - MAX_IDLE_S
        with self.lock:
            cands = [copy.deepcopy(r) for r in self.data["recipes"]
                     if r.get("where") == where and r.get("fails", 0) < MAX_FAILS and similar(words_, r.get("goal", ""))
                     and max(r.get("last_ok") or 0, r.get("created") or 0) >= now]
        cands.sort(key=lambda r: (r.get("uses", 0), r.get("last_ok", 0.0)), reverse=True)
        parsed = parse_view(view)
        for r in cands:
            slots = {}
            if r.get("pattern"):
                m = re.match(r["pattern"], req, re.I | re.S)
                slots = {n: v.strip(" ,;:\"'") for n, v in zip(r["slots"], m.groups())} if m else {
                    n: f"<{n} from the request>" for n in r["slots"]}
            text = _offer_text(r, slots, parsed)
            if text:
                return r["id"], text
        return None

    def offer_result(self, recipe_id: str, ok: bool):
        """The task an offered routine was shown for ended: checked and done counts as a use that worked, anything
        else as a failure; two in a row and the routine expires."""
        with self.lock:
            r = next((x for x in self.data["recipes"] if x["id"] == recipe_id), None)
            if r is None:
                return
            r["uses"] = r.get("uses", 0) + 1
            if ok:
                r["fails"], r["last_ok"] = 0, time.time()
            else:
                r["fails"] = r.get("fails", 0) + 1
            self._save()
            self._prune()

    # ------------------------------------------------------------------ replaying
    def replay(self, recipe: dict, slots: dict, hands) -> Replayed:
        """Run a recipe with hands.see()/hands.act(). ok when every step ran and checked out, and whole when that
        was the whole request (no step left for a yes or a hand-over); else the model takes over from the view at the
        end of the text."""
        steps, log, i, looked = recipe["steps"], [], 0, False
        app = steps[0].get("app", "")
        try:
            view = hands.see(app)
        except Exception as e:
            return self._result(recipe, False, f"could not read the screen ({e})", "", count=False)
        while i < len(steps):
            parsed, batch, why, j = parse_view(view), [], "", i
            app = steps[i].get("app", "")
            while j < len(steps):
                st = steps[j]
                if j > i and (st.get("new_view") or st.get("app", "") != app):
                    break                                # recorded from the view the earlier steps produce
                if not ctx_ok(st.get("ctx"), parsed["ctx"]):
                    why = "the screen is not where this step was recorded"
                    break
                s, why = _concrete(st, parsed, slots)
                if s is None:
                    break
                batch.append(s)
                j += 1
            if not batch:
                if not looked:                           # maybe still loading: one more look
                    looked = True
                    time.sleep(self.retry_wait)
                    view = hands.see(app)
                    continue
                return self._result(recipe, False, "; ".join(log + [why]), view)
            looked = False
            try:
                res = hands.act(batch, app)
            except Exception as e:
                return self._result(recipe, False, "; ".join(log + [str(e)]), view,
                                    count=type(e).__name__ not in NOT_COUNTED)
            now = res.view or ""
            log.append(res.body if res.lead == act_result.DONE else res.head)
            if res.status == "stopped":
                return self._result(recipe, False, "; ".join(log), now, count=False)
            if res.failed:                               # a step broke off or did not do what it should
                return self._result(recipe, False, "; ".join(log), now)
            i = j
            view = now or (hands.see(app) if i < len(steps) else "")
        if view and not ctx_ok(recipe.get("end_ctx"), parse_view(view)["ctx"], path=False):
            return self._result(recipe, False, "; ".join(log + ["it ended somewhere other than last time"]), view)
        msg = "; ".join(log)
        if recipe.get("confirm") and not recipe.get("handoff"):
            msg += f". Not done yet: I stopped before {recipe['confirm']}; ask the user before doing it."
        elif recipe.get("handoff"):
            msg += f". Not done yet: the next step is {recipe['handoff']}; look at the screen and continue."
        return self._result(recipe, True, msg, view, whole=not (recipe.get("confirm") or recipe.get("handoff")))


def _offer_text(r: dict, slots: dict, parsed: dict) -> str:
    """The saved steps of `r` as the model's act call, or "" when its first step does not fit this view."""
    steps, first, then, i = r["steps"], [], [], 0
    app = steps[0].get("app", "")
    while i < len(steps) and (i == 0 or not (steps[i].get("new_view") or steps[i].get("app", "") != app)):
        st = steps[i]
        if st["do"] == "plan" or not ctx_ok(st.get("ctx"), parsed["ctx"]):
            break
        s, _why = _concrete(st, parsed, slots)
        if s is None:
            break
        s.pop("label", None)
        if st.get("expect"):
            s["expect"] = st["expect"]
        first.append(s)
        i += 1
    if not first:
        return ""
    for st in steps[i:]:
        if st["do"] == "plan" or st.get("secret"):
            break
        s = {k: st[k] for k in KEEP if k in st}
        if st.get("slot"):
            s["text"] = slots.get(st["slot"], f"<{st['slot']} from the request>")
        if (st.get("target") or {}).get("label"):
            s["target"] = st["target"]["label"]
        if st.get("expect"):
            s["expect"] = st["expect"]
        then.append(s)
    call = {"steps": first, **({"then": then} if then else {})}
    lines = [f"A saved routine from an earlier checked task here ('{r['request']}') fits this one. If it does, send it as one "
             "act call; every step has an expect, so the call stops at the first step that no longer fits and you go on "
             "from the view it returns. Change anything that is not the same this time:", json.dumps(call, ensure_ascii=False)]
    if any("<" in str(s.get("text", "")) for s in first + then):
        lines.append("A <sN from the request> is a value to take from the request.")
    if r.get("failed"):
        lines.append("These did not work on the way, skip them: " + "; ".join(r["failed"]) + ".")
    if r.get("confirm"):
        lines.append(f"It stops before {r['confirm']}: ask the user before doing that.")
    elif r.get("handoff"):
        lines.append(f"Its last step is not saved: {r['handoff']}.")
    return "\n".join(lines)[:3000]


def _concrete(st: dict, parsed: dict, slots: dict) -> tuple[dict | None, str]:
    """A recorded step with its element resolved to an id in this view, or (None, why)."""
    s = {k: st[k] for k in KEEP if k in st}
    if st.get("secret"):
        return None, "that step types a password"
    if st.get("slot"):
        if not slots.get(st["slot"]):
            return None, "a value from the request is missing"
        s["text"] = slots[st["slot"]]
    t = st.get("target")
    if t:
        el = resolve(t, parsed["els"])
        if el is None:
            return None, f"could not find one clear {t['role']} {t['label']!r}"
        if st["do"] == "type" and el["secret"]:
            return None, "that field takes a password"
        s.update(id=el["id"], label=el["label"])
    elif st["do"] == "type" and parsed["focus_secret"]:
        return None, "the focused field takes a password"
    return s, ""
