"""Check updates are spoken only while the user is at the Mac, never in calls or quiet hours."""
import pytest

from novakit.assistant import proactive as p


@pytest.mark.parametrize("ctx,want", [({}, "speak"), ({"speak_updates": False}, "notify"), ({"in_meeting": True}, "notify"),
                                      ({"quiet_hours": True}, "notify"), ({"user_active": False}, "notify")])
def test_update_channel(ctx, want):
    n = {"kind": "update", "urgency": "normal", "spoken": "x", "context": {"user_active": True, "speak_updates": True, **ctx}}
    assert p.suggest_channel(n) == want
