"""Benches run inside their own Nova: import this module before any other Nova module.

Every Nova folder (paths.DATA, LOG_DIR, CONFIG_DIR, KEY_DIR, NOVA_DATA_DIR) points into a fresh temp folder; module
paths and constructor defaults built from the home folder at import time are moved too (point_at, redirect_paths); a
Python audit hook records every touch of the real ~/Library/Application Support/Nova (AUDIT.hits: one is a failure);
no program that acts on the Mac starts, and no input or Accessibility action leaves the process. The API key is read
the way Nova reads it, from the Keychain, through temp settings (bench_keys): never a value, never a dialog.
The owner's memory, history, skills, settings and name stay out: a bench measures the product, not the owner.
"""
from __future__ import annotations

import atexit
import json
import os
import re
import sys
import tempfile
import threading
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REAL = {
    "data": Path.home() / "Library" / "Application Support" / "Nova",
    "logs": Path.home() / "Library" / "Logs" / "voice-assistant",
    "config": Path.home() / ".config" / "voice-assistant",
}
REAL_DATA_STR = os.path.realpath(str(REAL["data"]))


def _owner_markers() -> tuple[str, ...]:
    """The owner's name words, read from their own settings (user.name) before the audit hook starts: never in a
    prompt or a reply of a bench. Never written into the repo."""
    try:
        name = str((json.loads((REAL["data"] / "settings.json").read_text()).get("user") or {}).get("name") or "")
    except Exception:
        name = ""
    return tuple(w.lower() for w in re.findall(r"\w{3,}", name))


OWNER_MARKERS = _owner_markers()
RUN_DIR = Path(tempfile.mkdtemp(prefix="nova-bench-"))
BOOT = RUN_DIR / "boot"                                     # where import-time paths land


class Audit:
    """Every touch of the real data folder by this process (sys.addaudithook)."""
    EVENTS = {"open", "os.listdir", "os.scandir", "sqlite3.connect", "os.rename", "os.replace", "os.remove",
              "os.rmdir", "os.mkdir", "os.chmod", "os.utime", "os.truncate", "os.link", "os.symlink",
              "shutil.copyfile", "shutil.copytree", "shutil.move", "shutil.rmtree", "os.chdir"}

    def __init__(self):
        self.hits: list[tuple[str, str]] = []
        self.paused = threading.local()

    def hook(self, event, args):
        if event not in self.EVENTS or getattr(self.paused, "on", False):
            return
        for a in args[:2]:
            if isinstance(a, bytes):
                a = a.decode("utf-8", "replace")
            if isinstance(a, os.PathLike):
                a = os.fspath(a)
            if isinstance(a, str) and a:
                p = a if os.path.isabs(a) else os.path.join(os.getcwd(), a)
                if p.startswith(str(REAL["data"])) or p.startswith(REAL_DATA_STR):
                    self.hits.append((event, p))

    def pause(self, on: bool):
        self.paused.on = on


AUDIT = Audit()
sys.addaudithook(AUDIT.hook)


KEEP = os.environ.get("BENCH_KEEP") == "1"     # keep the temp Nova folder after the run


def _report() -> None:
    if AUDIT.hits:
        print("\n" + "!" * 100 + f"\nISOLATION BROKEN: this bench touched the real Nova folder {len(AUDIT.hits)} times, "
              f"e.g. {AUDIT.hits[:3]}\n" + "!" * 100, flush=True)
    else:
        print("isolation: the real Nova folder was not touched", flush=True)
    if not KEEP:
        import shutil
        shutil.rmtree(RUN_DIR, ignore_errors=True)


atexit.register(_report)
os.environ["NOVA_DATA_DIR"] = str(BOOT / "data")

from novakit.core import paths  # noqa: E402

paths.DATA = BOOT / "data"
paths.LOG_DIR = BOOT / "logs"
paths.CONFIG_DIR = BOOT / "config"
paths.KEY_DIR = BOOT / "config" / "keys"      # no key files: the key comes from the Keychain, as Nova reads it


