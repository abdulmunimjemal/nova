"""The first talk: after setup Nova starts the conversation itself. What it found on this Mac and what is still open are
facts; the model leads the talk with them, as it likes. It can come back to it any time (the get_to_know tool)."""
from __future__ import annotations

from novakit.core import user as user_profile

GUIDE = """How this talk goes:
- It is a conversation, not a form. One short question at a time; listen, react, and follow what they care about.
- Begin with a hello and, in two sentences at most, the most useful things you can do for them, with what you found in mind.
- Find out what they do and what they want off their hands. Then set up what they say yes to at once with your tools, and tell them it is done.
- Clear up what the facts leave open, when it matters for helping them (which account is for what, who is who, what not to touch).
- If you have not learned their voice, offer it once, so that other people, calls and videos are not answered as if they were {user}. It is optional, and takes no reading aloud: what they said in this talk is enough. Only after a yes: voice_id learn.
- What they tell you is remembered for you after the talk; when they ask you to remember something, use remember.
- Nothing is required. When they have had enough or ask for something else, leave the talk and do that."""


def brief(facts: list[str], began: bool) -> str:
    """What the model gets. began: Nova opens the talk now, nobody has spoken yet."""
    head = ("[first talk] {User} has just finished setting you up and has said nothing yet. You speak first."
            if began else "[first talk]")
    return user_profile.fill(head + "\nWhat is known so far:\n" + "\n".join(f"- {f}" for f in facts if f) + "\n\n" + GUIDE)
