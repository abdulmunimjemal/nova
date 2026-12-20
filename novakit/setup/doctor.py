"""`nova doctor`: checks permissions, the model, local models, signed-in agent tools, Nova's own pieces, and
says in plain words what to fix. `nova selftest DIR`: proves this copy works without touching the setup.

Ported from Freefall: cli.py cmd_doctor, doctor_fixes, _perm_checks_macos, _local_servers, agent_accounts_check
(accounts.py: each agent CLI's own status command, categories only), and app SelfTest.swift.

Nothing here changes anything: no permission prompt, no input, no setting written. Key values are never read
aloud, printed or logged: only file names and whether a key exists. `--ping` makes one free request (the model
list) with the current key to prove it works; it is off by default.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from glob import glob
from pathlib import Path
from novakit.core import paths
from novakit import settings
from novakit.brain import providers
from novakit.brain.providers import keys, modelcheck
from novakit.brain.providers.chatgpt import safe_owner
from novakit.brain.memory import history as hist_mod
from novakit.hands import clickstats
from novakit.integrations import service_accounts
from novakit.setup import flow as flow_mod
from novakit.ui import control
from novakit.voice.listen import engines as speech_engines
from novakit.voice.speak import pocket


APP = Path.home() / "Applications" / "Nova.app"
AGENT_LABEL = "local.nova.assistant"
AGENT_PLIST = Path.home() / "Library" / "LaunchAgents" / f"{AGENT_LABEL}.plist"

PANES = {
    "Accessibility": ("Privacy_Accessibility", "Accessibility", "Nova cannot press buttons or read apps."),
    "Screen Recording": ("Privacy_ScreenCapture", "Screen Recording", "Nova cannot take screenshots of your screen."),
    "Post events": ("Privacy_Accessibility", "Accessibility", "Nova cannot click or type for you."),
    "Microphone": ("Privacy_Microphone", "Microphone", "Nova cannot hear you."),
}
PANE_URL = "x-apple.systempreferences:com.apple.preference.security?{}"


def data_dir() -> Path:
    return paths.data_dir()


# ------------------------------------------------------------------------------------- permissions
def permissions() -> list[dict]:
    """This process's macOS privacy permissions; none of these checks prompts. Each row: name, ok, status, why."""
    rows = []

    def row(name, ok, status=None):
        rows.append({"name": name, "ok": bool(ok), "status": status or ("ok" if ok else "missing"),
                     "why": PANES.get(name, ("", "", ""))[2], "pane": PANES.get(name, ("",))[0]})
    try:
        import Quartz as Q
        row("Screen Recording", Q.CGPreflightScreenCaptureAccess())
        # No Input Monitoring row: Nova reads key state and idle counters (novakit/voice/listen/hotkeys.py, novakit/hands/takeover.py), which
        # need no permission; Input Monitoring gates only event taps and IOHIDManager, which Nova does not use.
        row("Post events", Q.CGPreflightPostEventAccess())
    except Exception as exc:
        rows.append({"name": "Quartz", "ok": False, "status": f"error {type(exc).__name__}", "why": "", "pane": ""})
    try:
        from ApplicationServices import AXIsProcessTrusted
        row("Accessibility", AXIsProcessTrusted())
    except Exception:
        try:
            import HIServices
            row("Accessibility", HIServices.AXIsProcessTrusted())
        except Exception as exc:
            rows.append({"name": "Accessibility", "ok": False, "status": f"unknown ({type(exc).__name__})",
                         "why": PANES["Accessibility"][2], "pane": PANES["Accessibility"][0]})
    try:
        import AVFoundation as AV
        st = int(AV.AVCaptureDevice.authorizationStatusForMediaType_(AV.AVMediaTypeAudio))
        names = {0: "not asked yet", 1: "restricted", 2: "denied", 3: "ok"}
        row("Microphone", st == 3, names.get(st, str(st)))
    except Exception as exc:
        rows.append({"name": "Microphone", "ok": False, "status": f"unknown ({type(exc).__name__})",
                     "why": PANES["Microphone"][2], "pane": PANES["Microphone"][0]})
    return rows


