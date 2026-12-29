"""The element table: an app's controls as a list with ids, what see() shows the model and act() takes back.

Ported from Freefall (MIT; the notice is in ax.py). An id stays usable while one of the last ID_TABLES tables lists it, and every use
re-reads and re-checks its element first (lookup).
"""
from __future__ import annotations

import itertools
import threading
from collections import Counter
from typing import NamedTuple

import ApplicationServices as A

from novakit.hands import apps
from novakit.hands import ax
from novakit.hands import axmatch
from novakit.hands import axread

# What the element table lists (AXSearch.roles) and what counts as actionable.
LIST_ROLES = ax.TEXT_ROLES | ax.PRESS_ROLES | {"AXStaticText", "AXCell", "AXRow", "AXImage", "AXLink", "AXDisclosureTriangle"}
ACTIONABLE = ax.TEXT_ROLES | ax.PRESS_ROLES | {"AXCell", "AXRow"}
ID_TABLES = 8  # Freefall ElementTableStore capacity: ids of the last 8 element tables stay usable
TABLE_LIMIT = 150  # Freefall ElementOrdering.defaultLimit
FRAME_TOLERANCE = 1.0  # points (ElementCheck.tolerance)
_lock = threading.RLock()
_ids: dict[str, dict] = {}  # id -> {el, pid, key, snap, tables}
_by_key: dict[tuple, str] = {}
_tables: list[int] = []  # the last ID_TABLES table numbers, oldest first
_table_counter = itertools.count(1)
_id_counter = itertools.count(1)


class Table(list):
    """An element table: the rows, plus whether the cap cut some off (Freefall's
    "more not listed") and its number."""
    truncated = False
    table = 0


def id_pid(i: str) -> int | None:
    """The process an e-id was read from (None when unknown or expired)."""
    with _lock:
        e = _ids.get(i)
    return int(e["pid"]) if e and e.get("pid") else None


def row_words(row) -> str:
    """Where a line of an outline or tree sits ("line 9, level 0"), so the model can tell a parent line from
    a child line with the same words."""
    level, index = ax.attr(row, "AXDisclosureLevel"), ax.attr(row, "AXIndex")
    if level is None:
        return ""
    try:
        return (f"line {int(index) + 1}, " if index is not None else "") + f"level {int(level)}"
    except (TypeError, ValueError):
        return ""


def _snapshot(d: dict, pid: int) -> tuple:
    f = ax.frame_of(d) or {"x": 0, "y": 0, "w": 0, "h": 0}
    name = "\x1f".join(ax.as_text(d.get(k)) for k in ("AXTitle", "AXDescription", "AXPlaceholderValue", "AXIdentifier"))
    return (ax.as_text(d.get("AXRole")), name, (f["x"], f["y"], f["w"], f["h"]), pid)


def new_table() -> int:
    """Start an element table. Ids listed only in tables older than the last ID_TABLES are dropped
    (Freefall ElementTableStore): an id the model saw a few reads ago still resolves, and every use
    re-reads and re-checks the element first (lookup)."""
    n = next(_table_counter)
    with _lock:
        _tables.append(n)
        while len(_tables) > ID_TABLES:
            _tables.pop(0)
        keep = set(_tables)
        for k in [k for k, v in _ids.items() if not (v["tables"] & keep)]:
            _by_key.pop(_ids.pop(k)["key"], None)
    return n


def register(el, d: dict, pid: int, table: int | None = None) -> str:
    """A stable id for this element (same process, role, name and frame -> same id) while one of the
    last ID_TABLES tables lists it."""
    snap = _snapshot(d, pid)
    key = (pid, snap[0], snap[1], tuple(round(v) for v in snap[2]))
    with _lock:
        i = _by_key.get(key)
        if i is None or i not in _ids:
            i = f"e{next(_id_counter)}"
            _by_key[key] = i
        tables = (_ids[i]["tables"] if i in _ids else set()) | {table if table is not None else (_tables[-1] if _tables else 0)}
        _ids[i] = {"el": el, "pid": pid, "key": key, "snap": snap, "tables": tables}
    return i


def caret_text(text: str, caret: int | None, n: int = 120) -> str:
    """A long text as the model reads it: what leads up to the caret (in a terminal its prompt and the newest output,
    in a document the line being written), blank lines dropped; its start when the caret is unknown."""
    if caret is None:
        return text[:80]
    t = "\n".join(line for line in text[:caret + 40].split("\n") if line.strip())
    return t if len(t) <= n else "..." + t[-n:]


class _Node(NamedTuple):
    """One element still to be read, with what its ancestors already say about it."""
    el: object
    ancestor: str = ""          # the nearest named ancestor
    dialog: str = ""            # the text of the dialog it sits in
    layer: str | None = None    # menu, popover, sheet or dialog it is part of
    is_root: bool = False       # it is an open layer itself (those are walked once, from the top)
    row: str = ""               # its line in an outline
    web: bool = False           # it is inside a web area: the page, not the window around it


