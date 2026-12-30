"""The Outbox: the one way a line Nova says on its own reaches the voice or the screen.

offer(say) asks the speak gate (gate.decide) with a Presence snapshot of this moment, then does what every speaking
path used to copy for itself: speak, or show it (caption and banner) and, for what waits for the user, keep it for
when they next talk; when spoken, a [notice] pair in the conversation, the archive, and listening for their answer.
The rule of each kind (gate.DEFAULT_RULES) says which of these apply.
"""
from __future__ import annotations

import time

from novakit.core.log import log
from novakit.platform.mac.notify import notify
from novakit.speech.gate import DEFAULT_POLICY, Decision, Say, SayKind, SpeakPolicy, decide


def notice_say(notice: dict) -> Say:
    """A notice from the proactive checks, as a line to offer or show."""
    title, body = notice.get("title") or "", notice.get("body") or ""
    spoken = notice.get("spoken") or body
    return Say(spoken, SayKind.NOTICE, title=f"Nova: {title or 'Update'}", body=body or spoken, caption=title or spoken,
               context=f"{title}: {body}", meta={**(notice.get("meta") or {}), "notice_id": notice.get("id")})


class Outbox:
    def __init__(self, nova, policy: SpeakPolicy = DEFAULT_POLICY):
        self.nova, self.policy = nova, policy

    def decision(self, say: Say) -> Decision:
        return decide(say, self.nova.presence(), self.policy)

    def quiet_for(self, say: Say) -> bool:
        """Would this line be held back now? (a scheduled request waits, a guide's end starts no turn)"""
        return self.decision(say) != "speak"

    def offer(self, say: Say) -> Decision | None:
        if not say.text:
            return None
        d = self.decision(say)
        if d == "speak":
            self.speak(say)
        else:
            self.show(say, keep=d == "hold")
        return d

    def show(self, say: Say, keep: bool = False) -> None:
        n, rule = self.nova, self.policy.rules[say.kind]
        log(f"  ({say.kind.value}, shown, not spoken) {say.text}")
        if rule.banner != "never":
            notify(say.title or "Nova", (say.body or say.text)[:240])
        n.overlay.caption((say.caption or say.text)[:60])
        if keep:
            n.pending_notices.append({"title": say.caption or "Reminder", "body": say.body or say.text, "meta": say.meta})

    def speak(self, say: Say) -> None:
        n, rule = self.nova, self.policy.rules[say.kind]
        log(f"  [{say.kind.value}] {say.text}")
        if rule.banner == "always":
            notify(say.title or "Nova", (say.body or say.text)[:180])
        before = getattr(n, "ui_state", "sleeping")
        n.overlay.state(rule.mood)
        try:
            n._say(say.text)
        except Exception:
            self.rest(before)
            raise
        if not rule.noted:
            self.rest(before)
            return
        h = n.brain.history
        if not h or h[-1]["role"] == "assistant":
            h.append({"role": "user", "content": [{"type": "text", "text":
                      f"[notice] (you said this on your own) {say.context or say.text}"}]})
        h.append({"role": "assistant", "content": [{"type": "text", "text": say.text}]})
        if rule.archive_as == "nova":
            n.brain.archive("nova", say.text)
        else:
            n.brain.archive("event", f"[{say.kind.value}] {say.text}", say.meta or None)
        if getattr(n, "paused", False):
            self.rest(before)                     # "listening is paused" never shows a listening face
        else:
            n.after_own_words()

    def rest(self, before: str = "") -> None:
        """End the face of something Nova said or did on its own: back to the running task's, else listening while
        it still listens, else asleep. `before` is the face it had when this began."""
        n = self.nova
        if getattr(n, "busy", False):
            n.overlay.state(before if before in ("thinking", "acting") else "thinking")
            return
        listens = not getattr(n, "paused", False) and (
            getattr(n, "awake_until", 0) > time.time() or getattr(n, "listening_active", lambda: False)())
        if not listens and getattr(n, "listener", None) is not None:
            n.listener.show_level = False
        n.overlay.state("listening" if listens else "sleeping")
