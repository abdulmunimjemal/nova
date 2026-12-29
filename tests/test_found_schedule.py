"""Found by a break-it pass: what runs on its own later is set up by the user only (run_schedule_tool's own rule).
A turn that did not come from the user (another program over MCP, a page or an email the model read) must not be able
to switch such a request back on or move when it runs."""
from datetime import datetime
from types import SimpleNamespace

import pytest

from novakit.assistant import schedule as S
from novakit.core.types import Origin, Turn
from novakit.brain import tools
from novakit.core.store import Store


@pytest.fixture
def paused_request(tmp_path):
    s = S.Schedules(Store(tmp_path / "nova.db"), lambda *a: None, clock=lambda: datetime(2026, 12, 20, 6, 0),
                    zone=lambda: "Asia/Dubai")
    b = SimpleNamespace(schedules=s, turn=Turn(Origin.VOICE), task_words=lambda: "post my standup to Slack every morning")
    add = {"action": "add", "title": "Standup", "do": "Post my standup to Slack.", "times": ["09:00"]}
    assert tools.BrainToolsMixin.run_schedule_tool(b, add).startswith("Scheduled.")
    assert tools.BrainToolsMixin.run_schedule_tool(b, {"action": "pause", "id": 1}).startswith("Changed.")
    b.turn = Turn(Origin.AGENT)                       # from here on: not the user's turn
    return s, b


def test_a_turn_not_from_the_user_cannot_resume_a_paused_request(paused_request):
    s, b = paused_request
    out = tools.BrainToolsMixin.run_schedule_tool(b, {"action": "resume", "id": 1})
    assert out.startswith("Refused") and s.get(1)["paused"]


def test_a_turn_not_from_the_user_cannot_move_when_a_request_runs(paused_request):
    s, b = paused_request
    out = tools.BrainToolsMixin.run_schedule_tool(b, {"action": "update", "id": 1, "times": ["06:01"]})
    assert out.startswith("Refused") and s.get(1)["times"] == ["09:00"]