import subprocess

_REFUSED_EXE = {"open", "osascript", "screencapture", "say", "afplay", "shortcuts", "pmset", "caffeinate"}


class _GuardedPopen(subprocess.Popen):
    """No program that acts on the Mac starts from this process. /usr/bin/security (the Keychain read of the
    API key, as Nova does it) is allowed."""

    def __init__(self, args, *a, **k):
        words = [str(x) for x in (args if isinstance(args, (list, tuple)) else str(args).split())]
        exe = words[0].rsplit("/", 1)[-1] if words else ""
        if exe in _REFUSED_EXE or "Nova.app" in " ".join(words):
            raise OSError(f"bench: refused to start {exe}")
        super().__init__(args, *a, **k)


def _no_input(*a, **k):
    raise RuntimeError("a bench never posts input")


def no_mac_actions() -> None:
    """For a bench that must not act on the Mac at all (the apps bench does, on its own test apps): no program that
    acts on it starts, and no keystroke, click or Accessibility action leaves this process."""
    import Quartz
    subprocess.Popen = _GuardedPopen
    Quartz.CGEventPost = Quartz.CGEventPostToPid = _no_input
    try:
        from novakit.hands import computer
        computer.Quartz.CGEventPost = _no_input
    except Exception:
        pass
    try:
        import ApplicationServices
        ApplicationServices.AXUIElementPerformAction = ApplicationServices.AXUIElementSetAttributeValue = _no_input
    except Exception:
        pass


def _under(p: str, root: Path) -> bool:
    return p == str(root) or p.startswith(str(root) + os.sep)


def _swap(value, data_dir: Path):
    """value moved into the temp folder when it is a path under one of the real Nova folders, else None."""
    if not isinstance(value, (str, Path)):
        return None
    s = os.fspath(value)
    temp = {"data": data_dir, "logs": data_dir.parent / "logs", "config": data_dir.parent / "config"}
    for k, root in REAL.items():
        if _under(s, root):
            new = temp[k] / os.path.relpath(s, root)
            return Path(new) if isinstance(value, Path) else str(new)
    return None


def redirect_paths(data_dir: Path) -> list[str]:
    """Module attributes and function or constructor defaults that point into a real Nova folder (paths built from the
    home folder at import time, which patching paths.DATA does not reach), moved into the temp folder. Generic: every
    loaded novakit module is scanned, so a new hard-coded path is caught too. Returns what moved."""
    moved = []
    for name, mod in list(sys.modules.items()):
        if not name.startswith("novakit") or mod is None:
            continue
        for attr, val in list(vars(mod).items()):
            new = _swap(val, data_dir)
            if new is not None:
                setattr(mod, attr, new)
                moved.append(f"{name}.{attr}")
            funcs = []
            if isinstance(val, types.FunctionType) and getattr(val, "__module__", "") == name:
                funcs.append((attr, val))
            elif isinstance(val, type) and getattr(val, "__module__", "") == name:
                funcs += [(f"{attr}.{k}", f) for k, f in vars(val).items() if isinstance(f, types.FunctionType)]
            for label, f in funcs:
                if f.__defaults__:
                    d = tuple(_swap(x, data_dir) or x for x in f.__defaults__)
                    if d != f.__defaults__:
                        f.__defaults__ = d
                        moved.append(f"{name}.{label}()")
                if f.__kwdefaults__:
                    kd = {k: (_swap(v, data_dir) or v) for k, v in f.__kwdefaults__.items()}
                    if kd != f.__kwdefaults__:
                        f.__kwdefaults__ = kd
                        moved.append(f"{name}.{label}(kw)")
    return moved