def _table_row(node: _Node, d: dict, frame: dict, layer: str | None) -> dict | None:
    """The table row for an element, or None when nothing names it. d: its attributes."""
    role, title, label = ax.as_text(d.get("AXRole")), ax.as_text(d.get("AXTitle")), ax.as_text(d.get("AXDescription"))
    ident = ax.as_text(d.get("AXIdentifier"))
    placeholder = ax.as_text(d.get("AXPlaceholderValue"))
    help_ = ax.as_text(d.get("AXHelp"))[:ax.NAME_LIMIT]
    value = ""
    if role in ax.TEXT_ROLES or role == "AXStaticText" or not (title or label):
        raw = ax.as_text(ax.attr(node.el, "AXValue"))
        long_area = role == "AXTextArea" and len(raw) > 80
        value = caret_text(raw, (ax.selected_range(node.el) or (None,))[0]) if long_area else raw[:80]
    named = bool(title or label or ident or placeholder or value)
    if not named and not (role in ax.PRESS_ROLES and (help_ or node.ancestor)):
        return None
    e = {"role": role, "title": ax.best_name(title, label, placeholder, help_) or value, "frame": frame}
    if label and label != e["title"]:
        e["description"] = label[:ax.NAME_LIMIT]
    if value and role in ax.TEXT_ROLES:
        e["value"] = value
    if not (title or label or placeholder or help_ or ident) and node.ancestor:
        e["ancestor"] = node.ancestor
    if node.dialog:
        e["dialog"] = node.dialog
    if node.row:
        e["row"] = node.row
    if layer:
        e["layer"] = layer
    if d.get("AXEnabled") is False and d.get("AXRole") not in ax.ALWAYS_ENABLED:
        e["enabled"] = False
    return e


def _children_of(node: _Node, d: dict, layer: str | None) -> list[_Node]:
    """What is inside an element, last child first: the walk takes them from the end."""
    role, own = ax.as_text(d.get("AXRole")), ax.as_text(d.get("AXTitle")) or ax.as_text(d.get("AXDescription"))
    ancestor = "" if role == "AXWindow" else (own[:ax.NAME_LIMIT] if own else node.ancestor)
    dialog = axread.dialog_text(node.el, own) if ax.is_dialog(role, ax.as_text(d.get("AXSubrole"))) else node.dialog
    row = row_words(node.el) if role == "AXRow" else node.row
    web = node.web or role == "AXWebArea"
    return [_Node(c, ancestor, dialog, layer, False, row, web) for c in reversed(ax.children(node.el, d))]


def _out_of_sight(f: dict, clip: dict) -> bool:
    return (f["y"] > clip["y"] + clip["h"] or f["y"] + f["h"] < clip["y"]
            or f["x"] > clip["x"] + clip["w"] or f["x"] + f["w"] < clip["x"])


def _centre_in(frame: dict, f: dict) -> bool:
    return axread.contains(frame, f["x"] + f["w"] / 2, f["y"] + f["h"] / 2)


