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
  without slots matches when its content words (fillers like "please", "the", "my" dropped) are the same.
- An element resolves only when the screen shows as many elements with its role and label as when it was
  recorded, so growing lists (search results, inboxes) stop the replay. Unlabelled elements must be unique.
- Text fields whose label is their own value (Accessibility shows the value when there is no name) do not
  resolve once their value changes.
- Password and secret fields are never stored: a recipe ends before them. Clicks on risky buttons (send,
  pay, delete, sign in...) and, for risky requests, the step that commits are left out too; the replay
  stops there and the model asks the user.

Routine privacy (ported from Freefall tasks/routines.py):
- Typed text is never stored. A typed value is kept only as a slot that points at words of the request; a
  recording that typed anything else is not saved. The stored request keeps its slots as {s0}, {s1}, not the
  values, and slot values that look like keys or credentials are refused.
- Labels are redacted: a step whose label (or page address) would change under redaction, is not one
  printable line, or is too long makes the whole recording unsavable. A request that mentions a password,
  PIN, code or card number is never saved.
- Dialog and cut-off steps: a step aimed at an element inside a dialog or sheet, or at an element that was not
  the one clear enabled match, is not replayed: the recipe ends there and the model takes over with a fresh
  look. A view filled to its cap may be cut off, so nothing resolves in it.
- One enabled match: a step resolves only to exactly one enabled element with its role and label.
"""
from __future__ import annotations

import ast
import copy
import json
import os
import re
import tempfile
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import unquote, urlsplit

from novakit.safety import rules as safety
from novakit.safety.redact import redact

PATH = Path.home() / "Library/Application Support/Nova/recipes.json"
ACTIONS = {"click", "type", "key", "scroll", "focus", "select", "wait", "menu", "menu_pick"}
KEEP = ("do", "text", "replace", "submit", "keys", "direction", "amount", "seconds", "select", "repeat", "path")
COMMIT_KEYS = {"return", "enter", "cmd+return", "cmd+enter", "ctrl+return", "ctrl+enter"}
MARKERS = ("could not", "check failed", "instead of what i typed", "is gone or changed", "refused",
           "missing ", "error:", "unknown step", "not available", "no menu on", "no menu item", "greyed out")
NOT_COUNTED = ("NeedsApproval",)      # waiting for the user: not the recipe's fault
MAX_FAILS = 2
MAX_RECIPES = 300
# ------------------------------------------------------------------ reading fast hands' text views
_WEB_HEAD = re.compile(r"^Chrome page: .* \| (?P<url>\S*) \(scrolled -?\d+ of -?\d+px\)$")
_AX_HEAD = re.compile(r"^App: (?P<app>.*?) \| window: ")
_LINE = re.compile(r"^(?P<id>[we]\d+) (?P<rest>.*)$")
_STR = re.compile(r"""(?<![=\w])('(?:[^'\\\n]|\\.)*'?|"(?:[^"\\\n]|\\.)*"?)""")   # a repr(), maybe cut at 80
_VALUE = re.compile(r"""\bvalue=('(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")""")
_TRAIL = re.compile(r"(?:\s+(?:focused|disabled|secret|\(off screen\)|\[[^\]]*\]))+$")
_LAYER = re.compile(r"\[(menu|popover|sheet|dialog)\]\s*$")
DIALOG_LAYERS = {"sheet", "dialog"}
VIEW_CAPS = {60, 90}          # the element caps of Nova's views: a view filled to one may be cut off
SENSITIVE_REQUEST = re.compile(
    r"pass(?:word|wd|code|phrase)|\bpwd\b|\bpins?\b|\bcvv\b|\bcvc\b|security code|\botp\b|one[- ]time (?:code|password)|"
    r"verification code|2fa code|card number|credit card|debit card|\biban\b|account number|routing number|\bssn\b|"
    r"social security|api key|access token|secret key|private key|seed phrase|recovery phrase", re.I)


def public_line(value, limit: int) -> bool:
    """One printable line, at most `limit` characters, that redaction leaves unchanged (Freefall _public_line)."""
    return (isinstance(value, str) and 0 < len(value) <= limit and bool(value.strip()) and value.isprintable()
            and redact(value) == value)


def cut_off(els: list) -> bool:
    return len(els) in VIEW_CAPS


