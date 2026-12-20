"""An app's menu bar: what it offers, find an item by its path, press it. Menus are read without opening them."""
from __future__ import annotations

import re
import unicodedata

import ApplicationServices as A

from novakit.hands import ax
from novakit.hands import keynames


def plain_title(s: str) -> str:
    """A title without the invisible direction marks some apps put in it."""
    return "".join(c for c in s or "" if unicodedata.category(c) != "Cf").strip()


def menu_title(s: str) -> str:
    return re.sub(r"(?:\.\.\.|…)$", "", plain_title(s)).strip().lower()


def find_menu_item(pid: int, path: list[str]):
    """The menu bar item at path (["Insert", "Rows"], ["Format", "Font", "Bold"]), matched by title without case
    or a trailing ellipsis, or None. Reads the menus without opening them."""
    cur = ax.attr(ax.app_element(pid), "AXMenuBar")
    if cur is None or not path:
        return None
    el = None
    for want in path:
        w = menu_title(want)
        kids = ax.children(cur)
        el = next((k for k in kids if menu_title(ax.as_text(ax.attr(k, "AXTitle"))) == w), None)
        if el is None:
            return None
        sub = ax.children(el)                  # a bar item or submenu item holds its AXMenu
        cur = sub[0] if sub else None
        if cur is None and want is not path[-1]:
            return None
    return el


MENU_ASK = ["AXTitle", "AXEnabled", "AXMenuItemCmdChar", "AXMenuItemCmdModifiers", "AXMenuItemCmdVirtualKey", "AXChildren"]

MENU_ROWS, MENU_DEPTH = 60, 3      # of one menu (History and Bookmarks can hold thousands), and submenus deep


def menu_keys(char, modifiers, code) -> str:
    """A menu item's own shortcut as act's key step takes it ("cmd+shift+t"), or "" when it has none it can press.
    macOS says the modifiers as 1 shift, 2 option, 4 control, 8 without command."""
    key = keynames.normalize_key(char) if isinstance(char, str) and char.isprintable() and char.strip() else None
    if key is None and isinstance(code, int) and code > 0:
        key = next((k for k, c in keynames.KEY_CODES.items() if c == code and k not in keynames.MODIFIERS), None)
    if key is None:
        return ""
    m = modifiers if isinstance(modifiers, int) else 0
    return "+".join([n for bit, n in ((4, "ctrl"), (2, "option"), (1, "shift")) if m & bit] + ([] if m & 8 else ["cmd"]) + [key])


def menu_commands(pid: int) -> list[dict]:
    """What an app itself says it can do: every command of its menu bar as {"path": ["File", "New Tab"], "keys": "cmd+t" or
    "", "enabled"}, read without opening a menu. The Apple menu is the same everywhere and is left out."""
    out: list[dict] = []

    def walk(menu, path, depth):
        for it in ax.children(menu)[:MENU_ROWS]:
            err, v = A.AXUIElementCopyMultipleAttributeValues(it, MENU_ASK, 0, None)
            if err or not v or not isinstance(v[0], str) or not plain_title(v[0]):
                continue                                     # a separator
            here = path + [plain_title(v[0])]
            sub = ax.children(it) if v[5] is not None and not isinstance(v[5], (str, int)) else []
            if sub and depth < MENU_DEPTH:
                walk(sub[0], here, depth + 1)
            elif not sub:
                out.append({"path": here, "keys": menu_keys(v[2], v[3], v[4]), "enabled": v[1] is not False and v[1] != 0})

    bar = ax.attr(ax.app_element(pid), "AXMenuBar")
    for top in ax.children(bar)[1:] if bar is not None else []:
        kids = ax.children(top)
        if kids:
            walk(kids[0], [ax.as_text(ax.attr(top, "AXTitle"))], 1)
    return out


def menu_item_info(el) -> dict:
    return {"role": ax.as_text(ax.attr(el, "AXRole")), "title": ax.as_text(ax.attr(el, "AXTitle")),
            "enabled": ax.attr(el, "AXEnabled") is not False}


def press_menu_item(el) -> bool:
    return ax.perform(el, "AXPress")