def _in_order(found: list[dict], max_items: int) -> list[dict]:
    """Open layers first, then enabled controls, disabled ones, text and images, each in reading order. Over the
    cap, the rows read last (the crowd) go first, then what sits around a web page rather than in it (a browser's
    tab strip and toolbar)."""
    def group(e):
        return (0 if e.get("layer") else 3) + ((0 if e.get("enabled", True) else 1) if e["role"] in ACTIONABLE else 2)

    ordered = sorted(found, key=lambda e: (group(e), e["frame"]["y"] // 8, e["frame"]["x"]))
    if len(ordered) > max_items:
        kept = {id(e) for e in sorted(ordered, key=lambda e: (e["_late"], not e["_web"]))[:max_items]}
        ordered = [e for e in ordered if id(e) in kept]
    return ordered


def elements(max_items: int = TABLE_LIMIT, display_frame: dict | None = None, app_pid: int | None = None,
             max_nodes: int = 4000, focused_window_only: bool = False, visible_only: bool | None = None) -> list[dict]:
    """The frontmost app's (or app_pid's) elements, as Freefall's element
    table: open menus, popovers, sheets and dialogs first, then enabled
    controls, disabled ones, then text and images, each in reading order;
    capped at max_items. Password fields and what is under them are never
    listed. display_frame {x,y,w,h}: only elements whose top-left is on it."""
    pid = app_pid or apps.front_app().get("pid")
    if not pid:
        return []
    ax.enable_web_ax(pid)
    app = ax.app_element(pid)
    windows = axread.windows_of(app)
    clip = None
    if focused_window_only:
        # Nova: only the window being worked in (plus its menus and dialogs), not every window of the app.
        fw = ax.attr(app, "AXFocusedWindow") or ax.attr(app, "AXMainWindow")
        if fw is not None:
            windows = [fw]
            if visible_only is not False:
                clip = ax.frame_of(ax.attrs(fw))
    layers = axread.open_layers(app, windows)
    stack = [_Node(w) for w in windows] + [_Node(n, layer=lay, is_root=True) for n, lay in reversed(layers)]
    found: list[dict] = []
    seen = 0
    limit = max_items * 3
    # One kind of control may fill at most half of the list while others are still unread: without this, the cells
    # of a sheet push every button of its toolbar out.
    kinds: Counter = Counter()
    crowd: list[_Node] = []
    while (stack or crowd) and seen < max_nodes and len(found) < limit:
        late = not stack
        node = (crowd if late else stack).pop()
        seen += 1
        if not node.is_root and any(A.CFEqual(node.el, n) for n, _ in layers):
            continue
        d = ax.attrs(node.el)
        role, subrole = ax.as_text(d.get("AXRole")), ax.as_text(d.get("AXSubrole"))
        if not role or ax.is_secure(role, subrole):
            continue  # and nothing under it
        if not late and kinds[role] >= max_items // 2:
            crowd.insert(0, node)
            continue
        layer = ax.layer_of(role, subrole) or node.layer
        f = ax.frame_of(d)
        if clip and f and not layer and _out_of_sight(f, clip):
            continue  # scrolled out of sight: skip it and everything inside it
        # Freefall elements.py: an element whose centre is off the frame is not listed (the user
        # cannot see it, so it is not offered); here the frame is the window, or the display.
        if role in LIST_ROLES and f and f["w"] > 1 and f["h"] > 1 and (not clip or layer or _centre_in(clip, f)) \
                and (not display_frame or _centre_in(display_frame, f)):
            e = _table_row(node, d, f, layer)
            if e:
                e["_el"], e["_d"], e["_late"], e["_web"] = node.el, d, late, node.web
                kinds[role] += 1
                found.append(e)
        if role not in ax.TEXT_ROLES:
            stack.extend(_children_of(node, d, layer))

    out = Table()
    out.truncated = len(found) > max_items or len(found) >= limit or (seen >= max_nodes and bool(stack or crowd))
    out.table = new_table()
    for e in _in_order(found, max_items):
        del e["_late"], e["_web"]
        e["id"] = register(e.pop("_el"), e.pop("_d"), pid, out.table)
        out.append(e)
    return out


def lookup(i: str):
    """The element behind an id, re-read and checked (Freefall's ElementCheck):
    same process, role, name and frame within 1 point, else stale."""
    with _lock:
        rec = _ids.get(i)
    if rec is None:
        ax.fail("unknown or expired id (read the app again)")
        return None
    d = ax.attrs(rec["el"])
    now = _snapshot(d, ax.pid_of(rec["el"]) or -1)
    then = rec["snap"]
    if not d or now[3] != then[3] or now[0] != then[0] or now[1] != then[1] or any(
        abs(a - b) > FRAME_TOLERANCE for a, b in zip(now[2], then[2])
    ):
        ax.fail("stale: the element changed or is gone")
        return None
    return rec["el"], d


def frame_of(i: str) -> dict | None:
    """Where the element behind an id is now, or None when it is gone or has no size."""
    got = lookup(i)
    f = ax.frame_of(got[1]) if got else None
    return f if f and f["w"] >= 1 and f["h"] >= 1 else None


def find(query: str, pid: int, limit: int = 8) -> list[dict]:
    """Best matches in the focused window only (whole page, including parts scrolled out of view)."""
    seen, out = set(), []
    els = elements(max_items=400, app_pid=pid, focused_window_only=True, visible_only=False, max_nodes=5000)
    for c in axmatch.rank(query, els, limit=limit * 2):
        if c["id"] not in seen:
            seen.add(c["id"])
            out.append(c)
    return out[:limit]


def format_ax(app: dict, els: list, focused: dict | None) -> str:
    """The table as the model reads it: one line per control, its id first."""
    lines = [f"App: {app.get('name')} | window: {app.get('window_title') or '-'}"]
    if focused and focused.get("role"):
        lines.append(f"Focused: {focused.get('role', '')[2:]} {focused.get('title', '')!r}"
                     + (" (password field)" if focused.get("secure") else ""))
    for e in els:
        role = e["role"][2:] if e["role"].startswith("AX") else e["role"]
        bits = [e["id"], role, repr(e.get("title", ""))[:80]]
        if e.get("value"):
            v = e["value"]
            bits.append(f"value={(v[-120:] if v.startswith('...') else v[:40])!r}")   # a terminal's text: its end
        if e.get("enabled") is False:
            bits.append("disabled")
        if e.get("row"):
            bits.append(f"(outline {e['row']})")
        if e.get("layer"):
            bits.append(f"[{e['layer']}]")      # open on top (menu, popover, sheet, dialog): prefer it to a same-named control behind
        lines.append(" ".join(bits))
    if getattr(els, "truncated", False):
        lines.append("(more not listed: the list was cut off; read with a query to find the rest)")
    return "\n".join(lines)
