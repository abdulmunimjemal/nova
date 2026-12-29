"""What an element says it is: the focused one, the one under a point, and the text of a whole window.

Ported from Freefall (MIT; the notice is in ax.py). Reading only: nothing here gets an id or changes an app.
"""
from __future__ import annotations

import ApplicationServices as A

from novakit.hands import apps
from novakit.hands import ax
from novakit.safety import appkind

CONTAINERS = {"AXApplication", "AXWindow", "AXGroup", "AXScrollArea", "AXSplitGroup", "AXLayoutArea"}
DIALOG_LIMIT = 200
TAIL_MAX_CHARS = 200_000     # a text area bigger than this is not read for its last line


def focused_element(pid: int | None = None) -> dict:
    """The focused element of `pid` (default: the frontmost app): role,
    subrole, title (its name, else the nearest named ancestor's), secure. Never its value: for a text area only
    whether its last line ends in a shell prompt (at_prompt), worked out here and the text dropped."""
    pid = pid or apps.front_app().get("pid")
    if not pid:
        return {}
    f = ax.attr(ax.app_element(pid), "AXFocusedUIElement")
    if f is None:
        return {}
    d = ax.attrs(f)
    role, subrole = ax.as_text(d.get("AXRole")), ax.as_text(d.get("AXSubrole"))
    title = ax.best_name(ax.as_text(d.get("AXTitle")), ax.as_text(d.get("AXDescription")), ax.as_text(d.get("AXPlaceholderValue")), ax.as_text(d.get("AXHelp")))
    p, depth = ax.attr(f, "AXParent"), 0
    while not title and p is not None and depth < 12:
        depth += 1
        pr = ax.as_text(ax.attr(p, "AXRole"))
        if pr == "AXApplication":
            break
        own = ax.as_text(ax.attr(p, "AXTitle")) or ax.as_text(ax.attr(p, "AXDescription"))
        if pr != "AXWindow" and own:
            title = own[:ax.NAME_LIMIT]
        p = ax.attr(p, "AXParent")
    out = {"role": role, "subrole": subrole, "title": title, "secure": ax.is_secure(role, subrole), "pid": pid}
    if role == "AXTextArea" and not out["secure"]:
        shell = _shell_prompt(f)
        if shell is not None:
            out["at_prompt"] = shell
    return out


def _shell_prompt(el) -> bool | None:
    """Whether the text area's last line ends in a shell prompt; None when it cannot be told (no text, too big)."""
    try:
        n = ax.attr(el, "AXNumberOfCharacters")
        if n is not None and int(n) > TAIL_MAX_CHARS:
            return None
        v = ax.as_text(ax.attr(el, "AXValue"))
        return appkind.at_prompt(v[-400:]) if v.strip() else None
    except Exception:
        return None


def dialog_text(el, title: str, max_nodes: int = 80) -> str:
    texts, stack, seen = [], list(reversed(ax.children(el))), 0
    while stack and seen < max_nodes:
        n = stack.pop()
        seen += 1
        d = ax.attrs(n)
        role, subrole = ax.as_text(d.get("AXRole")), ax.as_text(d.get("AXSubrole"))
        if ax.is_secure(role, subrole):
            continue
        if role == "AXStaticText":
            v = ax.as_text(ax.attr(n, "AXValue"))
            if v:
                texts.append(v)
        stack.extend(reversed(ax.children(n, d)))
    parts, out = [" ".join(t.split()) for t in [title] + texts], []
    for p in parts:
        if p and p not in out:
            out.append(p)
    return " ".join(out)[:DIALOG_LIMIT]


def text_at(x: float, y: float) -> str:
    """The text shown at a global point: the words of the text there, or all the text inside the element there. ""
    when nothing readable (or a password field) is there."""
    h = hit(x, y)
    if h is None:
        return ""
    d = ax.attrs(h)
    role = ax.as_text(d.get("AXRole"))
    if ax.is_secure(role, ax.as_text(d.get("AXSubrole"))):
        return ""
    if role == "AXStaticText":
        return " ".join(ax.as_text(ax.attr(h, "AXValue")).split())[:DIALOG_LIMIT]
    return dialog_text(h, ax.as_text(d.get("AXTitle")))


