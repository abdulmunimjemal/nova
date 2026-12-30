"""Overlay helpers: StateTap sends every overlay state to the Nova window and menu bar too; NullOverlay stands in
when there is no overlay."""



class StateTap:
    """Wraps the overlay so every state change also reaches the Nova window and menu bar."""
    def __init__(self, overlay, on_state):
        self._o, self._on_state = overlay, on_state

    def state(self, name):
        self._o.state(name)
        try:
            self._on_state(name)
        except Exception:
            pass

    def __getattr__(self, name):
        return getattr(self._o, name)


class NullOverlay:
    def state(self, *_):
        pass

    level = caption = close = alarm = mode = voice = feel = look = show = state