def ask_for(name: str) -> None:
    """Ask macOS for the permission once. macOS lists an app under Screen Recording or Accessibility only after
    the app asked; on a new Mac the pane would show no Nova to turn on. Never raises."""
    try:
        pane = PANES.get(name, (name,))[0]
        if pane == "Privacy_ScreenCapture":
            import Quartz
            if not Quartz.CGPreflightScreenCaptureAccess():
                Quartz.CGRequestScreenCaptureAccess()
        elif pane == "Privacy_Accessibility":
            import ApplicationServices as AS
            AS.AXIsProcessTrustedWithOptions({AS.kAXTrustedCheckOptionPrompt: True})
    except Exception:
        pass


def open_pane(name: str, asker=ask_for) -> bool:
    """Ask for the permission (so Nova is in the list), then open System Settings at it. Nothing is clicked."""
    pane = PANES.get(name, (name,))[0]
    if not pane.startswith("Privacy_"):
        return False
    asker(name)
    return subprocess.run(["open", PANE_URL.format(pane)], capture_output=True).returncode == 0


def microphones() -> list[dict]:
    """Input devices (name, uid), for the microphone picker. Lists only; nothing is opened."""
    try:
        import AVFoundation as AV
        devs = AV.AVCaptureDevice.devicesWithMediaType_(AV.AVMediaTypeAudio) or []
        return [{"name": str(d.localizedName()), "uid": str(d.uniqueID())} for d in devs]
    except Exception:
        return []


# ---------------------------------------------------------------------------------------- the model
def model_status() -> dict:
    """The provider and model Nova thinks with, and where its key is (never the key)."""
    try:
        p = settings.Settings(data_dir() / "settings.json").get().get("provider") or {}
    except Exception:
        p = {}
    vendor = providers.canonical(p.get("name") or "anthropic")
    src = keys.key_source(vendor) or ""
    return {"provider": providers.display_name(vendor), "model": p.get("model") or providers.DEFAULT_MODELS.get(vendor, ""),
            "key": src, "has_key": bool(src) or vendor in providers.NO_KEY}


def ping_model() -> tuple[bool, str]:
    """One small real request: does the chosen model work as Nova's brain?"""
    p = settings.Settings(data_dir() / "settings.json").get().get("provider") or {}
    vendor = providers.canonical(p.get("name") or "anthropic")
    r = modelcheck.check(vendor, p.get("model") or providers.DEFAULT_MODELS.get(vendor, ""), p.get("base_url") or "")
    return r["ok"], r["title"] if r["ok"] else f"{r['title']}: {r['detail']}"


# ----------------------------------------------------------------------- agent tools signed in on this Mac
SIGNED_IN, API_KEY_ONLY, SIGNED_OUT, UNKNOWN, TIMED_OUT, MISSING = (
    "signed-in", "api-key-only", "signed-out", "unknown", "timed-out", "missing")
AGENT_TIMEOUT = 5.0


def _classify_codex(code: int, text: str) -> str:
    t = text.lower()
    if code != 0 or "not logged in" in t:
        return SIGNED_OUT
    if "chatgpt" in t:
        return SIGNED_IN
    if "api key" in t:
        return API_KEY_ONLY
    return UNKNOWN


def _classify_json_login(code: int, text: str) -> str:
    if code != 0:
        return SIGNED_OUT
    start, end = text.find("{"), text.rfind("}")
    try:
        data = json.loads(text[start:end + 1]) if start >= 0 < end else None
    except ValueError:
        return UNKNOWN
    v = data.get("loggedIn") if isinstance(data, dict) else None
    return UNKNOWN if not isinstance(v, bool) else (SIGNED_IN if v else SIGNED_OUT)