def contains(f: dict | None, x: float, y: float) -> bool:
    return bool(f) and f["x"] <= x < f["x"] + f["w"] and f["y"] <= y < f["y"] + f["h"]


def hit(x: float, y: float, pid: int | None = None):
    """AXNode.elementOrDeepest: the hit test, refined by walking down when it
    lands on a container or a point it does not hold."""
    root = ax.app_element(pid) if pid else A.AXUIElementCreateSystemWide()
    try:
        err, h = A.AXUIElementCopyElementAtPosition(root, float(x), float(y), None)
    except Exception:
        err, h = -1, None
    if err != 0:
        h = None
    if h is not None:
        d = ax.attrs(h)
        role = ax.as_text(d.get("AXRole"))
        if role != "AXApplication" and not contains(ax.frame_of(d), x, y):
            h = None
        elif role not in CONTAINERS:
            return h
    hp = ax.pid_of(h) if h is not None else pid
    if hp is None:
        return h
    roots = windows_of(ax.app_element(hp)) if h is None or ax.as_text(ax.attr(h, "AXRole")) == "AXApplication" else [h]
    best, best_area, seen = None, None, 0
    stack = [r for r in roots if contains(ax.frame_of(ax.attrs(r)), x, y)]
    while stack and seen < 3000:
        n = stack.pop()
        seen += 1
        d = ax.attrs(n)
        f = ax.frame_of(d)
        if not contains(f, x, y):
            continue
        if ax.is_secure(ax.as_text(d.get("AXRole")), ax.as_text(d.get("AXSubrole"))):
            best = n  # report the field, never walk under it
            break
        area = f["w"] * f["h"]
        if best_area is None or area <= best_area:
            best, best_area = n, area
        stack.extend(ax.children(n, d))
    return best or h


def describe(el) -> dict:
    d = ax.attrs(el)
    role, subrole = ax.as_text(d.get("AXRole")), ax.as_text(d.get("AXSubrole"))
    out = {
        "role": role,
        "subrole": subrole,
        "title": ax.best_name(ax.as_text(d.get("AXTitle")), "", ax.as_text(d.get("AXPlaceholderValue")), ax.as_text(d.get("AXHelp"))),
        "description": ax.as_text(d.get("AXDescription"))[:ax.NAME_LIMIT],
        "pid": ax.pid_of(el),
    }
    if d.get("AXEnabled") is False and role not in ax.ALWAYS_ENABLED:
        out["enabled"] = False
    if ax.is_secure(role, subrole):
        out["secure"] = True
    p, depth, ancestor = ax.attr(el, "AXParent"), 0, ""
    while p is not None and depth < 16:
        depth += 1
        pd = ax.attrs(p)
        pr, ps = ax.as_text(pd.get("AXRole")), ax.as_text(pd.get("AXSubrole"))
        own = ax.as_text(pd.get("AXTitle")) or ax.as_text(pd.get("AXDescription"))
        if not ancestor and pr != "AXWindow" and own:
            ancestor = own[:ax.NAME_LIMIT]
        if ax.is_dialog(pr, ps):
            out["dialog"] = dialog_text(p, own)
            break
        if pr in ("AXWindow", "AXApplication"):
            break
        p = ax.attr(p, "AXParent")
    if not out["title"] and not out["description"] and ancestor:
        out["ancestor"] = ancestor
    return out


def element_at(x: float, y: float) -> dict:
    """The element under a global point, in whatever app is there: role,
    subrole, title, description, pid, and the dialog text around it."""
    h = hit(x, y)
    return describe(h) if h is not None else {}


def windows_of(app) -> list:
    """AXNode.allWindows: AXWindows plus main, focused and the focused element's window."""
    out, focused = [], ax.attr(app, "AXFocusedUIElement")
    for w in list(ax.attr(app, "AXWindows") or []) + [
        ax.attr(app, "AXMainWindow"), ax.attr(app, "AXFocusedWindow"),
        ax.attr(focused, "AXWindow") if focused is not None else None,
    ]:
        if w is not None and not any(A.CFEqual(w, o) for o in out):
            out.append(w)
    return out


