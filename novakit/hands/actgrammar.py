"""Lenient act steps: what models actually write, turned into Nova's step dicts.

Ported from Freefall's commands.py line grammar (MIT, github.com/walidboulanouar/freefall):
one command per line, lenient about bullets, numbering, backticks, code fences, commas
between numbers, `click(10, 20)`, smart quotes, escapes in quoted text, and cut-off quotes;
prose lines that do not start with a verb are ignored. Verb aliases as Freefall
(doubleclick, dblclick, rightclick, hover, mouse_move, hotkey, keypress, sleep, write,
finish), the same limits (wait up to 10,000 ms, type up to 2,000 characters, click 1 to 3
times, copy at least 8 x 8) and the 0-1000 grid some model families write coordinates on.

Nova's act tool takes JSON steps; normalize(steps) accepts:
  - a list of step dicts, with lenient verbs and field names ({"action": "dblclick", ...});
  - strings, one line command each ("click 120 340 right x2", "type e12 \"hello\"");
  - one string of many lines (fences and prose allowed).
It returns (steps, problems): problems are the lines it refused, with the reason.

Line grammar (coordinates are pixels of the last look image, origin top-left):
    move X Y | hover X Y            click X Y [left|right|middle] [x1-3]   double X Y
    drag X1 Y1 X2 Y2                scroll X Y DX DY   (DY > 0 scrolls down, in pixels)
    type "text" | type ID "text"    press KEY[+KEY]    hold KEY | release KEY | release all
    hold mouse [left|right|middle] | release mouse     wait MS
    inspect X Y W H                 copy X Y W H       open "name"
    click ID | press ID | focus ID  (an element id from see: e12, w3, #e12)
    point "Click the Apply button"  (hands one pointer step to the grounding model)
"""
from __future__ import annotations

import json

import re
from typing import Any

from novakit.hands import keynames

MAX_WAIT_MS = 10_000
MAX_TYPE_CHARS = 2_000
MIN_COPY_PX = 8
MAX_OPEN_CHARS = 200
MAX_POINT_CHARS = 200
GRID = 1000

VERB_ALIASES = {
    "doubleclick": "double", "double_click": "double", "dblclick": "double", "dbl_click": "double",
    "rightclick": "click", "right_click": "click", "middleclick": "click", "middle_click": "click",
    "tripleclick": "click", "triple_click": "click", "leftclick": "click", "left_click": "click",
    "mouse_move": "move", "mousemove": "move", "hover": "move", "move_mouse": "move",
    "key": "press", "hotkey": "press", "keypress": "press", "keys": "press", "shortcut": "press",
    "sleep": "wait", "pause": "wait", "finish": "done", "write": "type", "enter_text": "type",
    "zoom": "inspect", "copy_region": "copy",
}
LINE_VERBS = {"move", "click", "double", "drag", "scroll", "type", "press", "hold", "release", "wait",
              "inspect", "copy", "open", "point", "focus", "say", "done", "note", "insert", "menu"}
STRING_VERBS = {"type", "say", "done", "note", "point", "open", "insert"}
IGNORED = {"say", "done", "note"}         # Nova speaks for itself; these lines run nothing