def _unrepr(s: str) -> str:
    try:
        return str(ast.literal_eval(s))
    except Exception:
        return s[1:]                                    # format_ax cuts long titles at 80 characters


def parse_line(line: str) -> dict | None:
    """One element line of format_web (`w3 text field 'Email' value='x' focused`) or format_ax
    (`e12 Button 'Submit' disabled [sheet]`): {id, role, label, secret, focused, disabled}."""
    m = _LINE.match(line)
    if not m:
        return None
    rest = m["rest"]
    s = _STR.search(rest)
    if s and "value=" in rest[:s.start()]:
        s = None                                        # no label; the quote belongs to the value
    if s:
        role, label, tail = rest[:s.start()].strip(), _unrepr(s.group(1)), rest[s.end():]
    else:
        role, label, tail = _TRAIL.sub("", rest.split(" value=")[0]).strip(), "", rest
    flags = set(re.findall(r"\b(?:focused|disabled|secret)\b", _VALUE.sub("", tail)))
    low = role.lower()
    lay = _LAYER.search(tail)
    return {"id": m["id"], "role": role, "label": label, "focused": "focused" in flags,
            "disabled": "disabled" in flags, "secret": "secret" in flags or "password" in low or "secure" in low,
            "layer": lay.group(1) if lay else ""}


def url_ctx(url: str) -> dict:
    """Where a web view is: host without www, path with numeric or long id-like segments as '*'."""
    p = urlsplit(url or "")
    host = (p.hostname or "").removeprefix("www.")
    segs = ["*" if re.search(r"\d", s) or len(s) > 24 else s for s in p.path.split("/") if s]
    return {"kind": "web", "host": host, "path": "/".join(segs)}


def parse_view(text: str) -> dict:
    """A fast hands view: {ctx, els, focus_secret}. Page text after the element list is never read."""
    ctx, els, focus_secret = None, [], False
    for line in (text or "").splitlines():
        if line.startswith("Page text (start):"):
            break
        if ctx is None and (m := _WEB_HEAD.match(line)):
            ctx = url_ctx(m["url"])
        elif ctx is None and (m := _AX_HEAD.match(line)):
            ctx = {"kind": "ax", "app": m["app"]}
        elif line.startswith("Focused: "):
            focus_secret = focus_secret or "(password field)" in line
        elif el := parse_line(line):
            els.append(el)
    focus_secret = focus_secret or any(e["focused"] and e["secret"] for e in els)
    return {"ctx": ctx, "els": els, "focus_secret": focus_secret}


def describe(el: dict, els: list) -> dict:
    same = [e["id"] for e in els if e["role"] == el["role"] and e["label"] == el["label"]]
    return {"role": el["role"], "label": el["label"], "nth": same.index(el["id"]), "count": len(same)}


def resolve(target: dict, els: list) -> dict | None:
    """The element a descriptor means in a fresh view, only when that is certain: exactly one enabled element
    with its role and label, outside any dialog, in a view that is not cut off (Freefall Step.resolve)."""
    if cut_off(els):
        return None
    same = [e for e in els if e["role"] == target["role"] and e["label"] == target["label"]]
    if len(same) != 1 or target.get("count", 1) != 1:
        return None
    el = same[0]
    if el.get("disabled") or el.get("layer") in DIALOG_LAYERS:
        return None
    return el


def ctx_ok(want: dict | None, now: dict | None, path=True) -> bool:
    if not want:
        return True
    if not now or want["kind"] != now["kind"]:
        return False
    if want["kind"] == "ax":
        return want["app"] == now["app"]
    if want["host"] != now["host"]:
        return False
    a, b = want["path"].split("/"), now["path"].split("/")
    return not path or (len(a) == len(b) and all(x in ("*", y) for x, y in zip(a, b)))


# ------------------------------------------------------------------ requests
SEP = r"""[\s,;:"'“”‘’]+"""
END = r"""[\s.,;:!?"'“”‘’]*"""


def clean(text: str) -> str:
    return " ".join(str(text or "").split()).strip(" .!?,")


def tokens(text: str) -> list[str]:
    """The same words count as the same request; other words for it are known again by the model on this Mac (direct.py)."""
    return re.findall(r"\w+", clean(text).lower())


