"""Which part of Nova's memory a note from another agent belongs in, by the model on this Mac."""
from __future__ import annotations

SECTIONS = {"The owner: who they are, what they like or want": "user", "Another person": "people",
            "A project, a company or their work": "projects", "How an agent should do its own job, or anything else": None}
QUESTION = {"about": ("What is this note about?", list(SECTIONS))}


class Sorter:
    """sorter(note) -> "user", "people", "projects" or None. Each note is asked about once."""

    def __init__(self, decider):
        self.decider, self._known = decider, {}

    def __call__(self, note: str) -> str | None:
        if note not in self._known:
            ask = self.decider.ask_choice(f'A note an agent kept: "{note[:600]}"', QUESTION)
            got = ask.wait(5.0) if ask is not None else None
            if not got:
                return None
            self._known[note] = SECTIONS[max(got["about"], key=got["about"].get)]
        return self._known[note]
