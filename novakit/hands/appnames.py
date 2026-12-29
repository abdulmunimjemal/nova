"""Apps by the names they publish, in every language.

Ported from Freefall's FreefallClient/ApplicationNames.swift (MIT, github.com/walidboulanouar/freefall):
exact names only, no substring or front-app fallback.

- identity: the bundle's file name (with or without .app), its bundle id, or CFBundleDisplayName /
  CFBundleName in its own Info.plist;
- localized: only a translated CFBundleDisplayName / CFBundleName from one of its
  InfoPlist.strings (so "System Settings" finds Systemeinstellungen, and "Rechner" finds Calculator).

A localized name never wins over another app's identity, and two matches at the deciding level
resolve to nothing (installed()).
"""
from __future__ import annotations

import os
import threading
import unicodedata

KEYS = ("CFBundleDisplayName", "CFBundleName")


def plain(v) -> str:
    """A name without invisible format marks: direction marks ("\u200eWhatsApp"), soft hyphens (German names
    carry them), zero-width characters."""
    return "".join(c for c in str(v or "") if unicodedata.category(c) != "Cf").strip()


def _clean(v) -> str:
    """plain(), lowercased, with single spaces."""
    return " ".join(plain(v).lower().split())


_cache: dict[tuple, tuple] = {}
_lock = threading.Lock()


def app_directories(home: str | None = None) -> list[str]:
    home = home or os.path.expanduser("~")
    return ["/Applications", "/Applications/Utilities", "/System/Applications", "/System/Applications/Utilities",
            home + "/Applications"]


def _names(path: str) -> tuple[set[str], set[str]]:
    """(identity names, translated names) of an .app, lowercased; cached by path and mtime."""
    try:
        mtime = os.stat(path).st_mtime
    except OSError:
        return set(), set()
    with _lock:
        hit = _cache.get((path, mtime))
    if hit is not None:
        return hit
    ident = {os.path.basename(path).lower(), os.path.basename(path).lower().removesuffix(".app")}
    local: set[str] = set()
    try:
        from Foundation import NSBundle
        b = NSBundle.bundleWithPath_(path)
    except Exception:
        b = None
    if b is not None:
        if b.bundleIdentifier():
            ident.add(str(b.bundleIdentifier()).lower())
        info = b.infoDictionary() or {}
        for k in KEYS:
            v = info.get(k)
            if v:
                ident.add(_clean(v))
        modern = hasattr(b, "localizedStringForKey_value_table_localizations_")
        for tag in list(b.localizations() or []):
            try:
                if modern and tag != "Base":          # macOS 15.4+: reads .strings and .loctable alike
                    for k in KEYS:
                        v = b.localizedStringForKey_value_table_localizations_(k, None, "InfoPlist", [tag])
                        if v and str(v) != k:
                            local.add(_clean(v))
                    continue
                url = b.URLForResource_withExtension_(tag, "lproj")
                lb = NSBundle.bundleWithURL_(url) if url is not None else None
                if lb is None:
                    continue
                for k in KEYS:
                    v = lb.localizedStringForKey_value_table_(k, None, "InfoPlist")
                    if v and str(v) != k:
                        local.add(_clean(v))
            except Exception:
                continue
    out = (ident, local - ident)
    with _lock:
        _cache[(path, mtime)] = out
    return out


def match(query: str, path: str) -> str | None:
    """"identity", "localized" or None: how query names the app at path (case ignored)."""
    q = _clean(query)
    if not q:
        return None
    ident, local = _names(path)
    if q in ident:
        return "identity"
    if q in local:
        return "localized"
    return None


def installed(name: str, directories: list[str] | None = None) -> str | None:
    """The one installed .app called `name` (identity first, then a translated name), or None when
    there is none or more than one at the deciding level."""
    q = str(name or "").strip()
    if not q or "/" in q or q.startswith("~"):
        return None
    identity, localized = [], []
    for d in directories or app_directories():
        try:
            entries = os.listdir(d)
        except OSError:
            continue
        for e in entries:
            if not e.lower().endswith(".app"):
                continue
            p = os.path.join(d, e)
            m = match(q, p)
            if m == "identity":
                identity.append(p)
            elif m == "localized":
                localized.append(p)
    hits = identity or localized
    return hits[0] if len(hits) == 1 else None


def display_name(path: str) -> str:
    """The name macOS shows for the app at path (localized for the user's language)."""
    try:
        from AppKit import NSFileManager
        return str(NSFileManager.defaultManager().displayNameAtPath_(path)).removesuffix(".app")
    except Exception:
        return os.path.basename(path).removesuffix(".app")
