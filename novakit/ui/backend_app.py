"""The rest of the window's Backend: the menu bar box, the Settings panel, permissions, the models, History, the first
run and updates. A mixin of novakit.ui.backend.Backend."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from novakit import setting_specs  # noqa: F401  (every area's setting rules: this process may change settings)
from novakit import settings as settings_mod
from novakit.brain.memory import history as history_mod
from novakit.core import paths
from novakit.setup import doctor
from novakit.setup import update as update_mod
from novakit.ui import box, control, dev_fake, panels, setup_api, update_notice
from novakit.ui.api_errors import BadRequest
from novakit.voice.listen import hotkeys
from novakit.voice.listen import hotkeys_conflicts as HKconflicts


class AppMixin:
    """Expects the attributes Backend.__init__ sets."""

    # -- the menu bar box ------------------------------------------------------------------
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

    def talk_key(self) -> hotkeys.Shortcut:
        """The talk key in the settings (hotkeys.talk)."""
        return hotkeys.Shortcut.parse(self._prefs_store().get()["hotkeys"]["talk"]) or hotkeys.DEFAULT_TALK

    def hints(self) -> dict:
        sc = self.talk_key()
        return {"talk": sc.display, "talk_solo": sc.is_solo, "wake": "Hey Nova"}

    def live(self) -> dict:
        r = self.command({"cmd": "live"}, timeout=0.8)
        running = bool(r.get("ok"))
        return {"running": running, "listening": bool(r.get("listening", True)) if running else False,
                "state": r.get("state", "sleeping") if running else "off", "awake": bool(r.get("awake")),
                "problems": r.get("problems") or [], "task": r.get("task"), "fake": self.fake,
                "recent": self.history().recent(5), "offer": self.model_offer(), "update": self.update_notice(),
                "hints": self.hints()}

    def ask(self, text: str, dry_run: bool = False) -> dict:
        text, why = box.typed(text)
        if why:
            raise BadRequest(why)
        r = self.command({"cmd": "ask", "text": text, "dry_run": bool(dry_run)}, timeout=2.0)
        if r.get("unreachable"):
            return {"ok": False, "error": "Nova is not running."}
        return r

    # -- the Settings panel -------------------------------------------------------
    def _prefs_store(self):
        """The settings; a throwaway copy when this window was given none."""
        if self.settings is not None:
            return self.settings
        if self._prefs is None:
            self._prefs = settings_mod.Settings(Path(tempfile.mkdtemp(prefix="nova-ui-")) / "settings.json")
        return self._prefs

    def save_settings(self, store, patch: dict) -> str:
        """Save an edit made in the window, checked by novakit/settings first. "" when saved or already so, else why not."""
        current = store.get()
        for key, value in settings_mod._flatten(patch).items():
            if key not in settings_mod.VALID_KEYS:
                return f"{key} is not a setting."
            _clean, err = settings_mod._validate(key, value, current)
            if err:
                return err
        store.update(patch, source="window")
        return ""

    def prefs(self) -> dict:
        view = panels.prefs_schema(self._prefs_store().get())
        view["sample"] = self.fake or self.settings is None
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
                rec = HKconflicts.record(js=v["js"], slot=k.split(".", 1)[1], current=before.get("hotkeys") or {})
                if not rec.get("ok"):
                    return {"ok": False, "changed": False, "cancelled": bool(rec.get("cancelled")),
                            "message": rec.get("message") or "That key cannot be used.", "prefs": self.prefs()}
                changes[k], note = rec["value"], rec.get("message") or ""
        why = self.save_settings(store, changes)
        changed = store.get() != before
        if changed:
            self.bump("settings")
        return {"ok": not why, "changed": changed, "message": note if changed else (why or "Nothing to change."),
                "prefs": self.prefs()}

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
