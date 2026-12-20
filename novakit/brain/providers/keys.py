"""API keys for every model provider: macOS Keychain first, then the environment, then key files.

Ported from Freefall (config.py DEFAULT_KEY_ENVS, BrainLaunch.swift keyAccount, KeychainWrite.swift):
each key is a generic password in the login Keychain, service "Nova", account = the provider's env var
name (OPENAI_API_KEY, ...). Values are never printed, logged or put on a command line: writes go to
`security -i` on stdin, reads come back on a pipe.

Fallbacks, in order: Keychain, environment variable, a key file in ~/.config/voice-assistant/keys/
named after the vendor or env var (the old layout), and for Anthropic the first sk-ant- file (the
original KeyRing layout). ~/.config/nova/<vendor>.env files (KEY=value lines) are read last.
"""
from __future__ import annotations

import os
import re
import subprocess
import threading
from pathlib import Path
from novakit.core import paths

SERVICE = "Nova"
ENV_DIR = Path.home() / ".config" / "nova"
SECURITY = "/usr/bin/security"

# vendor -> env var names tried in order (Freefall config.py DEFAULT_KEY_ENVS). The first is the
# Keychain account name.
KEY_ENVS: dict[str, list[str]] = {
    "openai": ["OPENAI_API_KEY"],
    "anthropic": ["ANTHROPIC_API_KEY", "CLAUDE_API_KEY"],
    "gemini": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
    "openrouter": ["OPENROUTER_API_KEY"],
    "openai-compatible": ["OPENAI_COMPATIBLE_API_KEY"],
    "dexter": ["NOVA_DEXTER_KEY", "FREEFALL_DEXTER_KEY"],
}

# Shown to the user (Freefall server/dispatch.py VENDOR_NAMES).
VENDOR_NAMES = {
    "openrouter": "OpenRouter",
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "gemini": "Gemini",
    "openai-compatible": "your server",
}

# Where to get a key, plain words (BrainLaunch.swift keyHint).
KEY_HINTS = {
    "openrouter": "openrouter.ai/keys",
    "openai": "platform.openai.com/api-keys",
    "anthropic": "console.anthropic.com/settings/keys",
    "gemini": "aistudio.google.com/apikey",
}

# Key shapes, to pick a vendor for an unnamed key file during migration.
SHAPES = [
    ("anthropic", re.compile(r"^sk-ant-[A-Za-z0-9_\-]{8,}$")),
    ("openrouter", re.compile(r"^sk-or-[A-Za-z0-9_\-]{8,}$")),
    ("gemini", re.compile(r"^AIza[0-9A-Za-z_\-]{30,}$")),
    ("openai", re.compile(r"^sk-(proj-)?[A-Za-z0-9_\-]{20,}$")),
]
_SAFE = re.compile(r"^[A-Za-z0-9._~+/=\-]{8,512}$")
_lock = threading.Lock()
_cache: dict[str, str | None] = {}


# Other names for the same company's key: one Keychain item each, whatever name the caller used
# ("google" once saved to GOOGLE_API_KEY while Gemini read GEMINI_API_KEY, 16 Dec 2026).
KEY_ALIASES = {"google": "gemini", "claude": "anthropic", "codex": "chatgpt"}


def canon(vendor: str) -> str:
    v = (vendor or "").strip().lower()
    return KEY_ALIASES.get(v, v)


def account(vendor: str) -> str:
    vendor = canon(vendor)
    return (KEY_ENVS.get(vendor) or [vendor.upper().replace("-", "_") + "_API_KEY"])[0]


def keychain_available() -> bool:
    return os.path.exists(SECURITY) and os.environ.get("NOVA_NO_KEYCHAIN") != "1"


