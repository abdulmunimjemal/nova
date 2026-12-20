"""Safe open targets: which links (open_link, link_error) and paths (open_path_ok) Nova may open.

Ported from Freefall (MIT license: the notice is in novakit/safety/rules.py).
"""

from __future__ import annotations

import os
import re
from urllib.parse import unquote, urlsplit

# ---- Safe open targets (Freefall open_links.py, FreefallCore OpenTarget.swift) ----

_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
# Never infer a web address from an absolute path or an application suffix.
_DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", re.I | re.ASCII)
LINK_REFUSED = "that kind of link is not opened: use an http or https address or a mailto draft"
LINK_INVALID = "that address is not valid: check it and encode spaces as %20"
# App links Nova keeps opening (Nova: Freefall allows only http, https and
# mailto; Nova also opens System Settings panes and these app pages). Each
# only shows a page or starts a call or draft in its app; none runs a file,
# a script or a shortcut.
APP_SCHEMES = {
    "x-apple.systempreferences", "slack", "zoommtg", "zoomus", "msteams", "spotify", "music", "itms-apps",
    "macappstore", "maps", "facetime", "facetime-audio", "tel", "sms", "imessage", "whatsapp", "notion",
    "linear", "figma", "calshow", "x-apple-reminderkit", "message", "news", "podcasts", "ibooks", "things",
    "obsidian", "discord", "tg", "signal",
}
WEB_SCHEMES = {"http", "https", "mailto"}
MAX_LINK_CHARS = 2000


def link_error(url: str, app_schemes: bool = True) -> str | None:
    """None for a link that may be opened, else why not. Plain names (no
    scheme) are not links and get None."""
    name = url.strip()
    if not _SCHEME.match(name):
        return None
    scheme = name.partition(":")[0].lower()
    if scheme not in WEB_SCHEMES and not (app_schemes and scheme in APP_SCHEMES):
        return LINK_REFUSED
    if len(name) > MAX_LINK_CHARS or re.search(r'[\s\\"<>]|%(?![0-9a-fA-F]{2})', name) or \
            not unquote(name).isprintable():
        return LINK_INVALID
    try:
        u = urlsplit(name)
        if scheme == "mailto":
            # Only ordinary draft fields. Never arbitrary mail-client options.
            if name[7:].startswith("//") or "#" in name or not re.fullmatch(r"[^@/:,;?&%]+@[\w.-]+", u.path):
                return LINK_INVALID
            if u.query and any(field.partition("=")[0].lower() not in {"subject", "body", "cc"} or "=" not in field
                               for field in u.query.split("&")):
                return LINK_INVALID
        elif scheme in ("http", "https"):
            if not u.hostname or "@" in u.netloc or "%" in u.netloc or u.port == 0 or u.netloc.endswith(":"):
                return LINK_INVALID  # no host, or a user name or password in the link
        elif "@" in u.netloc:
            return LINK_INVALID
    except ValueError:
        return LINK_INVALID
    return None


def open_link(url: str, app_schemes: bool = True) -> tuple[str | None, str | None]:
    """(the link to open, None) or (None, why not). A bare domain (x.com,
    example.co.uk/path) gets https://; a link with a scheme keeps it
    (x-apple.systempreferences:com.apple.preference.security stays as is)."""
    name = str(url or "").strip()
    if not name:
        return None, LINK_INVALID
    host = re.split(r"[/#?]", name, maxsplit=1)[0]
    domain, _, port = host.partition(":")
    local = domain.lower().startswith(("com.", "org.", "net.", "io.")) and domain.count(".") >= 2
    local |= domain.lower().endswith((".app", ".exe", ".txt", ".md", ".pdf", ".docx", ".xlsx"))
    if not local and _DOMAIN.fullmatch(domain) and (not port or port.isdecimal()):
        name = "https://" + name
    elif re.fullmatch(r"localhost|127(?:\.\d{1,3}){3}|\[::1\]", domain, re.I) and (not port or port.isdecimal()):
        name = "http://" + name           # Nova: a local dev server (localhost:3000) has no TLS
    elif not _SCHEME.match(name):
        return None, LINK_INVALID
    why = link_error(name, app_schemes)
    return (None, why) if why else (name, None)


APP_DIRS = ("/Applications", "/Applications/Utilities", "/System/Applications", "/System/Applications/Utilities",
            "/System/Library/CoreServices", "/System/Library/CoreServices/Applications",
            os.path.expanduser("~/Applications"))
# Documents Nova may open by path (Nova: Freefall opens only apps and
# folders; Nova's Spotlight also opens ordinary documents, never programs,
# scripts, installers or disk images).
DOC_EXTS = {
    ".pdf", ".txt", ".md", ".rtf", ".csv", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".pages", ".numbers",
    ".key", ".png", ".jpg", ".jpeg", ".gif", ".heic", ".webp", ".tiff", ".svg", ".mp3", ".m4a", ".wav", ".mp4",
    ".mov", ".m4v", ".epub", ".json", ".html", ".odt", ".ods",
}
SETTINGS_EXTS = (".appex", ".prefPane")


def open_path_ok(path: str, kind: str = "", isdir=os.path.isdir, access=os.access) -> str | None:
    """None when the path may be opened, else why not: an app in the usual
    application folders, a plain folder (not a package), a System Settings
    pane, or an ordinary document. Never a program, script, installer or
    package anywhere else."""
    p = os.path.normpath(os.path.abspath(os.path.expanduser(str(path or ""))))
    if not p or "\0" in p:
        return "no such place"
    low = p.lower()
    if low.endswith(".app"):
        if os.path.dirname(p) in APP_DIRS:
            return None
        return "only apps from the Applications folders are opened"
    if low.endswith(tuple(e.lower() for e in SETTINGS_EXTS)):
        return None if p.startswith(("/System/Library/", "/Library/")) else "that settings pane is not a system one"
    if isdir(p):
        if os.path.splitext(p)[1]:
            return "that is a package, not a plain folder"
        return None
    ext = os.path.splitext(low)[1]
    if ext in DOC_EXTS and not access(p, os.X_OK):
        return None
    return "files that are not ordinary documents (programs, scripts, installers) are not opened"
