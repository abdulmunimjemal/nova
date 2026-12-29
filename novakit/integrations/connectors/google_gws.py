"""The gws command line behind the Google connector: which accounts exist, running a call as one account, and explaining its errors."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path
from novakit.safety.redact import redact
from ._common import load_config, short


log = logging.getLogger("nova.connectors.google")
GWS_TIMEOUT = 40          # seconds per gws call
MAX_LIST = 25             # most messages per new_mail call
MAX_EVENTS = 50
BODY_CAP = 8000           # characters of a mail body handed to the model
MAX_ATTENDEES = 15
CONFIG_ROOT = Path("~/.config")       # where gws keeps its config folders
DEFAULT_NAME = "default"              # the account in ~/.config/gws
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$")
# Event types that are not real meetings.
_SKIP_EVENT_TYPES = {"workingLocation"}


class GwsError(Exception):
    """A gws call failed. The message is plain English and safe to show."""


def _discovered() -> dict:
    """The gws config folders on this Mac: ~/.config/gws and ~/.config/gws-NAME."""
    root = Path(os.path.expanduser(str(CONFIG_ROOT)))
    table = {}
    try:
        if (root / "gws").is_dir():
            table[DEFAULT_NAME] = {"config_dir": str(CONFIG_ROOT / "gws"), "quota_project": None}
        for d in sorted(root.glob("gws-*")):
            name = d.name[len("gws-"):].lower()
            if d.is_dir() and _NAME_RE.match(name) and name not in table:
                table[name] = {"config_dir": str(CONFIG_ROOT / d.name), "quota_project": None}
    except OSError:
        pass
    return table


def _same_dir(a: str, b: str) -> bool:
    return os.path.normpath(os.path.expanduser(a or "")) == os.path.normpath(os.path.expanduser(b or ""))


def _account_table() -> dict:
    table = _discovered()
    over = (load_config().get("google") or {}).get("accounts") or {}
    for name, cfg in over.items():
        if not isinstance(cfg, dict):
            continue
        if name not in table and cfg.get("config_dir"):
            found = next((n for n, c in table.items() if _same_dir(c.get("config_dir"), cfg["config_dir"])), None)
            if found:                                   # the user's own name for a found folder
                table[name] = table.pop(found)
        table.setdefault(name, {"quota_project": None}).update(cfg)
    if not table:
        table[DEFAULT_NAME] = {"config_dir": str(CONFIG_ROOT / "gws"), "quota_project": None}
    return table


def accounts() -> list[str]:
    return list(_account_table())


def signed_in() -> list[str]:
    """The accounts with a sign-in on this Mac (gws keeps it in the account's folder). Local, no gws call; an expired one
    still counts, and reading it says so."""
    if not gws_path():
        return []
    try:
        return [n for n, cfg in _account_table().items()
                if cfg.get("config_dir") and any(Path(os.path.expanduser(cfg["config_dir"])).glob("credentials*"))]
    except Exception:                                      # a damaged table of accounts never stops Nova
        return []


def resolve_account(account: str) -> tuple[str, dict]:
    name = account[len("google_"):] if str(account).startswith("google_") else account
    table = _account_table()
    if name not in table:
        raise GwsError(f"I don't know a Google account called '{account}'. Known: {', '.join(table)}.")
    return name, table[name]


def gws_path() -> str | None:
    found = shutil.which("gws")
    if found:
        return found
    # Nova may run under launchd with a short PATH.
    for cand in ("~/.local/bin/gws", "/opt/homebrew/bin/gws", "/usr/local/bin/gws"):
        p = Path(os.path.expanduser(cand))
        if p.exists():
            return str(p)
    return None


def _login_hint(cfg: dict) -> str:
    return (f"Run this in Terminal to sign in again: "
            f"GOOGLE_WORKSPACE_CLI_CONFIG_DIR={cfg['config_dir']} gws auth login")


def _explain(name: str, cfg: dict, text: str) -> str:
    """Turn gws / Google API error text into one friendly sentence."""
    t = text.lower()
    label = f"the {name} Google account"
    if "invalid_rapt" in t or "invalid_grant" in t or "reauth" in t or "token has been expired" in t:
        return f"Google sign-in for {label} has expired. {_login_hint(cfg)}"
    if "serviceusage" in t or "does not have required permission to use project" in t:
        return (f"{label.capitalize()} is not allowed to use its quota project. Set a project it owns as "
                f"google.accounts.{name}.quota_project in ~/.config/voice-assistant/connectors.json.")
    if "has not been used in project" in t or "is disabled" in t:
        return f"The needed Google API is turned off in the quota project for {label}. {short(text, 220)}"
    if "insufficient" in t and "scope" in t:
        return f"{label.capitalize()} was signed in without the needed permission. {_login_hint(cfg)}"
    if "no credentials" in t or "not logged in" in t or "credentials not found" in t:
        return f"{label.capitalize()} is not signed in yet. {_login_hint(cfg)}"
    return f"Google said: {short(redact(text), 240)}"


def run_gws(account: str, args: list[str], timeout: float = GWS_TIMEOUT) -> dict:
    """Run `gws <args>` for one account and return its JSON. Raises GwsError with a friendly message."""
    name, cfg = resolve_account(account)
    exe = gws_path()
    if not exe:
        raise GwsError("The gws command is not installed, so I can't reach Google. Install googleworkspace/cli.")
    env = dict(os.environ)
    env["GOOGLE_WORKSPACE_CLI_CONFIG_DIR"] = os.path.expanduser(cfg["config_dir"])
    env.pop("GOOGLE_WORKSPACE_PROJECT_ID", None)  # each account uses only its own quota project
    if cfg.get("quota_project"):
        env["GOOGLE_WORKSPACE_PROJECT_ID"] = cfg["quota_project"]
    env.pop("GOOGLE_WORKSPACE_CLI_TOKEN", None)  # never let a stray token pick the wrong account
    try:
        p = subprocess.run([exe, *args], env=env, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise GwsError(f"Google took longer than {int(timeout)} seconds to answer for the {name} account.")
    except OSError as e:
        raise GwsError(f"I couldn't start gws: {redact(str(e))}")
    out = (p.stdout or "").strip()
    data = None
    if out:
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            start = out.find("{")
            if start >= 0:
                try:
                    data = json.loads(out[start:])
                except json.JSONDecodeError:
                    data = None
    if isinstance(data, dict) and "error" in data:
        err = data["error"]
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise GwsError(_explain(name, cfg, str(msg)))
    if p.returncode != 0:
        raise GwsError(_explain(name, cfg, (p.stderr or "") + " " + out))
    if data is None:
        if not out:
            return {}
        raise GwsError("gws returned something I couldn't read.")
    return data


def json_params(**kw) -> list[str]:
    return ["--params", json.dumps(kw)]