# JSON step verbs -> Nova's canonical step names.
STEP_ALIASES = {
    "doubleclick": "double_click", "dblclick": "double_click", "dbl_click": "double_click", "double": "double_click",
    "rightclick": "right_click", "context_click": "right_click", "secondary_click": "right_click",
    "middleclick": "middle_click", "tripleclick": "triple_click", "triple": "triple_click",
    "left_click": "click", "leftclick": "click", "press_element": "click", "tap": "click",
    "hover": "move", "mouse_move": "move", "mousemove": "move", "move_mouse": "move", "point_at": "move",
    "hotkey": "key", "keypress": "key", "press": "key", "keys": "key", "shortcut": "key", "key_press": "key",
    "sleep": "wait", "pause": "wait", "delay": "wait",
    "write": "type", "enter_text": "type", "fill": "type", "input": "type", "type_text": "type",
    "finish": "done", "end": "done",
    "hold_key": "hold", "key_down": "hold", "keydown": "hold", "mouse_down": "hold_mouse",
    "left_mouse_down": "hold_mouse", "mousedown": "hold_mouse", "press_mouse": "hold_mouse",
    "release_key": "release", "key_up": "release", "keyup": "release", "mouse_up": "release_mouse",
    "left_mouse_up": "release_mouse", "mouseup": "release_mouse", "release_all": "release",
    "left_click_drag": "drag", "drag_and_drop": "drag", "drag_to": "drag", "drop": "drag",
    "zoom": "inspect", "copy_region": "copy", "copy_image": "copy", "screenshot_region": "copy",
    "open_app": "open", "launch": "open", "open_url": "open",
    "scroll_to": "scroll", "wheel": "scroll",
    "stroke": "draw", "polyline": "draw", "pen": "draw", "freehand": "draw", "sketch": "draw",
    "paste_answer": "insert", "insert_answer": "insert",
    "resize": "window", "move_window": "window", "place_window": "window",
    "select_option": "select", "choose": "select",
    "ground": "point", "find_and_click": "point",
}
FIELD_ALIASES = {
    "action": "do", "verb": "do", "command": "do", "op": "do", "step": "do", "kind": "do",
    "key": "keys", "combo": "keys", "shortcut": "keys", "hotkey": "keys",
    "value": "text", "string": "text", "content": "text",
    "duration": "seconds", "secs": "seconds", "sec": "seconds", "time": "seconds",
    "milliseconds": "ms", "millis": "ms",
    "element": "id", "element_id": "id", "ref": "id", "target_id": "id",
    "dir": "direction", "notches": "amount",
    "clicks": "count", "times": "count", "click_count": "count",
    "modifiers": "mods", "modifier": "mods", "with": "mods", "holding": "mods",
    "to_id": "to", "drop_on": "to", "target_text": "to_text", "drop_text": "to_text",
    "description": "target", "query": "target", "find": "target", "name_of": "target",
    "app_name": "name", "url": "name", "path": "name",
    "width": "w", "height": "h", "x1": "x", "y1": "y",
}

_PREFIX = re.compile(r"^\s*(?:[-*•>]+\s*|\d+[.)]\s+|`+)?")
_NUM = r"-?\d+(?:\.\d+)?"
_SMART = str.maketrans({"“": '"', "”": '"', "„": '"', "‘": "'", "’": "'"})
_ID = re.compile(r"^#?([ew]\d{1,7})$", re.I)


class Problem(str):
    """A refused line or step: str() is the reason."""


def quote(text: str) -> str:
    s = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t")
    return f'"{s}"'


def unquote(text: str) -> str:
    s = text.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        s = s[1:-1]
        out, i = [], 0
        while i < len(s):
            ch = s[i]
            if ch == "\\" and i + 1 < len(s):
                nxt = s[i + 1]
                out.append({"n": "\n", "t": "\t", '"': '"', "'": "'", "\\": "\\"}.get(nxt, "\\" + nxt))
                i += 2
                continue
            out.append(ch)
            i += 1
        return "".join(out)
    return s


def _unterminated(text: str) -> bool:
    s = text.strip()
    if not s or s[0] not in "\"'":
        return False
    i = 1
    while i < len(s):
        if s[i] == "\\":
            i += 2
            continue
        if s[i] == s[0]:
            return False
        i += 1
    return True


def _clean(line: str) -> str:
    s = line.translate(_SMART).strip()
    s = _PREFIX.sub("", s, count=1)
    s = s.rstrip("`").strip()
    s = re.sub(r"^([A-Za-z_]+)\((.*)\)\s*;?$", r"\1 \2", s)     # click(10, 20) -> click 10, 20
    return s