def _template(req: str, values: list[str]) -> tuple[str, list[str]] | None:
    """A regex for the request with each slot value as a capture group, and the values in group order.
    A value that only occurs inside a longer one stays literal text."""
    spans = []
    for v in sorted(values, key=len, reverse=True):
        for m in re.finditer(r"(?<!\w)" + re.escape(v) + r"(?!\w)", req, re.I):
            if all(m.end() <= a or m.start() >= b for a, b, _ in spans):
                spans.append((m.start(), m.end(), v))
                break
    parts, names, pos = [], [], 0
    for a, b, v in sorted(spans):
        words = re.findall(r"\w+", req[pos:a])
        if not words:
            return None                                 # starts with a slot, or two slots touch
        parts += [r"\W+".join(map(re.escape, words)), "(.+?)"]
        names.append(v)
        pos = b
    tail = re.findall(r"\w+", req[pos:])
    rx = SEP.join(parts + ([r"\W+".join(map(re.escape, tail))] if tail else []))
    return r"^\W*" + rx + END + "$", names


def _seg_has(seg: str, values: list[str]) -> bool:
    s = re.sub(r"[+\-_]", " ", unquote(seg)).lower()
    return any(v.lower() in s for v in values)


def build(request: str, steps: list, end_ctx: dict | None = None) -> dict | None:
    """A recipe from recorded steps, or None when it should not be kept."""
    req, steps = clean(request), copy.deepcopy(steps)
    if not public_line(req, 512) or SENSITIVE_REQUEST.search(req):
        return None                                     # a request about credentials is never kept
    risky_req = safety.risky(request)
    cut, why, handoff = None, "", ""
    for k, st in enumerate(steps):
        label = (st.get("target") or {}).get("label", "") or st.get("path", "").split(">")[-1].strip()
        if st["do"] == "plan":
            cut, handoff = k, st.get("why") or "a step that needs a fresh look"
        elif st.get("secret"):
            cut, why = k, "the password field"
        elif st["do"] in ("click", "menu_pick") and label and safety.risky(label):
            cut, why = k, f"clicking {label!r}"
        elif risky_req and (st.get("submit") or (st["do"] == "key" and str(st.get("keys", "")).lower() in COMMIT_KEYS)):
            cut, why = k, "the step that sends it"
        else:
            continue
        break
    if cut is None and risky_req:
        cut, why = len(steps) - 1, "the last step"
    steps = steps[:cut] if cut is not None else steps
    if len(steps) < 2:
        return None
    for st in steps:                                    # labels and places must survive redaction unchanged
        label = (st.get("target") or {}).get("label", "") or st.get("path", "")
        if label and not public_line(label, 200):
            return None
        c = st.get("ctx") or {}
        if any(v and not public_line(v, 512) for v in (c.get("host"), c.get("path"), c.get("app"))):
            return None
    values: list[str] = []
    for st in steps:
        t = str(st.get("text") or "").strip()
        if st["do"] == "type" and len(t) >= 2 and t.lower() not in [v.lower() for v in values] and \
                re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", req, re.I):
            values.append(t)
    pattern, names = "", []
    if values:
        got = _template(req, values)
        if got is None:
            return None
        pattern, names = got
        names_low = [v.lower() for v in names]
        for st in steps:
            t = str(st.get("text") or "").strip().lower()
            if st["do"] == "type" and t in names_low:
                st["slot"] = f"s{names_low.index(t)}"
                st.pop("text", None)
        for st in steps:
            c = st.get("ctx") or {}
            if c.get("kind") == "web" and c["path"]:
                c["path"] = "/".join("*" if _seg_has(s, names) else s for s in c["path"].split("/"))
        if any(redact(v) != v or SENSITIVE_REQUEST.search(v) for v in names):
            return None                                 # a slot value that looks like a key or a credential
    if any(st["do"] == "type" and "text" in st for st in steps):
        return None                                     # typed text that is not the user's own words: never stored
    stored_req = req
    for i, v in sorted(enumerate(names), key=lambda iv: -len(iv[1])):
        stored_req = re.sub(r"(?<!\w)" + re.escape(v) + r"(?!\w)", "{s%d}" % i, stored_req, count=1, flags=re.I)
    toks = tokens(stored_req if names else req)
    if not toks:
        return None
    return {"id": uuid.uuid4().hex[:12], "request": stored_req, "tokens": toks, "pattern": pattern,
            "slots": [f"s{i}" for i in range(len(names))], "steps": steps, "confirm": why if cut is not None else "",
            "handoff": handoff, "end_ctx": None if cut is not None else end_ctx, "uses": 0, "fails": 0,
            "last_ok": 0.0, "created": time.time()}


