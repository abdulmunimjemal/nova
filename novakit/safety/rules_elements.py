"""What an element is called and described to the check: its own name, its dialog, and which fields count as fast input."""
from __future__ import annotations

import unicodedata
from novakit.safety import signals
from novakit.safety import rules_keys


# Pressing an ordinary text field only moves focus, and one plain line typed
# into it cannot send, delete or pay: Return, a send shortcut or a button
# press does that, and those are checked on their own. So those two skip the
# risk check. AXTextArea is left out (documents, terminals, code editors), and
# so is AXComboBox (a select-style combo box picks an option from one letter).
FAST_INPUT_ROLES = {"AXTextField", "AXSearchField"}


def plain_line(text: str) -> bool:
    """One line of plain text: no line break, no control character (Tab,
    Escape, backtab ...) and no format character (zero-width, bidi)."""
    return not rules_keys.has_line_break(text) and not any(unicodedata.category(ch) in ("Cc", "Cf") for ch in text)


NAME_KEYS = ("title", "description", "label", "placeholder", "value_hint", "help", "identifier")


def own_name(el: dict | None) -> str:
    """The element's visible name: title, description, label, placeholder, help, id."""
    for k in NAME_KEYS:
        v = (el or {}).get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


ANCESTOR_MAX_WORDS = 6     # "Send message" names a button; "Shapes Try ... Share Library ..." is a whole toolbar
CONTROL_MAX_WORDS = 8      # "Delete selected" names what a click does; a whole message preview is what it opens


def element_names(el: dict | None) -> list[str]:
    """Every name the element goes by, for the floor: all of its own names,
    and its nearest named ancestor when it has none of its own."""
    el = el or {}
    out = [v.strip() for k in NAME_KEYS if isinstance(v := el.get(k), str) and v.strip()]
    if not out and isinstance(a := el.get("ancestor"), str) and a.strip() and len(a.split()) <= ANCESTOR_MAX_WORDS:
        out.append(a.strip())          # an icon inside a labelled button; a long ancestor is a container's text
    return out


def element_dialog(el: dict | None) -> str:
    """The title and text of the dialog, sheet or alert the element sits in, or ""."""
    d = (el or {}).get("dialog")
    return d.strip() if isinstance(d, str) else ""


def describe(el: dict | None) -> str:
    """`AXButton "Send"`; an unnamed element by its nearest named ancestor
    (`AXButton in "Message actions"`); with the dialog it sits in. Untrusted
    app text, names capped."""
    if not el:
        return ""
    role = str(el.get("role") or "element")
    name = own_name(el)
    if name:
        out = f'{role} "{name[:80]}"'
    elif isinstance(el.get("ancestor"), str) and el["ancestor"].strip():
        out = f'{role} in "{el["ancestor"].strip()[:80]}"'
    else:
        out = role
    d = element_dialog(el)
    return out + (f' in dialog "{d[:200]}"' if d else "")


def fast_field(el: dict | None) -> bool:
    """An ordinary named text field the fast path may act on: a plain text or search field that is no secret field by
    its own structure (signals.holds_secret) and does not sit in a dialog. Its name is never read."""
    if not isinstance(el, dict):
        return False
    role = str(el.get("role") or "")
    if role not in FAST_INPUT_ROLES or signals.holds_secret(el):
        return False
    return bool(own_name(el)) and not element_dialog(el)    # unnamed, or in a dialog: the screen decides