def _nums(tokens: list[str], n: int) -> list[float] | None:
    if len(tokens) < n:
        return None
    out = []
    for t in tokens[:n]:
        if not re.fullmatch(_NUM, t):
            return None
        out.append(float(t))
    return out


def parse_line(line: str) -> dict | Problem | None:
    """One line -> a step dict, a Problem, or None (blank or prose)."""
    s = _clean(line)
    if not s or s.startswith("#") or s.startswith("//"):
        return None
    if re.search(r"\b(?:x|y|id)\s*[:=]", s):
        kv = kv_step(s)
        if kv:
            n = normalize_step(kv)
            return n
    m = re.match(r"([A-Za-z_]+)\b(.*)$", s, re.S)
    if not m:
        return None
    word, rest = m.group(1), m.group(2).strip()
    verb_raw = word.lower()
    verb = VERB_ALIASES.get(verb_raw, verb_raw)
    if verb not in LINE_VERBS:
        return None
    bad = lambda why: Problem(f"{s!r}: {why}")    # noqa: E731
    toks = [t for t in re.split(r"[\s,]+", rest) if t]

    # Element-id lines: click e12 / press #w3 / focus e5 / type e5 "text" / menu e2
    if toks and _ID.match(toks[0]) and verb in ("click", "press", "focus", "type", "menu", "double", "move", "insert"):
        i = _ID.match(toks[0]).group(1).lower()
        tail = rest[len(toks[0]):].strip().lstrip(",").strip()
        if verb in ("click", "press"):
            if verb_raw in ("rightclick", "right_click"):
                return {"do": "right_click", "id": i}
            if tail:
                return bad("click ID takes no options")
            return {"do": "click", "id": i}
        if verb == "double":
            return {"do": "double_click", "id": i}
        if verb == "move":
            return {"do": "move", "id": i}
        if verb in ("focus", "menu"):
            return {"do": verb, "id": i}
        if tail.startswith(":"):
            tail = tail[1:].strip()
        if _unterminated(tail):
            return bad("unterminated quoted string")
        if not (len(tail) >= 2 and tail[0] in "\"'" and tail[-1] == tail[0]):
            return bad('type ID needs quoted text: type e5 "text"')
        text = unquote(tail)
        if not text:
            return bad("type needs text")
        if len(text) > MAX_TYPE_CHARS:
            return bad(f"type text longer than {MAX_TYPE_CHARS} characters")
        return {"do": "type", "id": i, "text": text}

    if verb in STRING_VERBS:
        quoted = len(rest) >= 2 and rest[0] in "\"'" and rest[-1] == rest[0]
        if not quoted and word[0].isupper():
            return None                    # "Type the query into..." is prose
        if rest.startswith(":"):
            rest = rest[1:].strip()
        if verb in ("type", "insert"):         # "type text: Item" / "type text=Item": the label is not the text
            rest = re.sub(r"^text\s*[:=]\s*", "", rest, flags=re.I)
        if _unterminated(rest):
            return bad("unterminated quoted string")
        text = unquote(rest)
        if verb in IGNORED:
            return {"do": "noop", "said": verb}
        if verb in ("type", "insert"):
            if not text:
                return bad("type needs text")
            if len(text) > MAX_TYPE_CHARS:
                return bad(f"type text longer than {MAX_TYPE_CHARS} characters")
            return {"do": verb, "text": text}
        if verb == "point":
            if not (text.strip() and len(text) <= MAX_POINT_CHARS and text.isprintable()):
                return bad(f"point needs one short instruction (1-{MAX_POINT_CHARS} printable characters)")
            return {"do": "point", "target": text}
        if not (text.strip() and len(text) <= MAX_OPEN_CHARS and text.isprintable()):
            return bad(f"open needs an app, folder or link (1-{MAX_OPEN_CHARS} printable characters)")
        return {"do": "open", "name": text}

    if verb in ("move", "double"):
        xy = _nums(toks, 2)
        if xy is None:
            return bad(f"{verb} needs X Y") if toks and re.match(_NUM, toks[0]) else None
        return {"do": "move", "x": xy[0], "y": xy[1]} if verb == "move" else \
            {"do": "click", "x": xy[0], "y": xy[1], "button": "left", "count": 2}
    if verb == "click":
        xy = _nums(toks, 2)
        if xy is None:
            return bad("click needs X Y or an element id") if toks and re.match(_NUM, toks[0]) else None
        button = {"rightclick": "right", "right_click": "right", "middleclick": "middle",
                  "middle_click": "middle"}.get(verb_raw, "left")
        count = 3 if verb_raw in ("tripleclick", "triple_click") else 1
        mods: list[str] = []
        for t in toks[2:]:
            tl = t.lower()
            if tl in ("left", "right", "middle"):
                button = tl
            elif re.fullmatch(r"x[1-3]", tl):
                count = int(tl[1:])
            elif keynames.normalize_key(tl) in keynames.MODIFIERS:
                mods.append(keynames.normalize_key(tl))
            else:
                return bad(f"unknown click option {t!r}")
        step = {"do": "click", "x": xy[0], "y": xy[1], "button": button, "count": count}
        if mods:
            step["mods"] = mods
        return step
    if verb == "drag":
        named = [t.lstrip("#").lower() for t in toks if t.lower() not in ("to", "onto", "->", "on")]
        if len(named) == 2 and all(_ID.match(t) for t in named):
            return {"do": "drag", "id": named[0], "to": named[1]}      # "drag w32 to w40"
        v = _nums(toks, 4)
        if v is None:
            return bad("drag needs X1 Y1 X2 Y2, or an id and a target: drag w32 to w40")
        return {"do": "drag", "x": v[0], "y": v[1], "x2": v[2], "y2": v[3]}
    if verb == "scroll":
        v = _nums(toks, 4)
        if v is None:
            if toks and toks[0].lower() in ("up", "down", "left", "right"):
                n = _nums(toks[1:], 1)
                return {"do": "scroll", "direction": toks[0].lower(), "amount": int(n[0]) if n else 3}
            return bad("scroll needs X Y DX DY")
        return {"do": "scroll", "x": v[0], "y": v[1], "dx": v[2], "dy": v[3]}
    if verb in ("inspect", "copy"):
        v = _nums(toks, 4)
        if v is None:
            return bad(f"{verb} needs X Y W H")
        if verb == "inspect" and (v[2] <= 0 or v[3] <= 0):
            return bad("inspect needs positive W H")
        if verb == "copy" and (v[2] < MIN_COPY_PX or v[3] < MIN_COPY_PX):
            return bad(f"copy needs W and H of at least {MIN_COPY_PX}")
        return {"do": verb, "x": v[0], "y": v[1], "w": v[2], "h": v[3]}
    if verb == "press":
        if not toks:
            return bad("press needs KEY[+KEY]")
        combo = rest.replace(" ", "") if "+" in rest else toks[0]
        if keynames.parse_combo(combo) is None:
            return bad(f"unknown key in {rest!r}")
        return {"do": "key", "keys": combo}
    if verb in ("hold", "release"):
        if not toks:
            return bad(f"{verb} needs KEY")
        if toks[0].lower() == "mouse":
            button = toks[1].lower() if len(toks) > 1 else "left"
            if button not in ("left", "right", "middle"):
                return bad(f"unknown mouse button {toks[1]!r}")
            return {"do": "hold_mouse", "button": button} if verb == "hold" else {"do": "release_mouse"}
        if verb == "release" and toks[0].lower() == "all":
            return {"do": "release", "key": "all"}
        k = keynames.normalize_key(toks[0])
        if k is None:
            return bad(f"unknown key {toks[0]!r}")
        return {"do": verb, "key": k}
    if verb == "wait":
        v = _nums(toks, 1)
        if v is None:
            return bad("wait needs MS")
        if not 0 <= v[0] <= MAX_WAIT_MS:
            return bad(f"wait must be 0-{MAX_WAIT_MS} ms")
        return {"do": "wait", "ms": v[0]}
    return None