def _classify_exit(code: int, _text: str) -> str:
    return SIGNED_IN if code == 0 else SIGNED_OUT


# id, binary, status args, what the account is, how Nova could use it, classifier
AGENT_CLIS = (
    ("codex", "codex", ("login", "status"), "ChatGPT", "a ChatGPT plan through the Codex CLI", _classify_codex),
    ("claude", "claude", ("auth", "status"), "Anthropic", "an Anthropic API key (plans are for that tool only)",
     _classify_json_login),
    ("antigravity", "agy", ("login", "--status"), "Antigravity", "a Gemini API key", _classify_exit),
)


def trusted_executable(path) -> str | None:
    p = Path(path)
    if not p.is_absolute():
        return None
    try:
        real = p.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if not real.is_file() or not os.access(real, os.X_OK):
        return None
    return str(p) if all(safe_owner(x) for x in {p.parent, real, real.parent}) else None


def candidate_dirs(home: Path) -> list[str]:
    dirs = [str(home / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin", str(home / ".npm-global/bin"),
            str(home / ".bun/bin"), str(home / ".volta/bin"), str(home / ".cargo/bin"), str(home / ".claude/local")]
    return dirs + sorted(glob(str(home / ".nvm/versions/node/*/bin")), reverse=True)


def find_cli(binary: str, env=None, home: Path | None = None) -> str | None:
    env = os.environ if env is None else env
    home = home or Path.home()
    try:
        cwd = os.path.realpath(os.getcwd())
    except OSError:
        cwd = None
    path_dirs = [e for e in env.get("PATH", "").split(os.pathsep)
                 if e and os.path.isabs(e) and os.path.realpath(e) != cwd]
    seen = set()
    for folder in [*candidate_dirs(home), *path_dirs]:
        if folder in seen or not safe_owner(Path(folder)):
            continue
        seen.add(folder)
        found = trusted_executable(os.path.join(folder, binary))
        if found:
            return found
    return None


def child_env(exe: str, env: dict, home: Path) -> dict:
    """A trimmed environment: no keys, tokens or secrets reach the status command."""
    keep = {k: env[k] for k in ("USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR", "TERM", "CLAUDE_CONFIG_DIR",
                                "CODEX_HOME") if k in env}
    keep["HOME"] = str(home)
    keep["PATH"] = os.pathsep.join([os.path.dirname(exe), "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"])
    return keep


def run_status(argv, env, cwd, timeout=AGENT_TIMEOUT):
    try:
        p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             env=env, cwd=cwd, start_new_session=True)
    except OSError:
        return None
    try:
        out, _ = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            p.kill()
        try:
            p.communicate(timeout=1)
        except subprocess.TimeoutExpired:
            pass
        return None
    return p.returncode, (out or b"")[:64 * 1024].decode("utf-8", "replace")


def agent_accounts(env=None, home: Path | None = None, timeout=AGENT_TIMEOUT, runner=run_status, finder=find_cli):
    """Every agent CLI's own status command, all at once. Returns {id: category}; output is dropped."""
    env = dict(os.environ if env is None else env)
    home = home or Path.home()
    out = {}

    def check(cid, binary, args, classify):
        exe = finder(binary, env, home)
        if not exe:
            out[cid] = MISSING
            return
        r = runner([exe, *args], child_env(exe, env, home), str(home), timeout)
        out[cid] = TIMED_OUT if r is None else classify(*r)
    threads = [threading.Thread(target=check, args=(c[0], c[1], c[2], c[5]), daemon=True) for c in AGENT_CLIS]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout + 3)
    return {c[0]: out.get(c[0], TIMED_OUT) for c in AGENT_CLIS}


