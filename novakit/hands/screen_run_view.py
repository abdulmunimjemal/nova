"""What the screen run looks at: the work display, private apps and windows, other monitors, and the one-time disclosure."""
from __future__ import annotations

import time
from novakit.brain.decide import decide as decide_mod
from novakit.core.log import log
from novakit.hands import apps
from novakit.hands import capture as capture_mod
from novakit.hands import computer
from novakit.hands.displays import screen_layout
from novakit.platform.mac.notify import notify
from novakit.safety import disclosure as disclosure_mod
from novakit.hands.screen_run_base import openrouter_claude, view_app


class ScreenRunView:
    """What the screen run looks at: the work display, private apps and windows, other monitors, and the one-time disclosure."""

    @property
    def last_view(self):
        return getattr(self, "_last_view", "")

    @last_view.setter
    def last_view(self, value):
        self._last_view = value
        self.last_view_t = time.time()
        look = getattr(self, "_look_ahead", None)
        if look is not None and value:
            look(value)                          # its controls are judged while the model reads it

    def _cfg(self, group: str) -> dict:
        try:
            return dict(self.settings.snapshot().get(group) or {})
        except Exception:
            return {}

    def _fast_timeout(self) -> float:
        try:
            return float(self._cfg("fast_model").get("timeout_s") or decide_mod.TIMEOUT_S)
        except (TypeError, ValueError):
            return decide_mod.TIMEOUT_S

    def fast_model_id(self) -> str:
        """The fast model for quick judgments: the fast_model.model setting. On another provider, a default
        that provider does not serve falls back to the background model (the model stays swappable)."""
        m = str(self._cfg("fast_model").get("model") or decide_mod.DEFAULT_MODEL)
        vendor = getattr(getattr(self, "keys", None), "vendor", "anthropic")
        if vendor == "openrouter" and (alias := openrouter_claude(m)):
            return alias                                     # the same Claude model under OpenRouter's name
        if vendor != "anthropic" and m == decide_mod.DEFAULT_MODEL:
            s = self.settings.snapshot()
            return str(s.get("background_model") or s.get("model") or m)
        return m

    # ------------------------------------------------------------------ displays
    def _scale(self, did) -> float:
        if did not in self._scales:
            try:
                import Quartz
                mode = Quartz.CGDisplayCopyDisplayMode(did)
                self._scales[did] = (Quartz.CGDisplayModeGetPixelWidth(mode) / Quartz.CGDisplayModeGetWidth(mode)
                                     if mode is not None and Quartz.CGDisplayModeGetWidth(mode) else 1.0)
            except Exception:
                self._scales[did] = 2.0
        return self._scales[did]

    def work_display(self) -> dict | None:
        """The display Nova is working on: the front window's (where its steps land), else the target monitor.
        Re-read at most twice a second (the capture loop asks four times a second)."""
        now = time.monotonic()
        if now - self._work["at"] < 0.5 and self._work["d"]:
            return self._work["d"]
        try:
            fw = computer.front_window() or {}
            ds = computer._displays()
            d = next((x for x in ds if x["id"] == fw.get("display_id")), None) or self.computer.display
        except Exception:
            d = getattr(getattr(self, "computer", None), "display", None)
        if d:
            d = {**d, "scale": self._scale(d["id"])}
        self._work = {"at": now, "d": d}
        return d

    def target_attention(self, lay: dict | None = None) -> None:
        """Point look and pixel steps at the monitor the person is on (capture.display: by default the one the mouse is
        on, since with several monitors that is where they look while they talk)."""
        try:
            lay = lay or screen_layout()
            d = self.pick_display(lay) or lay.get("active")
            if d:
                self.computer.target_display_id(d["id"])
        except Exception:
            pass

    def pick_display(self, lay: dict) -> dict | None:
        """The monitor look and click_xy use: capture.display (the one under the pointer by default)."""
        mode = str(self._cfg("capture").get("display") or "pointer")
        ptr = None
        try:
            import Quartz
            p = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
            ptr = (p.x, p.y)
        except Exception:
            pass
        act = (lay or {}).get("active") or {}
        return capture_mod.pick_display(mode, (lay or {}).get("displays") or [], ptr, act.get("id"))

    # ------------------------------------------------------------------ privacy
    def _capture_cfg(self) -> dict:
        """capture.* plus whether Nova's own drawings stay in frames (drawing.visible_to_model, default on)."""
        c = self._cfg("capture")
        c["keep_drawings"] = bool(self._cfg("drawing").get("visible_to_model", True))
        return c

    def _filtering(self) -> bool:
        """Private mode or hidden apps are on: every picture goes through the privacy plan."""
        c = self._cfg("capture")
        return bool(c.get("private_app") or c.get("hidden_apps"))

    def private_why(self, app: str) -> str | None:
        """None when Nova may read `app`, else why not."""
        c = self._cfg("capture")
        return capture_mod.allows_app(app, c.get("private_app") or "", c.get("hidden_apps") or [])

    def front_app_name(self) -> str:
        try:
            return str(apps.front_app().get("name") or "")
        except Exception:
            return ""

    def visible_layout(self, lay: dict) -> dict:
        """screen_layout without the windows of apps Nova may not read (private mode, hidden apps)."""
        if not self._filtering():
            return lay
        lay = dict(lay)
        lay["windows"] = [w for w in lay.get("windows") or [] if not self.private_why(w[0])]
        return lay

    def private_view(self, view):
        """A text view, or None when it shows an app Nova may not read."""
        if not view:
            return view
        return None if self.private_why(view_app(view)) else view

    def on_other_monitors(self, app: str = "") -> str:
        """After reading one app: what is open on the other monitors, so that "not here" is not taken for "not there"."""
        lay = self.visible_layout(screen_layout())
        windows = [(f"{o}: {t}" if t else o, d, o) for o, t, d in lay.get("windows") or [] if d]
        here = next((d for _w, d, o in windows if o.lower() == app.lower()), None) or lay.get("active")
        there = [f"{w} (monitor {d['index']})" for w, d, _o in windows if here and d["index"] != here["index"]]
        return "\n\nOnly this app was read. Open on another monitor, which look shows: " + "; ".join(there) + "." if there else ""

    def other_monitors(self) -> list[tuple[int, bytes]]:
        """(number, picture) of every monitor but the one worked on, through the same privacy plan."""
        filtering, out = self._filtering(), []
        for comp in self.computer.others():
            try:
                jpeg = self.screenshot_private(comp) if filtering else comp.screenshot()
            except Exception as e:                    # nothing of it may be shown, or it cannot be captured now
                log(f"  (monitor {comp.display['index']} is not shown: {e})")
                continue
            out.append((comp.display["index"], jpeg))
        return out

    def screenshot_private(self, comp=None) -> bytes:
        """The look screenshot of the target monitor, or of `comp`'s, through the privacy plan (private mode fails closed)."""
        c, comp = self._cfg("capture"), comp or self.computer
        try:
            return capture_mod.screenshot(dict(comp.display), c, comp.size)
        except capture_mod.CaptureRefused:
            raise
        except Exception:
            if c.get("private_app"):
                raise capture_mod.CaptureRefused(f"Private mode: could not capture only {c['private_app']}, so "
                                                 "nothing is captured.")
            raise

    def disclose_once(self):
        if getattr(self, "_disclosed", False):
            return
        self._disclosed = True
        try:
            disclosure_mod.ensure_shown(self.store, notify, getattr(self.keys, "client", None),
                                        self.settings.get())
        except Exception:
            pass
