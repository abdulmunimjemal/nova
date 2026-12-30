"""What is wrong right now (the red mascot, the menu, Settings), and how it clears again.

problem(key, message, cause=(vendor, code)) sets or clears one problem; keys are "brain", "decide", "voice", "live"
and a few of Nova's own. The cause is set for problems runtime_errors diagnosed (a refused key, no credit,
offline...), so they can clear on their own:

- Any working call to a company (runtime_errors.TRACKER.succeeded, heard through model_ok) clears every
  connection problem (offline, its servers failing) with that company, whichever call raised it, and the
  key, credit or country problem of the same kind of call.
- While an offline problem shows, a background thread tries a TCP connection to the company's host every
  PROBE_EVERY_S (runtime_errors.can_connect: no API call, no cost). When one opens, the offline problems for
  that company clear quietly and the log says "(back online)". The thread ends when no offline problem is
  left and never runs while everything is fine.
"""
from __future__ import annotations

import threading
import time

from novakit.brain import providers
from novakit.speech.gate import Say, SayKind
from novakit.brain.providers import keydoctor as kd
from novakit.brain.providers import runtime_errors
from novakit.core.log import log
from novakit.platform.mac.notify import notify

PROBE_EVERY_S = 10.0


class ProblemsMixin:
    probe_every = PROBE_EVERY_S
    probe_connect = staticmethod(runtime_errors.can_connect)     # (host, port) -> bool; tests swap it

    def _problem_state(self):
        """(problems, causes, lock). Built on first use, so a Nova made without __init__ (tests) works too."""
        d = self.__dict__
        if "_problems_lock" not in d:
            d["_problems_lock"] = threading.Lock()
        d.setdefault("_problems", {})
        d.setdefault("_problem_causes", {})
        return d["_problems"], d["_problem_causes"], d["_problems_lock"]

    def problem(self, key, message, speak=False, cause=None):
        """Keep the mascot red while anything is wrong; say serious ones once, even when asleep. `cause` is
        (vendor, keydoctor code) for a problem runtime_errors diagnosed, so it can clear on its own."""
        problems, causes, lock = self._problem_state()
        with lock:
            was, probe = self._set_problem(problems, causes, key, message, cause)
        self._announce(message, was, speak, probe)

    def model_failed(self, why, cause=None, asked=False):
        """The model could not answer a turn. `why` is the problem in plain words (a key, credit or connection
        problem), None when it is not known. Said once while it lasts, except to a person who asked: they hear
        it every time, or their request would just meet silence."""
        message = why or "I can't reach the model"
        was = self._problem_state()[0].get("brain")
        said = runtime_errors.TRACKER.say_once(why) if why else True
        self.problem("brain", message, speak=said or asked, cause=cause if why else None)
        if asked and message == was:            # already showing, so problem() stays quiet
            self.events.put(("offer", Say(message + ".", SayKind.PROBLEM)))

    def _set_problem(self, problems, causes, key, message, cause):
        """Under the lock: set or clear `key`; True as the second value when the probe thread must start."""
        was = problems.get(key)
        if message:
            problems[key] = message
            if cause:
                causes[key] = (runtime_errors.vendor_key(cause[0]), cause[1])
            else:
                causes.pop(key, None)
        else:
            problems.pop(key, None)
            causes.pop(key, None)
        probe = False
        if any(c[1] == kd.OFFLINE for c in causes.values()) and not self.__dict__.get("_probing"):
            self.__dict__["_probing"] = probe = True
        return was, probe

    def _show_alarm(self):
        """Send what is wrong now, read and sent in one go, so a slower thread never brings back a cleared alarm."""
        problems, _, lock = self._problem_state()
        with lock:
            try:
                self.overlay.alarm(next(iter(problems.values()), ""))
            except Exception:
                pass

    def _announce(self, message, was, speak, probe):
        if message != was:
            self._show_alarm()
            if message:
                log(f"  [problem] {message}")
                notify("Nova has a problem", message)
                if speak:
                    self.events.put(("offer", Say(message + ".", SayKind.PROBLEM)))
            elif was:
                log(f"  [fixed] {was}")
        if probe:
            threading.Thread(target=self._probe_offline, name="offline-probe", daemon=True).start()

    def _clear_problem_if(self, key, cause) -> bool:
        """Clear `key` only while it still has `cause` (a newer problem in its place stays). Quiet: no speech."""
        problems, causes, lock = self._problem_state()
        with lock:
            if causes.get(key) != cause:
                return False
            was, probe = self._set_problem(problems, causes, key, None, None)
        self._announce(None, was, False, probe)
        return True

    def model_ok(self, vendor, kind=None):
        """A call to `vendor` worked (runtime_errors.TRACKER.succeeded): clear its connection problems, whichever
        call raised them, and the problem of this `kind` of call ("brain", "decide", "voice", "live")."""
        v = runtime_errors.vendor_key(vendor)
        _, causes, lock = self._problem_state()
        with lock:
            hits = [(k, c) for k, c in causes.items()
                    if c[0] == v and (c[1] in runtime_errors.CONNECTION_CODES or k == kind)]
        for k, c in hits:
            self._clear_problem_if(k, c)
        if kind == "brain" and "setup" in self._problem_state()[0]:
            self.problem("setup", None)          # the model answers: what setup complained about is behind us

    def _probe_target(self, vendor):
        base = ""
        try:
            p = providers.settings_block({"provider": (self._settings().get("provider") or {})})
            if runtime_errors.vendor_key(p["name"]) == vendor:
                base = p["base_url"]
        except Exception:
            pass
        return runtime_errors.probe_target(vendor, base)

    def _probe_offline(self):
        """The probe thread: see the module docstring. Ends when no offline problem is left."""
        _, _, lock = self._problem_state()
        try:
            while True:
                time.sleep(self.probe_every)
                with lock:
                    offline = {k: c for k, c in self._problem_state()[1].items() if c[1] == kd.OFFLINE}
                    if not offline:
                        self.__dict__["_probing"] = False
                        return
                for vendor in sorted({c[0] for c in offline.values()}):
                    target = self._probe_target(vendor)
                    if target is None or not self.probe_connect(*target):
                        continue
                    cleared = [k for k, c in offline.items() if c[0] == vendor and self._clear_problem_if(k, c)]
                    if cleared:
                        log("  (back online)")
        except Exception as e:
            with lock:
                self.__dict__["_probing"] = False
            log(f"  (connection check stopped: {type(e).__name__})")
