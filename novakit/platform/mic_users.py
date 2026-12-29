"""Which apps are recording from a microphone right now (macOS 14+ Core Audio process objects), read without
opening any audio device and without a permission prompt. The same signal as the orange dot in the menu bar.

    recording()  ->  [{"pid": 77915, "app": "Microsoft Teams", "plays": True, "system": False}, ...]
    playing()    ->  {"Microsoft Teams", "Music"}          the apps that play sound now

"app" is the outermost .app bundle the process lives in, so helpers ("Microsoft Teams ModuleHost",
"Google Chrome Helper") count as their app; a process outside any bundle keeps its own name (corespeechd).
"""
from __future__ import annotations

import ctypes
import ctypes.util
import os
import re

_CA = None
_LIBPROC = None


class _Addr(ctypes.Structure):
    _fields_ = [("sel", ctypes.c_uint32), ("scope", ctypes.c_uint32), ("elem", ctypes.c_uint32)]


def _cc(s: str) -> int:
    return int.from_bytes(s.encode(), "big")


def _lib():
    global _CA, _LIBPROC
    if _CA is None:
        _CA = ctypes.CDLL(ctypes.util.find_library("CoreAudio"))
        _LIBPROC = ctypes.CDLL(ctypes.util.find_library("proc") or "/usr/lib/libproc.dylib")
    return _CA, _LIBPROC


def _u32(ca, obj: int, sel: str, ctype=ctypes.c_uint32):
    v, size = ctype(), ctypes.c_uint32(ctypes.sizeof(ctype))
    a = _Addr(_cc(sel), _cc("glob"), 0)
    return v.value if ca.AudioObjectGetPropertyData(obj, ctypes.byref(a), 0, None, ctypes.byref(size),
                                                    ctypes.byref(v)) == 0 else None


def app_of_path(path: str) -> str:
    """The outermost .app name in a process path, else the file name."""
    m = re.search(r"/([^/]+)\.app/", path or "")
    return m.group(1) if m else os.path.basename(path or "")


def _path(libproc, pid: int) -> str:
    buf = ctypes.create_string_buffer(4096)
    n = libproc.proc_pidpath(ctypes.c_int(pid), buf, ctypes.c_uint32(4096))
    return buf.value.decode(errors="replace") if n > 0 else ""


def elsewhere(own=(), ignore=()) -> str:
    """The app the user may be talking to instead of Nova: one that records from a microphone now and is neither Nova
    (own: its process ids) nor one to ignore (small letters) nor a part of macOS itself, which listens for "Siri" all
    day. "" when there is none."""
    return next((u["app"] for u in recording()
                 if u["pid"] not in own and not u["system"] and u["app"].lower() not in ignore), "")


def _processes() -> list[dict]:
    """Every process that records or plays sound now: {"pid", "app", "path", "records", "plays"}. [] when it cannot be
    read (older macOS, any error)."""
    try:
        ca, libproc = _lib()
        a, size = _Addr(_cc("prs#"), _cc("glob"), 0), ctypes.c_uint32(0)
        if ca.AudioObjectGetPropertyDataSize(1, ctypes.byref(a), 0, None, ctypes.byref(size)) != 0:
            return []
        ids = (ctypes.c_uint32 * (size.value // 4))()
        if ca.AudioObjectGetPropertyData(1, ctypes.byref(a), 0, None, ctypes.byref(size), ids) != 0:
            return []
        out = []
        for obj in ids:
            records, plays = _u32(ca, obj, "piri"), _u32(ca, obj, "piro")     # kAudioProcessPropertyIsRunningInput, ...Output
            pid = _u32(ca, obj, "ppid", ctypes.c_int32) if records or plays else 0      # kAudioProcessPropertyPID
            if pid and pid > 0:
                path = _path(libproc, pid)
                out.append({"pid": int(pid), "app": app_of_path(path), "path": path,
                            "records": bool(records), "plays": bool(plays)})
        return out
    except Exception:
        return []


def recording() -> list[dict]:
    """Every process recording from a microphone now; plays: its app plays sound too, system: a part of macOS itself. []
    when it cannot be read (older macOS, any error)."""
    procs = _processes()
    playing = {p["app"] for p in procs if p["plays"]}          # often another helper of the same app
    return [{"pid": p["pid"], "app": p["app"], "plays": p["app"] in playing,
             "system": ".app/" not in p["path"] and p["path"].startswith(("/System/", "/usr/"))}
            for p in procs if p["records"]]


def playing(own=()) -> set[str]:
    """The apps that play sound now, Nova's own processes (own: their ids) left out. A call that is muted still plays
    the other people, so this tells a call that goes on from one that ended."""
    return {p["app"] for p in _processes() if p["plays"] and p["pid"] not in own}