# ------------------------------------------------------------------------ Keychain
def keychain_accounts(service: str, prefix: str, run=subprocess.run) -> list[str]:
    """Account names under a Keychain service that start with `prefix`, in order. Reads names only (the
    attribute listing), never a value."""
    if not keychain_available():
        return []
    try:
        r = run([SECURITY, "dump-keychain"], capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return []
    out = []
    for block in (r.stdout or "").split("keychain: ")[1:]:
        svce = re.search(r'"svce"<blob>="([^"]*)"', block)
        acct = re.search(r'"acct"<blob>="([^"]*)"', block)
        if svce and acct and svce.group(1) == service and acct.group(1).startswith(prefix):
            out.append(acct.group(1))
    return sorted(dict.fromkeys(out))


def keychain_read(acct: str, run=subprocess.run, service: str = SERVICE) -> str | None:
    if not keychain_available():
        return None
    try:
        r = run([SECURITY, "find-generic-password", "-s", service, "-a", acct, "-w"],
                capture_output=True, text=True, timeout=5, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    v = (r.stdout or "").strip()
    return v or None


def keychain_write(acct: str, value: str, run=subprocess.run) -> bool:
    """Add or update one item. The value travels on stdin, never in argv (ps would show it)."""
    value = value.strip()
    if not keychain_available() or not _SAFE.match(value) or not re.match(r"^[A-Za-z0-9_.:\-]+$", acct):
        return False
    cmd = f'add-generic-password -U -s {SERVICE} -a {acct} -l "{SERVICE} {acct}" -w "{value}"\n'
    try:
        r = run([SECURITY, "-i"], input=cmd, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    ok = r.returncode == 0 and "error" not in (r.stderr or "").lower()
    if ok:
        _cache[acct] = value
    return ok


def keychain_delete(acct: str, run=subprocess.run) -> bool:
    if not keychain_available():
        return False
    try:
        r = run([SECURITY, "delete-generic-password", "-s", SERVICE, "-a", acct],
                capture_output=True, text=True, timeout=5, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return False
    _cache.pop(acct, None)
    return r.returncode == 0


# ------------------------------------------------------------------------ files
def _file_key(vendor: str) -> str | None:
    names = [vendor, *(KEY_ENVS.get(vendor) or [])]
    for n in names:
        p = paths.KEY_DIR / n
        if p.is_file():
            v = p.read_text().strip()
            if v:
                return v
    if vendor == "anthropic":
        for p in sorted(x for x in paths.KEY_DIR.glob("*") if x.is_file() and not x.name.startswith(".")):
            v = p.read_text().strip()
            if v.startswith("sk-ant-"):
                return v
    p = ENV_DIR / f"{'google' if vendor == 'gemini' else vendor}.env"
    if p.is_file():
        for line in p.read_text().splitlines():
            k, _, v = line.partition("=")
            if k.strip().removeprefix("export ").strip() in (KEY_ENVS.get(vendor) or []) and v.strip():
                return v.strip().strip('"').strip("'")
    return None


def _services() -> tuple[str, ...]:
    """The Keychain entries keys are read from, in order (the keys.services setting)."""
    try:
        from novakit import settings            # lazy: settings imports the providers' address check
        said = str((settings.Settings().get().get("keys") or {}).get("services") or "")
    except Exception:
        said = ""
    return tuple(dict.fromkeys([s.strip() for s in said.split(",") if s.strip()] or [SERVICE]))


def api_key(vendor: str) -> str | None:
    """The key for `vendor`, or None. Never print the result."""
    vendor = canon(vendor)
    acct = account(vendor)
    with _lock:
        if acct not in _cache:
            _cache[acct] = next((v for s in _services() if (v := keychain_read(acct, service=s))), None)
            if not _cache[acct] and vendor == "anthropic":        # saved under a label
                _cache[acct] = next((v for _n, v in anthropic_keys(services=_services())), None)
        v = _cache[acct]
    if v:
        return v
    for env in KEY_ENVS.get(vendor) or []:
        if os.environ.get(env):
            return os.environ[env]
    return _file_key(vendor)


def key_source(vendor: str) -> str | None:
    """Where the key comes from, in words (never the value)."""
    vendor = canon(vendor)
    acct = account(vendor)
    api_key(vendor)                         # looks in the Keychain once
    if _cache.get(acct):
        return "Keychain"
    for env in KEY_ENVS.get(vendor) or []:
        if os.environ.get(env):
            return env
    return "key file" if _file_key(vendor) else None


def save_key(vendor: str, value: str) -> bool:
    return keychain_write(account(vendor), value)


def forget_cache() -> None:
    with _lock:
        _cache.clear()


# ------------------------------------------------------------------------ Anthropic key ring
LABELS = paths.DATA / "keychain-labels.json"


def _labels(path: Path | None = None) -> list[str]:
    try:
        import json
        data = json.loads((path or LABELS).read_text())
        return [x for x in data.get("anthropic", []) if isinstance(x, str)]
    except (OSError, ValueError, AttributeError):
        return []


def _add_label(label: str, path: Path | None = None) -> None:
    import json
    p = path or LABELS
    have = _labels(p)
    if label in have:
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"anthropic": sorted(have + [label])}))   # labels only, never values
    os.replace(tmp, p)


def anthropic_keys(key_dir: Path | None = None, run=subprocess.run, labels_path: Path | None = None,
                   use_keychain: bool = True, services: tuple[str, ...] = (SERVICE,)) -> list[tuple[str, str]]:
    """(label, key) pairs for the KeyRing in label order: the sk-ant- key files exactly as before,
    then Keychain-only keys (a migrated file that was later removed, or one saved with `nova key`)."""
    d = key_dir or paths.KEY_DIR
    files = sorted(p for p in d.glob("*") if p.is_file() and not p.name.startswith(".")) if d.is_dir() else []
    out = [(p.name, v) for p, v in ((p, p.read_text().strip()) for p in files) if v.startswith("sk-ant-")]
    if not use_keychain or not keychain_available():
        return out
    have = {n for n, _ in out}
    for label in _labels(labels_path):
        if label in have:
            continue
        v = keychain_read(f"nova-anthropic:{label}", run=run)
        if v and v.startswith("sk-ant-"):
            out.append((label, v))
    if not out:
        v = keychain_read(account("anthropic"), run=run)
        if v:
            out.append(("keychain", v))
    # keys.services: other Keychain entries (a backup), read where they are, never copied
    seen = {v for _, v in out}
    for service in services:
        if service == SERVICE:
            continue
        for acct in keychain_accounts(service, "nova-anthropic:", run=run):
            v = keychain_read(acct, run=run, service=service)
            if v and v.startswith("sk-ant-") and v not in seen:
                seen.add(v)
                out.append((f"{service}/{acct.split(':', 1)[1]}", v))
    return out


def migrate_files(run=subprocess.run, key_dir: Path | None = None, labels_path: Path | None = None) -> list[str]:
    """Copy key files into the Keychain (the files stay, as the fallback). Returns the file names
    migrated, never values. Anthropic file keys keep their file name as the label so KeyRing order stays.
    Slack, Notion and other tokens are left alone."""
    d = key_dir or paths.KEY_DIR
    done: list[str] = []
    if not keychain_available() or not d.is_dir():
        return done
    for p in sorted(x for x in d.glob("*") if x.is_file() and not x.name.startswith(".")):
        try:
            v = p.read_text().strip()
        except OSError:
            continue
        vendor = next((name for name, rx in SHAPES if rx.match(v)), None)
        if vendor is None:
            for name, envs in KEY_ENVS.items():
                if p.name in (name, *envs):
                    vendor = name
        if vendor is None:
            continue
        acct = f"nova-anthropic:{p.name}" if vendor == "anthropic" else account(vendor)
        if keychain_read(acct, run=run) != v and not keychain_write(acct, v, run=run):
            continue
        if vendor == "anthropic":
            _add_label(p.name, labels_path)
        done.append(p.name)
    for p in sorted(env_dir.glob("*.env")) if (env_dir := ENV_DIR if key_dir is None else d / "env").is_dir() else []:
        try:
            lines = p.read_text().splitlines()
        except OSError:
            continue
        for line in lines:
            k, _, v = line.partition("=")
            k, v = k.strip().removeprefix("export ").strip(), v.strip().strip('"').strip("'")
            vendor = next((name for name, envs in KEY_ENVS.items() if k in envs), None)
            if not vendor or not v:
                continue
            acct = account(vendor)
            if keychain_read(acct, run=run) is None and keychain_write(acct, v, run=run):
                done.append(f"{p.name}:{k}")
    return done