def parse_text(text: str) -> tuple[list[dict], list[Problem]]:
    """Many lines (code fences and prose allowed) -> (steps, problems)."""
    steps, problems, fence = [], [], False
    for line in str(text).splitlines():
        st = line.strip()
        if st.startswith("```"):
            fence = not fence
            rest = st.lstrip("`").strip()
            if not rest or (re.fullmatch(r"[A-Za-z0-9_-]+", rest) and rest.lower() not in LINE_VERBS):
                continue
            line = rest
        p = parse_line(line)
        if isinstance(p, Problem):
            problems.append(p)
        elif p:
            steps.append(p)
    return steps, problems


def _as_list(v) -> list[str]:
    if v is None or v == "":
        return []
    if isinstance(v, str):
        return [p for p in re.split(r"[+,\s]+", v) if p]
    if isinstance(v, (list, tuple)):
        return [str(x) for x in v if str(x).strip()]
    return []


_KV = re.compile(r"\b(x|y|x2|y2|id|text|direction|amount|keys|button|count)\s*[:=]\s*"
                 r"(\"[^\"]*\"|'[^']*'|[#\w.\-+]+)", re.I)


def kv_step(text: str) -> dict | None:
    """'click,x:237,y:242}]} (Note: ...)' or 'click x=237 y=242': a verb with key:value pairs, the shape some
    models write when their JSON breaks. None when the text is not that shape."""
    m = re.match(r"\s*([A-Za-z_]+)[\s,;:({]+(.*)$", str(text or ""), re.S)
    if not m:
        return None
    pairs = _KV.findall(m.group(2))
    if not pairs:
        return None
    out: dict[str, Any] = {"do": m.group(1).lower()}
    for k, v in pairs:
        v = v.strip("\"'")
        try:
            out[k.lower()] = float(v) if "." in v else int(v)
        except ValueError:
            out[k.lower()] = v
    return out


