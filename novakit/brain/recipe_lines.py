"""How a recipe step is written, read back and matched: command lines, views, goal words and the template a recipe is built from."""
from __future__ import annotations

import ast
import copy
import re
import time
import uuid
from urllib.parse import unquote, urlsplit
from novakit.safety.redact import redact

COMMIT_KEYS = {"return", "enter", "cmd+return", "cmd+enter", "ctrl+return", "ctrl+enter"}
MAX_EXPECT = 80
MAX_FAILED = 5                # routes that failed on the way, kept with a routine
SIMILAR = 0.3                 # goal word overlap (Jaccard) for "a similar goal"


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


def goal_words(text: str) -> str:
    """The goal as a few lowercase words (3+ letters), for a local overlap check."""
    seen: list[str] = []
    for t in tokens(text):
        if len(t) >= 3 and t not in seen:
            seen.append(t)
    return " ".join(seen[:16])


def similar(a: str, b: str) -> bool:
    x, y = set(a.split()), set(b.split())
    return bool(x and y) and len(x & y) / len(x | y) >= SIMILAR


def where_of(ctx: dict | None) -> str:
    """The app or web host a step was recorded in, lowercase (the key the attempt ledger uses too)."""
    c = ctx or {}
    return str(c.get("app") or c.get("host") or "").strip().lower()


def _expect_after(steps: list) -> None:
    """Each step says what the screen should show next: the label of the next step's control when the next step
    was recorded from a new view, else that the screen changes. Steps inside one view say nothing (they run together)."""
    for k, st in enumerate(steps[:-1]):
        nxt = steps[k + 1]
        if st["do"] in ("wait", "plan") or not nxt.get("new_view"):
            st.pop("expect", None)
            continue
        label = (nxt.get("target") or {}).get("label", "")
        st["expect"] = label if label and len(label) <= MAX_EXPECT else "change"
    if steps:
        steps[-1].pop("expect", None)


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


def build(request: str, steps: list, end_ctx: dict | None = None, lasting: bool = False,
          failed: list | None = None) -> dict | None:
    """A recipe from recorded steps, or None when it should not be kept. lasting: the task has lasting
    consequences, so the step that commits is left to the user."""
    req, steps = clean(request), copy.deepcopy(steps)
    if not public_line(req, 512):
        return None                                     # a request that holds a key or is not one plain line
    cut, why, handoff = None, "", ""
    for k, st in enumerate(steps):
        label = (st.get("target") or {}).get("label", "") or st.get("path", "").split(">")[-1].strip()
        if st["do"] == "plan":
            cut, handoff = k, st.get("why") or "a step that needs a fresh look"
        elif st.get("secret"):
            cut, why = k, "the password field"
        elif lasting and (st.get("submit") or (st["do"] == "key" and str(st.get("keys", "")).lower() in COMMIT_KEYS)):
            cut, why = k, "the step that sends it"
        else:
            continue
        break
    if cut is None and lasting:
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
        if any(redact(v) != v for v in names):
            return None                                 # a slot value that looks like a key
    if any(st["do"] == "type" and "text" in st for st in steps):
        return None                                     # typed text that is not the user's own words: never stored
    stored_req = req
    for i, v in sorted(enumerate(names), key=lambda iv: -len(iv[1])):
        stored_req = re.sub(r"(?<!\w)" + re.escape(v) + r"(?!\w)", "{s%d}" % i, stored_req, count=1, flags=re.I)
    toks = tokens(stored_req if names else req)
    if not toks:
        return None
    _expect_after(steps)
    bad = [r for r in dict.fromkeys(failed or []) if public_line(r, 90)][:MAX_FAILED]    # routes that failed on the way
    return {"id": uuid.uuid4().hex[:12], "request": stored_req, "tokens": toks, "pattern": pattern,
            "where": where_of(steps[0].get("ctx")), "goal": goal_words(stored_req if names else req), "failed": bad,
            "slots": [f"s{i}" for i in range(len(names))], "steps": steps, "confirm": why if cut is not None else "",
            "handoff": handoff, "end_ctx": None if cut is not None else end_ctx, "uses": 0, "fails": 0,
            "last_ok": 0.0, "created": time.time()}
