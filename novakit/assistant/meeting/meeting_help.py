"""Helping during a meeting: small questions to the model, the budget for them, and what to do when one fails."""
from __future__ import annotations

from novakit.assistant.meeting.context import FULL_TOKENS, clock
from novakit.assistant.meeting.pacing import PAUSES_S, RECAP


class MeetingHelp:
    """Helping during a meeting: small questions to the model, the budget for them, and what to do when one fails."""

    def small_question(self, system: str, content, schema: dict, max_tokens: int = 300) -> dict | None:
        """Something about the call besides help: who is there, what is shown. None when the model did not answer."""
        try:
            return self.model.ask(system, content, schema=schema, max_tokens=max_tokens).data
        except Exception as e:
            self.p.log(f"  (meeting question: {type(e).__name__})")
            return None

    def away_since(self) -> str:
        """For "catch me up": since the user last touched the window, three to twenty minutes. Read when the card starts,
        before the press itself counts as a touch."""
        gone = min(max(self.p.clock() - self.touched, 180.0), 1200.0)
        return f"{clock(max(0.0, self.now() - gone))} in the call"

    # ---- the model's state
    @property
    def over_budget(self) -> bool:
        return 0 < self.cfg["max_cost_usd"] <= self.model.usd

    @property
    def may_help(self) -> bool:
        """May something run that nobody asked for?"""
        return self.helping and self.left is None and not self.over_budget and self.p.clock() >= self._resume_at

    def worked(self, reply) -> None:
        self._asked_at, self._errors, self._resume_at = self.p.clock(), 0, 0.0
        if self.problem_code in ("model", "account"):
            self._problem("", "")
        if reply.prompt_tokens > FULL_TOKENS and len(self.context.blocks) > 3 and not self._shortening:
            self._shortening = True
            self.spawn(self._shorten)

    def _shorten(self) -> None:
        half = len(self.context.blocks) // 2
        try:
            r = self.model.ask(self.context.system(), self.context.older_half() + "\n\n" + RECAP, max_tokens=1500)
            self.context.shorten(r.text, half)
        except Exception as e:
            self.p.log(f"  (meeting summary: {type(e).__name__})")
        finally:
            self._shortening = False

    def failed(self, e: Exception) -> None:
        """A model call failed: automatic help rests. With a bad key or no credit it stays off in this meeting."""
        account = self.p.problem_of(e)
        self._resume_at = float("inf") if account else \
            self.p.clock() + PAUSES_S[min(self._errors, len(PAUSES_S) - 1)]
        self._errors += 1
        self._problem(account or "The model cannot be reached. The transcript goes on.", "account" if account else "model")

    def _problem(self, text: str, code: str) -> None:
        self.problem, self.problem_code = text, code

    def warm(self) -> None:
        """Reads the fixed part and the call into the provider's cache, so the next answer begins at once."""
        self._asked_at = self.p.clock()
        try:
            self.model.ask(self.context.system(), self.context.content("Answer with the one word: ready"), max_tokens=5)
        except Exception as e:
            self.failed(e)