def normalize_step(st: dict) -> dict | Problem:
    """A JSON step with lenient names -> canonical Nova step (does not check ids or bounds)."""
    if isinstance(st.get("do"), str) and re.search(r"[:=]", st["do"]):
        kv = kv_step(st["do"])
        if kv:
            st = {**{k: v for k, v in st.items() if k != "do"}, **kv}
    s: dict[str, Any] = {}
    for k, v in st.items():
        kk = FIELD_ALIASES.get(str(k).lower(), str(k).lower())
        if kk not in s or k == kk:
            s[kk] = v
    do = str(s.get("do") or "").strip().lower().replace("-", "_").replace(" ", "_")
    if do and not re.fullmatch(r"[a-z_]+", do):  # "key,keys:" or "click id=": a garbled step
        return Problem(f"{st!r}: do must be one action word, with its fields as separate keys, like "
                       '{"do": "key", "keys": "cmd+a"} or {"do": "click", "id": "w12"}')
    if do and not re.search(r"[a-z]", do):      # {"do": 1, "id": 35}: a weak model's garbled step
        return Problem(f"{st!r}: do must be an action word (click, type, press, scroll, drag, wait), "
                       "and id an id from the view, like w35")
    if not do and "text" in s:
        do = "type"
    if not do and s.get("keys"):
        do = "key"
    raw_do = do
    do = STEP_ALIASES.get(do, do)
    s["do"] = do
    if isinstance(s.get("id"), str):
        m = _ID.match(s["id"].strip())
        if m:
            s["id"] = m.group(1).lower()
    for xy_key in ("coordinate", "coords", "position", "point", "at", "xy"):
        v = s.get(xy_key)
        if isinstance(v, (list, tuple)) and len(v) == 2 and "x" not in s:
            s["x"], s["y"] = v[0], v[1]
            s.pop(xy_key, None)
    for xy_key in ("to_coordinate", "end", "end_coordinate", "to_xy"):
        v = s.get(xy_key)
        if isinstance(v, (list, tuple)) and len(v) == 2 and "x2" not in s:
            s["x2"], s["y2"] = v[0], v[1]
            s.pop(xy_key, None)
    if isinstance(s.get("to"), (list, tuple)) and len(s["to"]) == 2:
        s["x2"], s["y2"] = s.pop("to")
    region = s.get("region") or s.get("rect")
    if isinstance(region, (list, tuple)) and len(region) == 4 and "w" not in s:
        s["x"], s["y"], s["w"], s["h"] = region
    if "mods" in s:
        mods = []
        for m in _as_list(s["mods"]):
            k = keynames.normalize_key(m)
            if k not in keynames.MODIFIERS:
                return Problem(f"unknown modifier {m!r}")
            mods.append(k)
        s["mods"] = mods
    if do in ("right_click", "middle_click", "triple_click", "double_click") and "x" in s:
        s["button"] = {"right_click": "right", "middle_click": "middle"}.get(do, "left")
        s["count"] = {"double_click": 2, "triple_click": 3}.get(do, int(s.get("count") or 1))
        s["do"] = "click"
    elif do == "middle_click":
        s["do"], s["button"] = "click", "middle"
    elif do == "triple_click":
        s["do"], s["count"] = "click", 3
    if s["do"] == "key" and s.get("id") and not s.get("keys"):
        s["do"] = "click"                    # "press e12" presses the element, as Freefall's press #N
    if raw_do == "release_all":
        s["key"] = "all"
    if do in ("hold", "release") and str(s.get("key") or s.get("keys") or "").lower() == "mouse":
        s["do"] = "hold_mouse" if do == "hold" else "release_mouse"
    if do == "key" and isinstance(s.get("keys"), (list, tuple)):
        s["keys"] = "+".join(str(k) for k in s["keys"])
    if s["do"] == "key" and not str(s.get("keys") or s.get("key") or "").strip() and not s.get("id"):
        return Problem(f"{st!r}: key needs keys, like {{\"do\": \"key\", \"keys\": \"cmd+a\"}}")
    if s["do"] == "key" and isinstance(s.get("keys"), str) and len(s["keys"].strip()) > 1 \
            and keynames.parse_combo(s["keys"].strip()) is None and not s.get("id") and "+" not in s["keys"]:
        s = {"do": "type", "text": s.pop("keys")}     # {"do": "key", "keys": "Rent"}: words, not key names
    if s["do"] == "click":
        c = s.get("count", 1)
        try:
            c = int(c)
        except (TypeError, ValueError):
            return Problem("click count must be 1-3")
        if not 1 <= c <= 3:
            return Problem("click count must be 1-3")
        s["count"] = c
        b = str(s.get("button") or "left").lower()
        if b not in ("left", "right", "middle"):
            return Problem(f"unknown mouse button {b!r}")
        s["button"] = b
    if s["do"] == "wait":
        ms = s.get("ms")
        secs = s.get("seconds")
        try:
            ms = float(ms) if ms is not None else (float(secs) * 1000 if secs is not None else 500.0)
        except (TypeError, ValueError):
            return Problem("wait needs seconds or ms")
        if not 0 <= ms <= MAX_WAIT_MS:
            return Problem(f"wait must be 0-{MAX_WAIT_MS // 1000} seconds")
        s["ms"] = ms
    if s["do"] == "paste_text" and "rows" in s:          # a table: tabs between cells, a line for each row
        rows = s.pop("rows")
        if not (isinstance(rows, (list, tuple)) and rows and all(isinstance(r, (list, tuple)) for r in rows)):
            return Problem("paste_text needs rows as a list of rows, each a list of that row's cells, like "
                           '{"do": "paste_text", "rows": [["a", "b"], ["c", 1]]}')
        s["text"] = "\n".join("\t".join("" if v is None else str(v) for v in r) for r in rows)
    if s["do"] in ("type", "insert") and len(str(s.get("text") or "")) > MAX_TYPE_CHARS:
        return Problem(f"type text longer than {MAX_TYPE_CHARS} characters; split it into several steps")
    if s["do"] == "copy" and ("w" in s or "h" in s):
        try:
            if float(s.get("w", 0)) < MIN_COPY_PX or float(s.get("h", 0)) < MIN_COPY_PX:
                return Problem(f"copy needs w and h of at least {MIN_COPY_PX}")
        except (TypeError, ValueError):
            return Problem("copy needs x, y, w, h")
    return s


