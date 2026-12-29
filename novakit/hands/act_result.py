"""What one act call did, as a value: the code around the hands reads its fields, the model reads its text.

Before this, the hands returned one string ("Done: clicked e3\\n\\nNow:\\n<view>") and every caller parsed Nova's own
words back out of it: a regex of failure phrases, "Not done yet", the "Now:" split. The text the model reads is the same
as before, word for word; only the code stopped reading it."""
from __future__ import annotations

from dataclasses import dataclass, replace

DONE = "Done: "
DRY = "Dry run, nothing was sent: "
STATUSES = (
    "done",        # every step ran
    "dry",         # dry run: planned, nothing sent
    "failed",      # a step broke off or did not do what it should (the steps before it ran)
    "stopped",     # the user or Esc stopped it
    "not_run",     # nothing ran: bad steps, the app is not there, a repeat, an old view
    "refused",     # a mode or a rule does not allow it
    "needs_yes",   # a step waits for a spoken yes
    "needs_user",  # the task is paused: the user enters a secret or answers a system prompt themselves (handoff.py)
    "drawn",       # the draw tool took the steps
)


@dataclass(frozen=True)
class ActResult:
    status: str
    body: str                     # what happened, as the model reads it
    lead: str = ""                # DONE, DRY or nothing: the head is lead + body
    view: str | None = None       # the app read again after the steps; None: no view goes back
    tail: str = ""                # after the view: the app's know-how, the screen after a click by position
    broke_at: int | None = None  # the index of the step the batch broke off at (None: it ran to the end)
    why: str = ""                 # why it broke off, when the ledger needs the reason: step_failed or no_change

    def __post_init__(self):
        if self.status not in STATUSES:
            raise ValueError(f"unknown act status {self.status!r}")

    @property
    def ok(self) -> bool:
        return self.status == "done"

    @property
    def failed(self) -> bool:
        """It did not do all it was asked: the next steps must not run blind."""
        return self.status not in ("done", "dry", "drawn")

    @property
    def head(self) -> str:
        return self.lead + self.body

    def text(self) -> str:
        return self.head + ("" if self.view is None else "\n\nNow:\n" + self.view) + self.tail

    __str__ = text

    def with_cut(self, cut: str) -> ActResult:
        """A part of the steps was left out before they ran (strokes over the limit)."""
        return replace(self, body=self.body + ("; " if self.view is not None else "\n") + cut)

    def with_line(self, line: str) -> ActResult:
        """A line about the outcome under the head (nothing changed on screen, what is new)."""
        return replace(self, body=self.body + "\n" + line)

    def with_view(self, view: str) -> ActResult:
        return replace(self, view=view)

    def with_tail(self, more: str) -> ActResult:
        return replace(self, tail=self.tail + more)


def note(status: str, text: str) -> ActResult:
    """A result that is only a sentence: nothing ran, a refusal, a wait for a yes."""
    return ActResult(status, text)


def combine(results: list[ActResult], skipped: int = 0) -> ActResult:
    """The batches of one streamed act call as one result: what each did, the newest view, the first failure."""
    if not results:
        raise ValueError("nothing to combine")
    if len(results) == 1 and not skipped:
        return results[0]
    parts = [r.body if r.lead == DONE else r.head for r in results]
    if skipped:
        parts.append(f"skipped {skipped} repeated step{'s' if skipped != 1 else ''}")
    views = [r.view for r in results if r.view]
    status = next((r.status for r in results if r.failed), results[0].status)
    first = results[0]
    return ActResult(status, "; ".join(p for p in parts if p), DONE if first.lead == DONE else "",
                     views[-1] if views else None)


def as_text(out):
    """A tool result as the model gets it: an ActResult becomes its text; anything else is left as it is."""
    return out.text() if isinstance(out, ActResult) else out
