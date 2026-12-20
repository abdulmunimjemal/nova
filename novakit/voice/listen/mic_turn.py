"""Who has the microphone. While any other app records (a call, a dictation, a recorder), Nova's is closed and Apple's call
processing is off, so nothing of Nova's can disturb that app. It is taken back once the other app is done.

This follows the microphone itself and no judgement: on 20 Dec 2026 a call was judged "not a call", Nova kept its echo
cancellation running beside it, and the call had no sound. Two apps with call processing interrupt each other whenever
one of them starts it.

mine(app): that app records because Nova just worked in it for the user (a screen recording they asked for). They need Nova while
it runs, so it listens beside the app and may talk (ours).

wanted(): the user wants Nova to hear them all the same (the talk key is held, a meeting they asked Nova to follow): it
listens beside the other app then, without call processing."""
from __future__ import annotations

import threading
import time
from typing import Callable

BACK_S = 3.0          # the microphone has to be free this long: switching devices in a call is not the end of it
LOOK_S = 2.0          # the helper says when an app starts or stops recording; this is the look in case it did not


class MicTurn:
    def __init__(self, audio, other: Callable[[], str], wanted: Callable[[], bool], listen_beside: Callable[[], bool],
                 log=print, mine: Callable[[str], bool] = lambda app: False):
        self.audio, self.other, self.wanted, self.listen_beside, self.log = audio, other, wanted, listen_beside, log
        self.mine, self.started = mine, set()            # started: the apps that record for Nova's own work
        self.app = ""                      # the app that has the microphone now, "" when it is Nova's
        self._free_since: float | None = None
        self._wake = threading.Event()

    def look(self) -> None:
        """Something changed: look now, not at the next turn."""
        self._wake.set()

    @property
    def ours(self) -> bool:
        """The app that has the microphone records for Nova's own work."""
        return self.app in self.started

    def step(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        app = self.other()
        if app:
            if app != self.app:
                if self.mine(app):
                    self.started.add(app)
                self.log(f"  (the microphone is with {app}; " + ("Nova started that and listens beside it)" if app in self.started
                                                                 else "Nova's is closed)"))
            self.app, self._free_since = app, None
        elif self.app:
            self._free_since = self._free_since or now
            if now - self._free_since >= BACK_S and not self.audio.speaking:      # taking it back restarts the voice too
                self.log(f"  ({self.app} is done with the microphone)")
                self.app, self._free_since = "", None
                self.started.clear()
        self.audio.set_guest(bool(self.app), why=f"{self.app} has the microphone" if self.app else "the microphone is free")
        self.audio.open_mic(not self.app or self.ours or self.listen_beside() or self.wanted())

    def start(self) -> "MicTurn":
        def run():
            while True:
                try:
                    self.step()
                except Exception as e:
                    self.log(f"  (microphone turn: {type(e).__name__}: {e})")
                self._wake.wait(LOOK_S)
                self._wake.clear()
        threading.Thread(target=run, name="mic-turn", daemon=True).start()
        return self