def normalize(steps) -> tuple[list[dict], list[Problem]]:
    """Whatever the model sent as steps -> (canonical steps, problems)."""
    if isinstance(steps, str):
        txt = steps.strip()
        if txt.startswith("[") or txt.startswith("{"):
            import json
            try:
                steps = json.loads(txt)
            except ValueError:
                return parse_text(txt)
        else:
            return parse_text(txt)
    if isinstance(steps, dict):
        steps = [steps]
    out, problems = [], []
    for st in steps or []:
        if isinstance(st, str):
            got, probs = parse_text(st)
            out.extend(got)
            problems.extend(probs)
        elif isinstance(st, dict):
            n = normalize_step(st)
            if isinstance(n, Problem):
                problems.append(n)
            else:
                out.append(n)
    return out, problems


# ------------------------------------------------------------------ coordinate grid
PIXELS, NORM1000 = "pixels", "norm1000"


def model_space(model: str) -> str:
    """Freefall commands.model_space: Gemini and Qwen3-VL write on a 0-1000 grid, others pixels."""
    model = str(model or "").lower()
    name = model.rsplit("/", 1)[-1]
    if re.match(r"qwen3-vl(?:$|[:-])", name):
        return NORM1000
    return NORM1000 if "gemini" in model else PIXELS