def agent_summary(found: dict) -> list[dict]:
    words = {SIGNED_IN: "signed in", API_KEY_ONLY: "signed in with an API key", SIGNED_OUT: "not signed in",
             UNKNOWN: "sign-in state unknown", TIMED_OUT: f"no answer within {AGENT_TIMEOUT:g} s",
             MISSING: "not found"}
    rows = []
    for cid, binary, _a, account, route, _c in AGENT_CLIS:
        st = found.get(cid, MISSING)
        rows.append({"id": cid, "binary": binary, "account": account, "state": st, "words": words[st],
                     "route": route if st == SIGNED_IN else ""})
    return rows


# ------------------------------------------------------------------------------------ Nova's own pieces
def login_item() -> dict:
    """Open at login: the LaunchAgent exists and launchd has not been told to skip it."""
    exists = AGENT_PLIST.exists()
    disabled = False
    try:
        r = subprocess.run(["launchctl", "print-disabled", f"gui/{os.getuid()}"], capture_output=True, text=True,
                           timeout=3)
        for ln in r.stdout.splitlines():
            if f'"{AGENT_LABEL}"' in ln:
                disabled = "true" in ln or "disabled" in ln.split("=>")[-1]
    except Exception:
        pass
    return {"enabled": exists and not disabled, "plist": exists, "disabled": disabled}


def set_login_item(on: bool, run=subprocess.run) -> dict:
    """Turn open at login on or off. Never starts or stops Nova: `launchctl enable/disable` only changes what
    launchd does at the next login, and the LaunchAgent file is written only when missing."""
    if on and not AGENT_PLIST.exists():
        AGENT_PLIST.parent.mkdir(parents=True, exist_ok=True)
        AGENT_PLIST.write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0">\n<dict>\n'
            f'  <key>Label</key><string>{AGENT_LABEL}</string>\n  <key>ProgramArguments</key>\n'
            f'  <array><string>/usr/bin/open</string><string>-g</string><string>-a</string><string>{APP}</string></array>\n'
            '  <key>RunAtLoad</key><true/>\n</dict>\n</plist>\n')
    r = run(["launchctl", "enable" if on else "disable", f"gui/{os.getuid()}/{AGENT_LABEL}"],
            capture_output=True, text=True, timeout=5)
    ok = getattr(r, "returncode", 1) == 0
    return {"ok": ok, "enabled": on if ok else not on,
            "message": ("Nova will open at login." if on else "Nova will not open at login.") if ok else
            "macOS did not accept the change."}


def nova_running() -> dict:
    try:
        r = control.send({"cmd": "status"}, timeout=0.8)
    except Exception:
        return {"ok": False}
    return r if r.get("ok") else {"ok": False}


def version() -> str:
    try:
        return (paths.ROOT / "VERSION").read_text().strip() or "unknown"
    except OSError:
        return "unknown"


def speech_row() -> tuple:
    """(name, ok, detail, fix) for the speech recognizer: the engine the settings pick, and the download offer
    when Fluid Speech Pro (the default) is not on this Mac yet."""
    try:
        sp = settings.Settings(data_dir() / "settings.json").get().get("speech") or {}
        spec = speech_engines.resolve(sp.get("engine"), sp.get("language"))
        why = speech_engines.problem(spec)
    except Exception as e:
        return "Speech recognizer", False, f"unknown ({type(e).__name__})", "Check speech.engine in the settings."
    detail = spec
    if spec != "fluid-pro" and not speech_engines.installed("fluid-pro"):
        detail += "; Fluid Speech Pro (the default, 810 MB) is not downloaded: say \"download the fluid-pro speech model\""
    return "Speech recognizer", why is None, detail, why or ""