# ------------------------------------------------------------------ recording
class Recorder:
    """Collects the steps of one request. Call step() before each act step, finish() when the task ends."""

    def __init__(self, store: "Recipes", request: str):
        self.store, self.request = store, request
        self.steps: list = []
        self.why = ""                                   # set when this run cannot become a recipe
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
        if do == "type" and (el["secret"] or safety.PASSWORD_FIELD.search(el["label"]) if el else v["focus_secret"]):
            out.pop("text", None)                       # a password is never stored
            out["secret"] = True
        self.steps.append(out)

    def finish(self, success: bool, final_view: str | None = None) -> bool:
        """Saves the recipe when the task succeeded; True when one was saved."""
        if not success or self.why:
            return False
        end = parse_view(final_view)["ctx"] if final_view else None
        return self.store.add(build(self.request, self.steps, end))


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

    def add(self, recipe: dict | None) -> bool:
        if not recipe:
            return False
        key = recipe["pattern"] or recipe["tokens"]
        with self.lock:
            rs = [r for r in self.data["recipes"] if (r["pattern"] or r["tokens"]) != key]
            old = next((r for r in self.data["recipes"] if (r["pattern"] or r["tokens"]) == key), None)
            if old:
                recipe["uses"] = old.get("uses", 0)
            rs.append(recipe)
            rs.sort(key=lambda r: (r.get("fails", 0) < MAX_FAILS, r.get("last_ok") or r.get("created", 0)))
            self.data["recipes"] = rs[-MAX_RECIPES:]
            self._save()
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
            n = len(self.data["recipes"])
            self.data["recipes"] = [r for r in self.data["recipes"] if r["id"] != recipe_id]
            if len(self.data["recipes"]) != n:
                self._save()
            return len(self.data["recipes"]) != n

    def match(self, request: str) -> tuple[dict, dict] | None:
        """(recipe, slot values) for a request that clearly asks for a saved task, else None."""
        req = clean(request)
        if not req:
            return None
        toks, risky_req, best = tokens(req), safety.risky(request), None
        with self.lock:
            for r in self.data["recipes"]:
                fails = r.get("fails", 0)
                if fails >= MAX_FAILS or (risky_req and not r.get("confirm")):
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

    def _result(self, recipe: dict, ok: bool, msg: str, view: str, count: bool = True) -> tuple[bool, str]:
        with self.lock:
            r = next((x for x in self.data["recipes"] if x["id"] == recipe["id"]), None)
            if r is not None:
                r["uses"] = r.get("uses", 0) + 1
                if ok:
                    r["fails"], r["last_ok"] = 0, time.time()
                elif count:
                    r["fails"] = r.get("fails", 0) + 1
                self._save()
        head = "Replayed a saved recipe: " if ok else "A saved recipe stopped: "
        return ok, head + msg + ("\n\nNow:\n" + view if view else "")

    # ------------------------------------------------------------------ replaying
    def replay(self, recipe: dict, slots: dict, hands) -> tuple[bool, str]:
        """Run a recipe with hands.see()/hands.act(). (True, log) when every step ran and checked out;
        (False, log) means the model takes over from the view at the end of the log."""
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
            head, _, now = str(res).partition("\n\nNow:\n")
            log.append(head.removeprefix("Done: "))
            low = head.lower()
            if head.startswith("Stopped:"):
                return self._result(recipe, False, "; ".join(log), now, count=False)
            if any(m in low for m in MARKERS):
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
        return self._result(recipe, True, msg, view)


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
        if st["do"] == "type" and (el["secret"] or safety.PASSWORD_FIELD.search(el["label"])):
            return None, "that field takes a password"
        s.update(id=el["id"], label=el["label"])
    elif st["do"] == "type" and parsed["focus_secret"]:
        return None, "the focused field takes a password"
    return s, ""
