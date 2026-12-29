"""Opening apps and links for the person: how, where, and what to do when the app is on another screen."""
import time
from novakit.hands import computer
from novakit.hands import apps
from novakit.hands import displays as displays_mod
from novakit.hands import opener
from novakit.hands import wire as handswire


class ToolsOpen:
    """Opening apps and links for the person: how, where, and what to do when the app is on another screen."""

    def _open_mode(self) -> str:
        """The hands' input mode for opening: drive (the app comes forward, the user watches Nova work), background
        (opens without taking focus), dry_run (only says what it would open) or guide (never opens)."""
        try:
            handswire.wire(self)                    # the hands settings, so the mode is the current one
        except Exception:
            pass
        return str(getattr(self.fast, "mode", "drive") or "drive")

    def _open_app(self, app: str):
        """open_app through opener (Freefall OpenTarget): installed apps by name or translated name, never a path
        or a program. Drive brings it forward and checks it is in front; Background opens it without focus."""
        if not app:
            return "open_app needs an app name."
        mode = self._open_mode()
        if mode == "guide":
            return "Refused: guide mode never acts. Tell the user which app to open."
        res = opener.open_target(app, activate=(mode == "drive"), dry_run=(mode == "dry_run"), apps_only=True)
        if not res.get("ok"):
            why = {"open_not_found": "no app has that name on this Mac", "open_timeout": "it did not open within 5 s"
                   }.get(str(res.get("error")), str(res.get("error") or "it did not open"))
            return f"Could not open {app}: {why}. Use the exact app name, or spotlight to find it."
        shown = res.get("name") or app
        if res.get("dry_run"):
            return f"Dry run: would open {shown}."
        if mode != "drive":
            return f"Opened {shown} in the background (input mode {mode}); it was not brought forward."
        pid = res.get("pid")
        t_end = time.monotonic() + 8.0              # a cold start (Excel, Word) takes seconds to come forward
        while time.monotonic() < t_end:             # Freefall _app_check: the opened app must be in front
            if not pid or apps.front_app().get("pid") == pid:
                break
            time.sleep(0.05)
        if pid and apps.front_app().get("pid") != pid:
            self.fast.front(pid)
            time.sleep(0.15)
        front = (computer.front_window() or {}).get("app", "")
        if pid:
            in_front = apps.front_app().get("pid") == pid and apps.is_active(pid)
        else:
            in_front = front.lower() in (shown.lower(), app.lower().removesuffix(".app"))
        if in_front and pid and not apps.has_window(pid):
            self.fast.last_pid, self.fast.last_app, self.fast.last_mode = pid, shown, "ax"
            return (f"{shown} is in front but has no window open. Press cmd+n for a new window, then look at "
                    f"{shown} before typing.")
        if not in_front:
            return (f"{shown} is starting but not in front yet ({front or 'another app'} is). Do not open it again: "
                    f"wait a second, then see {shown}.")
        time.sleep(0.1)
        note = ""
        if str((computer.front_window() or {}).get("title") or "") == "Open":
            note = (" It shows its Open window (a file browser). For a new document press cmd+n (a theme or template "
                    "picker may follow: press return for the selected one); to open a file, pick it there.")
        return f"Opened {shown}; it is in front.{note}\n" + self.fast.see(shown)

    def _open_link(self, url: str):
        """A link the safety check accepted: web links and mail drafts through opener, app links (System
        Settings panes, slack:, zoommtg: ...) with the same open, both without focus outside Drive."""
        mode = self._open_mode()
        if mode == "guide":
            return "Refused: guide mode never acts. Tell the user where to go."
        scheme = url.split(":", 1)[0].lower()
        kind = "draft" if scheme == "mailto" else "url"
        if mode == "dry_run":
            return f"Dry run: would open {url}."
        if scheme in ("http", "https", "mailto"):
            res = opener.open_target(url, activate=(mode == "drive"))
            err = None if res.get("ok") else str(res.get("error") or "open_failed")
        else:
            err = opener.perform({"kind": kind, "url": url}, activate=(mode == "drive"))
        if err:
            return f"Could not open {url}: {err}."
        what = "a mail draft (nothing is sent)" if kind == "draft" else url
        return f"Opened {what}" + ("." if mode == "drive" else " in the background.")

    # -------------------------------------------------------- tools
    def _front_app_elsewhere(self, index) -> str:
        """look was pointed at a monitor the front app is not on: say where it is, so the model does not
        decide the app is gone (Haiku looked at the laptop screen while Chrome was on the big monitor)."""
        try:
            app = self.front_app_name()
            for w in displays_mod.screen_layout().get("windows") or []:
                if w and w[0] == app:
                    k = (w[2] or {}).get("index")
                    if k and k != index:
                        return (f" {app} is not on this monitor: it is on monitor {k}. "
                                f"Call look with display {k} (or leave display out) to see it.")
                    return ""
        except Exception:
            pass
        return ""
