"""The rest of the window's Backend: the menu bar box, the Settings panel, permissions, the models, History, the first
run and updates. A mixin of novakit.ui.backend.Backend."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from novakit import settings as settings_mod
from novakit.brain.memory import history as history_mod
from novakit.core import paths
from novakit.setup import doctor
from novakit.setup import update as update_mod
from novakit.ui import control, dev_fake, panels, setup_api, update_notice, window_edits
from novakit.ui.api_errors import BadRequest
from novakit.voice.listen import hotkeys


def _flat(d, prefix=""):
    out = {}
    for k, v in (d or {}).items():
        if isinstance(v, dict):
            out.update(_flat(v, f"{prefix}{k}."))
        else:
            out[f"{prefix}{k}"] = v
    return out


class AppMixin:
    """Expects the attributes Backend.__init__ sets."""

    # -- the running Nova, and the menu bar box ------------------------------------
    def command(self, payload: dict, timeout: float = 3.0) -> dict:
        """Any command with arguments to Nova's control socket (sample mode answers itself)."""
        reply = control.send(payload, timeout=timeout)
        if reply.get("unreachable") and self.fake:
            return self._fake_command(payload)
        return reply

    def _fake_command(self, payload: dict) -> dict:
        c = payload.get("cmd")
        if c == "ask":
            self.bump("live")
            return {"ok": True, "queued": True, "sample": True}
        if c in ("stop", "listen", "retry"):
            return {"ok": True, "sample": True}
        if c == "meeting":                     # scripts/meeting_demo.py plays a live one
            return {"ok": False, "unreachable": True, "error": "Nova is not running."}
        if c in ("live", "status"):
            return {"ok": True, "running": True, "listening": self._fake_listening,
                    "state": "acting", "awake": True, "problems": [], "task": dev_fake.sample_live_task(), "sample": True}
        return self.control(c)

    def _cache(self, key: str, ttl: float, fn):
        """fn's answer, kept for ttl seconds."""
        hit = self._cached.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        val = fn()
        self._cached[key] = (time.time(), val)
        return val

    def history(self):
        if self._history is None:
            if self.fake:
                h = history_mod.History(Path(tempfile.mkdtemp(prefix="nova-ui-")) / "tasks.jsonl")
                for rec in dev_fake.sample_history():
                    h._append(rec)
            else:
                h = history_mod.History(settings=self.settings)
            self._history = h
        return self._history

    def model_offer(self):
        """When Nova has no model key, say so and offer a way out."""
        def build():
            if doctor.model_status()["has_key"]:
                return None
            return {"note": "Nova has no model key, so only simple steps work.", "title": "Set up a model"}
        if self.fake:
            return None
        try:
            return self._cache("offer", 30, build)
        except Exception:
            return None

    def _data_folder(self):
        return self.data_dir or control.data_dir()

    def update_notice(self):
        return update_notice.read(self._data_folder())

    def dismiss_update(self):
        update_notice.dismiss(self._data_folder())
        return {"ok": True}

    def hints(self) -> dict:
        raw = {}
        try:
            raw = self._prefs_store().get()
        except Exception:
            pass
        talk = ""
        for k, v in _flat(raw).items():
            if isinstance(v, str) and v and re.search(r"(hotkey|shortcut).*talk|talk.*(hotkey|shortcut)", k):
                talk = v
        if talk:
            try:                          # the menu bar's own spelling, like ⌃Space
                sc = hotkeys.Shortcut.parse(talk)
                talk = sc.display if sc else talk
            except Exception:
                pass
        solo = False
        try:
            sc = hotkeys.Shortcut.parse(str((raw.get("hotkeys") or {}).get("talk") or ""))
            solo = bool(sc and sc.is_solo)
        except Exception:
            pass
        return {"talk": talk, "talk_solo": solo, "wake": "Hey Nova"}

    def live(self) -> dict:
        r = self.command({"cmd": "live"}, timeout=0.8)
        if not r.get("ok") and not r.get("unreachable"):
            r = self.command({"cmd": "status"}, timeout=0.8)     # a Nova without the live command
        running = bool(r.get("ok"))
        return {"running": running, "listening": bool(r.get("listening", True)) if running else False,
                "state": r.get("state", "sleeping") if running else "off", "awake": bool(r.get("awake")),
                "problems": r.get("problems") or [], "task": r.get("task"), "fake": self.fake,
                "recent": self.history().recent(5), "offer": self.model_offer(), "update": self.update_notice(),
                "hints": self.hints()}

    def ask(self, text: str, dry_run: bool = False) -> dict:
        text = " ".join(str(text or "").split())
        if not text:
            raise BadRequest("Type what Nova should do.")
        if len(text) > 2000:
            raise BadRequest("That is too long for one request (2,000 characters at most).")
        r = self.command({"cmd": "ask", "text": text, "dry_run": bool(dry_run)}, timeout=2.0)
        if r.get("unreachable"):
            return {"ok": False, "error": "Nova is not running."}
        return r

    # -- the Settings panel -------------------------------------------------------
    def _prefs_store(self):
        if isinstance(self.settings, settings_mod.Settings):
            return self.settings
        if self._prefs is None:
            self._prefs = settings_mod.Settings(Path(tempfile.mkdtemp(prefix="nova-ui-")) / "settings.json")
        return self._prefs

    def prefs(self) -> dict:
        view = panels.prefs_schema(settings_mod, self._prefs_store().get())
        view["sample"] = not isinstance(self.settings, settings_mod.Settings)
        for g in view.get("groups") or []:
            for it in g.get("items") or []:
                if it.get("kind") == "shortcut":        # "Right ⌥", "⌃⇧Space"
                    sc = hotkeys.Shortcut.parse(str(it.get("value") or ""))
                    it["display"] = sc.display if sc else ""
                    it["solo"] = bool(sc and sc.is_solo)
        return view

    def update_prefs(self, body: dict) -> dict:
        changes = body.get("set")
        if not isinstance(changes, dict) or not changes:
            raise BadRequest('Send the settings to change under "set".')
        store = self._prefs_store()
        before = store.get()
        changes, note = {str(k): v for k, v in changes.items()}, ""
        for k, v in list(changes.items()):
            if k in panels.SHORTCUT_KEYS and isinstance(v, dict) and isinstance(v.get("js"), dict):
                # the window's key recorder: a key event, or a modifier pressed on its own ({"code": "AltRight"})
                rec = hotkeys.record(js=v["js"], slot=k.split(".", 1)[1], current=before.get("hotkeys") or {})
                if not rec.get("ok"):
                    return {"ok": False, "changed": False, "cancelled": bool(rec.get("cancelled")),
                            "message": rec.get("message") or "That key cannot be used.", "prefs": self.prefs()}
                changes[k], note = rec["value"], rec.get("message") or ""
        msg = window_edits.call_with_source(store.update, changes)
        changed = store.get() != before
        if changed:
            self.bump("settings")
        return {"ok": changed or "already" in str(msg).lower(), "changed": changed,
                "message": note if changed else window_edits.friendly_settings_message(str(msg)), "prefs": self.prefs()}

    # -- permissions, models and the first run ------------------------------------
    def permissions(self) -> dict:
        rows = doctor.permissions()
        return {"permissions": rows, "all_ok": all(r["ok"] for r in rows)}

    def open_permission(self, name: str) -> dict:
        if name not in doctor.PANES:
            raise BadRequest("Unknown permission.")
        if self.fake:
            return {"ok": True, "sample": True}         # sample mode never opens System Settings
        return {"ok": doctor.open_pane(name)}

    def login(self) -> dict:
        if self.fake:
            return {"enabled": self._fake_login, "sample": True}
        return doctor.login_item()

    def set_login(self, on: bool) -> dict:
        if self.fake:
            self._fake_login = bool(on)
            return {"ok": True, "enabled": bool(on), "message": "Sample mode: nothing changed on this Mac."}
        return doctor.set_login_item(bool(on))

    def doctor_report(self) -> dict:
        return self._cache("doctor", 5, lambda: doctor.run_checks(ping=False, agents=True))

    def models(self) -> dict:
        def build():
            return {"model": doctor.model_status(),
                    "agents": doctor.agent_summary(doctor.agent_accounts())}
        return self._cache("models", 60, build)

    def setup(self):
        """The first-run setup's API (one per window server, so a download keeps going between requests)."""
        if self._setup is None:
            self._setup = setup_api.Setup(self)
        return self._setup

    # -- updates and the self-test -------------------------------------------------
    def update_action(self, action: str) -> dict:
        if action == "status":
            return {"ok": True, **update_mod.status()}
        if self.fake and action in ("install", "rollback"):
            return {"ok": False, "message": "Sample mode: nothing is installed."}
        if action == "check":
            r = update_mod.check()
            if r.get("available"):
                update_notice.write(self._data_folder(), r)
            return r
        if action == "install":
            return update_mod.install()
        if action == "rollback":
            return update_mod.rollback()
        raise BadRequest("Unknown update action.")

    def run_self_test(self) -> dict:
        """The self-test runs in its own process, so its throwaway data folder never touches this one."""
        out = Path(self._data_folder()) / "selftest" / time.strftime("%Y%m%d-%H%M%S")
        try:
            subprocess.run([sys.executable, "-m", "novakit.setup.doctor", "--self-test", str(out)], cwd=str(paths.ROOT),
                           capture_output=True, timeout=180)
            return json.loads((out / "result.json").read_text())
        except Exception as exc:
            return {"ok": False, "error": f"The self-test did not finish ({type(exc).__name__})."}
