"""Whose words the microphone heard in a call. On loudspeakers it hears the others too, and other people sit in the room.
Only counts words and asks voice ID: no model, no lists."""
from __future__ import annotations

from novakit.voice.listen.own_voice import own_share, word_count

ECHO_SHARE, ECHO_WORDS, ECHO_S = 0.7, 3, 8.0


def is_echo(text: str, t0: float, others: list[tuple[float, str]]) -> bool:
    """Is `text`, said at t0, what the others just said coming back? others: (when it ended, words), any clock."""
    if word_count(text) < ECHO_WORDS:
        return False
    near = [said for t, said in others if t >= t0 - ECHO_S]
    return own_share(text, near + [" ".join(near)]) >= ECHO_SHARE


def channel(text: str, t0: float, voice: str | None, others: list[tuple[float, str]]) -> str | None:
    """"me", "room" (voice ID is sure it is somebody else), or None: an echo, to be dropped."""
    if is_echo(text, t0, others):
        return None
    return "room" if voice == "other" else "me"
