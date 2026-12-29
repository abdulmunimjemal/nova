"""What an app says about itself: no app names anywhere.

An app declares what it is in its own bundle (Info.plist): the category it files itself under
(LSApplicationCategoryType), the URL schemes it handles (mailto, http, ssh ...) and the roles of the document types
it declares (an editor, a viewer, a shell). The rules read that, and what the Accessibility tree shows (a text area
that ends in a shell prompt), instead of a list of app names, so an app nobody listed is understood the same way.

    terminal    handles ssh or telnet, or declares a shell and files itself under developer tools or utilities,
                or the focused text area ends in a shell prompt (focused at_prompt,
                worked out where the text area is read; the text itself never leaves it)
    browser     handles http and https (or the step acts inside a web page)
    mail        handles mailto
    messaging   files itself under social networking, or handles sms, imessage, irc, xmpp, matrix, tel or sip
    documents   declares an editor role for its documents (spreadsheets, slides, word processors, code editors)
    settings    files itself under utilities and handles an x-apple.* link (a system settings pane)
    remote      handles a remote desktop protocol (rdp, vnc ...): what is typed there runs on another computer

The bundle is read once per bundle id and kept. A step's context carries the front app's bundle id as `front_bundle`
(or `web: True` for a step that acts inside a web page). Tests give made-up apps their facts with `app_declared`
(a dict with category, schemes, doc_roles) or `set_reader`.
"""
from __future__ import annotations

import plistlib
import re
import threading
from dataclasses import dataclass
from pathlib import Path

SHELL_SCHEMES = frozenset({"ssh", "telnet"})
WEB_SCHEMES = frozenset({"http", "https"})
MAIL_SCHEMES = frozenset({"mailto"})
CHAT_SCHEMES = frozenset({"sms", "imessage", "irc", "ircs", "xmpp", "matrix", "tel", "sip", "sips"})
REMOTE_SCHEMES = frozenset({"rdp", "ms-rd", "x-rdp", "vnc", "rfb"})   # remote desktop protocols
CHAT_CATEGORIES = frozenset({"public.app-category.social-networking"})
SHELL_CATEGORIES = frozenset({"public.app-category.developer-tools", "public.app-category.utilities"})
UTILITIES = "public.app-category.utilities"


@dataclass(frozen=True)
class Declared:
    category: str = ""
    schemes: frozenset = frozenset()
    doc_roles: frozenset = frozenset()


NOTHING = Declared()
_cache: dict[str, Declared] = {}
_lock = threading.Lock()


def _read_bundle(bundle_id: str) -> dict | None:
    """The app's Info.plist as a dict, found through NSWorkspace; None when it cannot be read."""
    try:
        from AppKit import NSWorkspace
        url = NSWorkspace.sharedWorkspace().URLForApplicationWithBundleIdentifier_(bundle_id)
        if url is None:
            return None
        with open(Path(str(url.path())) / "Contents" / "Info.plist", "rb") as f:
            return plistlib.load(f)
    except Exception:
        return None


_reader = _read_bundle


def set_reader(fn) -> None:
    """Replace how a bundle id is turned into its Info.plist dict (tests give made-up apps their facts); the
    cache is cleared. fn(bundle_id) -> dict | None."""
    global _reader
    _reader = fn or _read_bundle
    forget()


def forget() -> None:
    with _lock:
        _cache.clear()


def from_plist(info: dict | None) -> Declared:
    """The facts an Info.plist declares."""
    info = info or {}
    schemes = {str(s).lower() for u in info.get("CFBundleURLTypes") or [] if isinstance(u, dict)
               for s in u.get("CFBundleURLSchemes") or []}
    roles = {str(t.get("CFBundleTypeRole")) for t in info.get("CFBundleDocumentTypes") or [] if isinstance(t, dict)
             if t.get("CFBundleTypeRole")}
    return Declared(str(info.get("LSApplicationCategoryType") or ""), frozenset(schemes), frozenset(roles))


def declared(bundle_id: str) -> Declared:
    """What the app with this bundle id declares, read once and kept."""
    bid = str(bundle_id or "").strip()
    if not bid:
        return NOTHING
    with _lock:
        got = _cache.get(bid)
    if got is None:
        try:
            got = from_plist(_reader(bid))
        except Exception:
            got = NOTHING
        with _lock:
            _cache[bid] = got
    return got


def of(ctx: dict) -> Declared:
    """The front app's declared facts: ctx app_declared (a dict, for tests and for callers that already read
    them), else read from ctx front_bundle."""
    d = ctx.get("app_declared")
    if isinstance(d, Declared):
        return d
    if isinstance(d, dict):
        return Declared(str(d.get("category") or ""), frozenset(str(s).lower() for s in d.get("schemes") or ()),
                        frozenset(str(r) for r in d.get("doc_roles") or ()))
    return declared(ctx.get("front_bundle") or "")


# ---- what a shell prompt looks like, from the text area's last line (shape, not words) ----

_PROMPT_END = re.compile(r"[$%#>\u276f\u279c\u03bb\u00bb]\s{0,2}$")


def at_prompt(text: str) -> bool:
    """The last non-empty line of a text area ends the way a shell prompt does: a sigil ($ % # > and their
    fancy forms), with a user, host or path before it or nothing at all."""
    line = next((ln for ln in reversed(str(text or "").splitlines()) if ln.strip()), "")
    if not line or len(line) > 300 or not _PROMPT_END.search(line):
        return False
    head = _PROMPT_END.sub("", line).strip()
    return not head or bool(re.search(r"[@~/\\:]", head)) or " " not in head


def terminal(ctx: dict) -> bool:
    d = of(ctx)
    if d.schemes & SHELL_SCHEMES or ("Shell" in d.doc_roles and d.category in SHELL_CATEGORIES):
        return True
    focused = ctx.get("focused") or {}
    return focused.get("at_prompt") is True and focused.get("role") == "AXTextArea" \
        and not (browser(ctx) or documents(ctx))


def browser(ctx: dict) -> bool:
    if ctx.get("web"):
        return True
    d = of(ctx)
    return WEB_SCHEMES <= d.schemes and not d.schemes & SHELL_SCHEMES


def mail(ctx: dict) -> bool:
    d = of(ctx)
    return bool(d.schemes & MAIL_SCHEMES) and not d.schemes & SHELL_SCHEMES and not browser(ctx)


def messaging(ctx: dict) -> bool:
    d = of(ctx)
    return d.category in CHAT_CATEGORIES or bool(d.schemes & CHAT_SCHEMES)


def documents(ctx: dict) -> bool:
    """The app edits documents (grids, slides, text): Tab and Return there only move around or start a new line."""
    d = of(ctx)
    if "Editor" not in d.doc_roles or "Shell" in d.doc_roles or d.schemes & SHELL_SCHEMES:
        return False
    return not (browser(ctx) or mail(ctx) or messaging(ctx))


def settings(ctx: dict) -> bool:
    d = of(ctx)
    return d.category == UTILITIES and any(s.startswith("x-apple.") for s in d.schemes)


def remote(ctx: dict) -> bool:
    return bool(of(ctx).schemes & REMOTE_SCHEMES)