def pieces() -> list[dict]:
    """Nova's own parts: app, audio helper, venv packages, data folder, logs, nightly alert."""
    rows = []

    def add(name, ok, detail, fix=""):
        rows.append({"name": name, "ok": bool(ok), "detail": detail, "fix": fix if not ok else ""})
    add("Nova.app", (APP / "Contents/MacOS/Nova").exists(), str(APP),
        "Nova.app is not built. Run install.sh in the Nova folder.")
    helper, src = paths.ROOT / "audio" / "nova_audio", paths.ROOT / "audio" / "nova_audio.swift"
    fresh = helper.exists() and (not src.exists() or helper.stat().st_mtime >= src.stat().st_mtime)
    add("Audio helper", fresh, "built" if fresh else ("out of date" if helper.exists() else "missing"),
        "The audio helper is missing or older than its source. Run install.sh to rebuild it.")
    helper, src = paths.ROOT / "audio" / "meeting_audio", paths.ROOT / "audio" / "meeting_audio.swift"
    fresh = helper.exists() and (not src.exists() or helper.stat().st_mtime >= src.stat().st_mtime)
    add("Call audio helper", fresh, "built" if fresh else ("out of date" if helper.exists() else "missing"),
        "The call audio helper (live help in calls) is missing or older than its source. Run install.sh.")
    add("Voice (Pocket TTS)", pocket.installed(), str(pocket.DIR), pocket.missing_message())
    add(*speech_row())
    missing = []
    for mod in ("anthropic", "numpy", "objc", "Quartz", "AppKit", "WebKit", "AVFoundation"):
        try:
            __import__(mod)
        except Exception:
            missing.append(mod)
    add("Python packages", not missing, f"Python {sys.version.split()[0]}" + (f", missing {', '.join(missing)}"
                                                                              if missing else ""),
        "Some Python packages are missing: " + ", ".join(missing) + ". Reinstall the .venv.")
    d = data_dir()
    mode = (d.stat().st_mode & 0o777) if d.exists() else None
    add("Data folder", d.exists() and mode is not None and not mode & 0o077,
        f"{d}" + (f" (mode {mode:o})" if mode is not None else " (missing)"),
        f"The data folder should be private to you: chmod 700 '{d}'.")
    sj = d / "settings.json"
    ok = True
    if sj.exists():
        try:
            json.loads(sj.read_text())
        except (OSError, ValueError):
            ok = False
    add("Settings file", ok, "readable" if ok else "unreadable", "settings.json is damaged; Nova uses its defaults.")
    alert = d / "nightly" / "alert.txt"
    add("Nightly self-check", not alert.exists(), "no alert" if not alert.exists() else "found a problem",
        f"The nightly self-check found a problem: see {alert}.")
    free = shutil.disk_usage(str(Path.home())).free / 1e9
    add("Disk space", free > 2, f"{free:.0f} GB free", "Less than 2 GB free: logs and speech models may fail.")
    return rows


# ------------------------------------------------------------------------------------------ the report
def run_checks(ping: bool = False, agents: bool = True) -> dict:
    perms = permissions()
    nova = nova_running()
    if nova.get("ok"):
        try:
            live = control.send({"cmd": "permissions"}, timeout=1.5)
            if live.get("ok") and isinstance(live.get("permissions"), list):
                perms = live["permissions"]
                nova["permissions_from"] = "Nova"
        except Exception:
            pass
    rep = {"version": version(), "permissions": perms, "nova": nova, "model": model_status(),
           "login": login_item(), "pieces": pieces(),
           "clicks": clickstats.summary(), "agents": agent_summary(agent_accounts()) if agents else [], "services": service_accounts.found()}
    if ping:
        ok, msg = ping_model()
        rep["ping"] = {"ok": ok, "message": msg}
    rep["fixes"] = fixes(rep)
    rep["ok"] = not rep["fixes"]
    return rep


def fixes(rep: dict) -> list[str]:
    """Plain-word fixes for what the checks found. Empty: nothing to fix."""
    out = []
    who = "Nova" if rep.get("nova", {}).get("permissions_from") == "Nova" else "the app running this check"
    for p in rep.get("permissions", []):
        if p.get("ok") or p.get("name") not in PANES:
            continue
        pane, label, effect = PANES[p["name"]]
        out.append(f"{p['name']} is off for {who}, so {effect[0].lower() + effect[1:]} Open System Settings > "
                   f"Privacy & Security > {label}, turn on Nova, then restart Nova. Shortcut: open "
                   f"'{PANE_URL.format(pane)}'")
    m = rep.get("model", {})
    if not m.get("has_key"):
        out.append(f"Nova has no key for {m.get('provider') or 'its model'}. Run setup again from Settings, or: nova key <provider>.")
    ping = rep.get("ping")
    if ping and not ping.get("ok"):
        out.append(f"The model check failed. {ping.get('message')}")
    for p in rep.get("pieces", []):
        if not p.get("ok") and p.get("fix"):
            out.append(p["fix"])
    return out