def open_layers(app, windows) -> list[tuple[object, str]]:
    """Open menus, popovers, sheets and dialogs (AXSearch.transientRoots)."""
    out: list[tuple[object, str]] = []

    def add(n):
        d = ax.attrs(n)
        lay = ax.layer_of(ax.as_text(d.get("AXRole")), ax.as_text(d.get("AXSubrole")))
        f = ax.frame_of(d)
        if not lay or not f or f["w"] <= 1 or f["h"] <= 1 or any(A.CFEqual(n, o) for o, _ in out):
            return
        out.append((n, lay))

    for c in ax.children(app):
        add(c)
    for w in windows:
        add(w)
        for c in ax.children(w):
            add(c)
    bar = ax.attr(app, "AXMenuBar")
    for item in ax.children(bar) if bar is not None else []:
        if ax.attr(item, "AXSelected") is True:
            for c in ax.children(item):
                add(c)
    p = ax.attr(app, "AXFocusedUIElement")
    for _ in range(16):
        if p is None:
            break
        d = ax.attrs(p)
        role = ax.as_text(d.get("AXRole"))
        if ax.layer_of(role, ax.as_text(d.get("AXSubrole"))):
            add(p)
            break
        if role in ("AXApplication", "AXWindow"):
            break
        p = ax.attr(p, "AXParent")
    return out


def words_of(el) -> str:
    """What one element says now: role, names, and the value of a switch. "" when it is gone or a password field."""
    d = ax.attrs(el)
    role = ax.as_text(d.get("AXRole"))
    if not role or ax.is_secure(role, ax.as_text(d.get("AXSubrole"))):
        return ""
    words = [ax.as_text(d.get("AXTitle")), ax.as_text(d.get("AXDescription")), ax.as_text(d.get("AXHelp"))[:ax.NAME_LIMIT]]
    if role in ("AXCheckBox", "AXRadioButton", "AXStaticText") or not any(words):
        words.append(ax.as_text(ax.attr(el, "AXValue"))[:200])
    if ax.attr(el, "AXSelected") is True:
        words.append("selected")
    said = list(dict.fromkeys(w.strip() for w in words if w.strip()))
    return f"{role[2:]} {', '.join(said)}" if said else ""


def outline(pid: int, title: str | None = None, max_nodes: int = 1500) -> list[tuple[object, int, str]]:
    """The text tree of an app's windows (one window, by title), in reading order: (element, depth, its words).
    Read only: nothing is registered for clicking."""
    ax.enable_web_ax(pid)
    windows = [w for w in windows_of(ax.app_element(pid)) if title is None or ax.as_text(ax.attr(w, "AXTitle")) == title]
    stack, out, seen = [(w, 0) for w in reversed(windows)], [], 0
    while stack and seen < max_nodes:
        el, depth = stack.pop()
        seen += 1
        role = ax.as_text(ax.attr(el, "AXRole"))
        if ax.is_secure(role, ax.as_text(ax.attr(el, "AXSubrole"))):
            continue
        if words := words_of(el):
            out.append((el, depth, words))
        if role not in ax.TEXT_ROLES:
            stack += [(c, depth + 1) for c in reversed(ax.children(el))]
    return out


def chain_at(x: float, y: float, depth: int = 3) -> list[str]:
    """The element under a point and its nearest named ancestors, as short labels (Freefall's AX
    chain for inspect: "button 'Send' < group 'Composer'")."""
    h = hit(x, y)
    out, n = [], h
    while n is not None and len(out) < depth:
        d = ax.attrs(n)
        role = ax.as_text(d.get("AXRole"))
        if role in ("AXApplication",):
            break
        if ax.is_secure(role, ax.as_text(d.get("AXSubrole"))):
            out.append("password field")
        else:
            name = ax.best_name(ax.as_text(d.get("AXTitle")), ax.as_text(d.get("AXDescription")), ax.as_text(d.get("AXPlaceholderValue")),
                         ax.as_text(d.get("AXHelp")))
            r = role[2:].lower() if role.startswith("AX") else role.lower()
            if name or not out:
                out.append(f"{r} {name[:60]!r}" if name else r)
        n = ax.attr(n, "AXParent")
    return out
