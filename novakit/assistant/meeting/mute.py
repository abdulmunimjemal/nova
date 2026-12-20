"""Is the user muted in the call? One control of the call's window says so, and the model finds it.

The model sees the window's controls once, picks the one that shows the state of the microphone, and is asked again only
when that control says something new. In between only that control is read, which costs nothing. No app's button names are
in the code."""
from __future__ import annotations

from novakit.hands import axread
from novakit.safety import redact

FIND = """You see the controls in the window of a video or voice call. Which one shows or switches the user's own microphone?
A control that offers to unmute means the user is muted now; one that offers to mute means they are not.
index: the number of that control, or -1 when none of them is it. muted: is the user muted now?"""
SCHEMA = {"type": "object", "properties": {"index": {"type": "integer"}, "muted": {"type": "boolean"}},
          "required": ["index", "muted"], "additionalProperties": False}
PRESSABLE = ("Button", "CheckBox", "MenuButton", "PopUpButton", "RadioButton")
ASKS = 8                      # questions to the model at most in one call
AGAIN_S = 15.0                # between two searches through the whole window


class Mute:
    """state: True, False, or None when it cannot be seen. ask(system, text, schema) -> dict | None.
    outline() lists the window as axread.outline does; words(element) reads one control again."""

    def __init__(self, ask, outline, words=axread.words_of):
        self.ask, self.outline, self.words = ask, outline, words
        self.state: bool | None = None
        self._control = None
        self._means: dict[str, bool] = {}           # what the control said -> muted
        self._left, self._next = ASKS, 0.0

    def look(self, now: float) -> bool | None:
        said = self.words(self._control) if self._control is not None else ""
        if said in self._means:
            self.state = self._means[said]
        elif said or now >= self._next:             # it says something new, or it has to be found
            self._next = now + AGAIN_S
            self._find()
        return self.state

    def _find(self) -> None:
        controls = [(el, w) for el, _, w in self.outline() if w.split(" ", 1)[0] in PRESSABLE][:300]
        known = next((c for c in controls if c[1] in self._means), None)
        if known is None and controls and self._left:
            self._left -= 1
            got = self.ask(FIND, redact.fence("CONTROLS", "\n".join(f"{i}: {w}" for i, (_, w) in enumerate(controls)), 20000),
                           SCHEMA)
            if got and 0 <= got["index"] < len(controls):
                known = controls[got["index"]]
                self._means[known[1]] = got["muted"]
        self._control = known and known[0]
        self.state = self._means[known[1]] if known else None