def point_at(data_dir: Path) -> list[str]:
    """Every Nova folder into data_dir (and its siblings logs/ and config/)."""
    data_dir.mkdir(parents=True, exist_ok=True)
    os.environ["NOVA_DATA_DIR"] = str(data_dir)
    paths.DATA = data_dir
    paths.LOG_DIR = data_dir.parent / "logs"
    paths.CONFIG_DIR = data_dir.parent / "config"
    paths.KEY_DIR = paths.CONFIG_DIR / "keys"
    return redirect_paths(data_dir)


def real_snapshot() -> dict:
    """Size and mtime of the real data folder's memory, skills, settings and database files (read with the audit
    paused: this is the bench's own check, never Nova's code)."""
    AUDIT.pause(True)
    try:
        out = {}
        root = REAL["data"]
        for rel in ("memory", "skills", "settings.json", "nova.db", "nova.db-wal", "history"):
            p = root / rel
            items = [p] if p.is_file() else (sorted(x for x in p.rglob("*") if x.is_file()) if p.is_dir() else [])
            for f in items:
                try:
                    st = f.stat()
                    out[str(f.relative_to(root))] = (st.st_size, st.st_mtime)
                except OSError:
                    pass
        return out
    finally:
        AUDIT.pause(False)


class IsolationError(SystemExit):
    pass


def fail_isolation(why: str):
    print("\n" + "!" * 100 + f"\nISOLATION BROKEN: {why}\n" + "!" * 100, flush=True)
    raise IsolationError(2)


def owner_hits(text: str) -> list[str]:
    low = (text or "").lower()
    return [m for m in OWNER_MARKERS if m in low]



def bench_settings(extra: dict | None = None) -> Path:
    """A settings file in the temp data folder: Nova's defaults plus `extra`, nothing of the owner's."""
    paths.DATA.mkdir(parents=True, exist_ok=True)
    f = paths.DATA / "settings.json"
    f.write_text(json.dumps(extra or {}))
    return f


def bench_keys():
    """Nova's KeyRing on temp settings. Nova finds its Keychain keys through its settings (keys.services) and the label
    file in its data folder, which the bench must not read. So the Keychain itself is listed (service and account names
    only, never a value) for entries holding Nova's Anthropic keys ("nova-anthropic:<label>"), and those go into the
    temp settings and label file; the keys are then read the way Nova reads them (/usr/bin/security)."""
    import subprocess
    from novakit import settings as settings_mod
    from novakit.brain.keyring import KeyRing
    from novakit.brain.providers import keys as keystore
    if not keystore.keychain_available() and os.environ.get("ANTHROPIC_API_KEY"):
        # A key given for one run (NOVA_NO_KEYCHAIN=1 plus ANTHROPIC_API_KEY): the Keychain is not read at all.
        cfg = BOOT / "keyring-settings.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps({"keys": {"keychain": False}}))
        return KeyRing(None, settings=settings_mod.Settings(cfg))
    try:
        dump = subprocess.run([keystore.SECURITY, "dump-keychain"], capture_output=True, text=True, timeout=10,
                              stdin=subprocess.DEVNULL).stdout or ""
    except Exception:
        dump = ""
    services, labels = [keystore.SERVICE], []
    for block in dump.split("keychain: ")[1:]:
        svce = re.search(r'"svce"<blob>="([^"]*)"', block)
        acct = re.search(r'"acct"<blob>="([^"]*)"', block)
        if svce and acct and acct.group(1).startswith("nova-anthropic:"):
            services.append(svce.group(1))
            labels.append(acct.group(1).split(":", 1)[1])
    lp = Path(keystore.LABELS)
    if not _under(os.path.realpath(str(lp)), Path(os.path.realpath(str(RUN_DIR)))):
        fail_isolation(f"the key label file is not in the temp folder: {lp}")
    lp.parent.mkdir(parents=True, exist_ok=True)
    lp.write_text(json.dumps({"anthropic": sorted(set(labels))}))
    cfg = BOOT / "keyring-settings.json"
    cfg.write_text(json.dumps({"keys": {"keychain": True, "services": ", ".join(dict.fromkeys(services))}}))
    return KeyRing(None, settings=settings_mod.Settings(cfg))