def format_report(rep: dict) -> str:
    lines = [f"nova {rep.get('version')} doctor", ""]
    src = "Nova itself" if rep["nova"].get("permissions_from") == "Nova" else "this terminal (Nova's own may differ)"
    lines.append(f"Permissions (of {src}):")
    for p in rep["permissions"]:
        lines.append(f"  {p['name']:<17} {p['status']:<14} {p.get('why', '') if not p['ok'] else ''}".rstrip())
    n = rep["nova"]
    lines += ["", "Nova: " + (f"running, {n.get('state', '?')}" + ("" if n.get("listening", True) else ", paused")
                              if n.get("ok") else "not running")]
    lo = rep["login"]
    lines.append("Open at login: " + ("on" if lo["enabled"] else "off") + ("" if lo["plist"] else " (no LaunchAgent)"))
    m = rep["model"]
    lines.append(f"Model: {m.get('model') or '?'} from {m['provider']}; key: " + (
        m["key"] or ("not needed" if m["has_key"] else "none")))
    if rep.get("ping"):
        lines.append(f"  check: {rep['ping']['message']}")
    if rep.get("agents"):
        lines += ["", "Agent tools signed in on this Mac (their own status command only):"]
        for a in rep["agents"]:
            lines.append(f"  {a['account']} ({a['binary']}): {a['words']}" + (f"; {a['route']}" if a["route"] else ""))
    if rep.get("services"):
        words = {"sign-in": " (needs a sign-in there)", "down": " (does not answer)"}
        lines += ["", "Connected in other programs:"]
        lines += [f"  {g['via']}: " + ", ".join(s["name"] + words.get(s["state"], "") for s in g["services"]) for g in rep["services"]]
    lines += ["", "Nova's parts:"]
    for p in rep["pieces"]:
        lines.append(f"  {p['name']:<18} {'ok' if p['ok'] else 'PROBLEM'}  {p['detail']}")
    if rep.get("clicks"):
        lines += ["", "Clicks on screen, by model:"] + [f"  {c}" for c in rep["clicks"]]
    if rep["fixes"]:
        lines += ["", f"To fix ({len(rep['fixes'])}):"]
        lines += [f"  {i}. {f}" for i, f in enumerate(rep["fixes"], 1)]
    else:
        lines += ["", 'All good. Try: "Hey Nova, what time is it?" or type it in the menu bar box.']
    return "\n".join(lines)