def coordinate_space(setting: str, model: str) -> str:
    s = str(setting or "auto").lower()
    if s in (PIXELS, NORM1000):
        return s
    return model_space(model)


def grid_to_px(v: float, size: int) -> int:
    v = max(0, min(GRID - 1, float(v)))
    return max(0, min(size - 1, int(v / GRID * size)))


def grid_len_to_px(v: float, size: int) -> int:
    return max(1, round(max(0, min(GRID, float(v))) / GRID * size))


def step_to_pixels(step: dict, width: int, height: int) -> dict:
    """A step written on the 0-1000 grid -> image pixels (points and sizes; scroll amounts stay)."""
    s = dict(step)
    for kx, ky in (("x", "y"), ("x2", "y2")):
        if kx in s and ky in s:
            s[kx], s[ky] = grid_to_px(s[kx], width), grid_to_px(s[ky], height)
    if "w" in s and "h" in s and s.get("do") in ("copy", "inspect"):
        s["w"], s["h"] = grid_len_to_px(s["w"], width), grid_len_to_px(s["h"], height)
    return s


def with_then(inp: dict) -> dict:
    """An act call's steps and its then steps (the steps on the screens the first ones bring up) as one list, in
    order. The call as it was when it has no then, or when either list is not a list."""
    if not isinstance(inp, dict) or not inp.get("then"):
        return inp
    steps, then = inp.get("steps"), inp.get("then")
    for name, v in (("steps", steps), ("then", then)):
        if isinstance(v, str):
            try:
                v = json.loads(v)
            except ValueError:
                return inp
            steps, then = (v, then) if name == "steps" else (steps, v)
    if not isinstance(steps, list) or not isinstance(then, list):
        return inp
    return {**{k: v for k, v in inp.items() if k != "then"}, "steps": steps + then}