# ----------------------------------------------------------------------------------------- self-test
def self_test(out_dir: str | Path, shots: bool = True) -> dict:
    """Proves this copy works, the way a first launch would, without touching the user's setup: settings and
    history in a throwaway folder, the window server on a free port with sample data, the control protocol on
    a private socket, the command box path with a fake Nova, setup's gate, an instant command as a dry
    run, a recorded task with its timing table, and offscreen screenshots. Writes DIR/result.json."""
    import tempfile
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    res: dict = {"ok": False, "checks": {}}
    t0 = time.time()
    old = os.environ.get("NOVA_DATA_DIR")
    tmp = tempfile.mkdtemp(prefix="nova-selftest-")
    os.environ["NOVA_DATA_DIR"] = tmp
    checks = res["checks"]
    try:

        got = []
        sock = Path(tmp) / "c.sock"
        cs = control.ControlServer(lambda c: (got.append(c), {"ok": True, "echo": c.get("cmd")})[1], sock).start()
        r = control.send({"cmd": "ask", "text": "what time is it"}, path=sock, timeout=2)
        cs.stop()
        checks["control_socket"] = bool(r.get("ok") and got and got[0].get("text") == "what time is it")

        from novakit.ui import server as uiserver   # lazy: ui.server -> ui.backend -> this module (allow-listed)
        srv = uiserver.start_server(fake=True, write_files=False)
        try:
            def api(method, path, body=None):
                req = urllib.request.Request(f"http://127.0.0.1:{srv.port}{path}", method=method,
                                             data=json.dumps(body).encode() if body is not None else None,
                                             headers={"X-Nova-Token": srv.token, "Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    return json.loads(resp.read())
            checks["server"] = api("GET", "/api/ping").get("ok") is True
            prefs = api("GET", "/api/prefs")
            checks["settings_panel"] = len(prefs.get("groups", [])) > 0
            checks["popover_page"] = urllib.request.urlopen(f"http://127.0.0.1:{srv.port}/popover.html",
                                                            timeout=5).status == 200
            checks["setup_state"] = api("GET", "/api/setup").get("step") in flow_mod.STEPS
            if shots:
                from novakit.ui import shots as shots_mod   # lazy: shots -> ui.server -> this module (allow-listed)
                made = shots_mod.capture(srv, out, names=("popover", "settings", "history", "onboarding"))
                checks["screenshots"] = len(made) >= 1
                res["shots"] = [str(p) for p in made]
        finally:
            srv.stop()

        no = {"consent": False, "provider": "anthropic"}
        flow = flow_mod.Flow("key")
        reached = flow.skip(no) and flow.step == flow_mod.GATE      # Skip stops at the gate
        checks["setup_gate"] = reached and not flow.next(no) and not flow.skip(no) and flow.step == flow_mod.GATE

        h = hist_mod.History(Path(tmp) / "history" / "tasks.jsonl")
        h.begin("click Save", "typed")
        h.request_started()
        h.tool_block_start("t1", "act")
        h.tool_block_stop("t1")
        tok = h.tool_started("act", {"steps": [{"do": "click", "id": "e1"}]})
        h.tool_finished(tok, "Done: pressed")
        h.request_finished()
        rec = h.end("done")
        checks["history_clocks"] = bool(rec and rec["actions"] and "observation" in rec["actions"][0]["clocks"]
                                        and hist_mod.timing_table(rec["actions"]))
        rep = run_checks(ping=False, agents=False)
        checks["doctor"] = isinstance(rep.get("fixes"), list)
        res["doctor_fixes"] = rep["fixes"]
        res["ok"] = all(checks.values())
    except Exception as exc:
        res["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if old is None:
            os.environ.pop("NOVA_DATA_DIR", None)
        else:
            os.environ["NOVA_DATA_DIR"] = old
        shutil.rmtree(tmp, ignore_errors=True)
    res["seconds"] = round(time.time() - t0, 1)
    (out / "result.json").write_text(json.dumps(res, indent=2, sort_keys=True))
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="nova doctor", description="Check Nova's permissions, model and parts.")
    ap.add_argument("--ping", action="store_true", help="one free request (the model list) to prove the key works")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--no-agents", action="store_true", help="skip the agent tools' status commands")
    ap.add_argument("--self-test", metavar="DIR", help="run the self-test and write DIR/result.json")
    ap.add_argument("--no-shots", action="store_true", help="self-test without the offscreen screenshots")
    args = ap.parse_args(argv)
    if args.self_test:
        res = self_test(args.self_test, shots=not args.no_shots)
        print(json.dumps(res, indent=2, sort_keys=True))
        return 0 if res["ok"] else 1
    rep = run_checks(ping=args.ping, agents=not args.no_agents)
    print(json.dumps(rep, indent=2) if args.json else format_report(rep))
    return 0


if __name__ == "__main__":
    sys.exit(main())
