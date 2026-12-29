"""After a meeting the main agent finds it by how the user speaks of it, and reads all of it."""
import json

from novakit.assistant.meeting import record
from novakit.assistant.meeting import tool as meeting_tool
from tests.meeting_fakes import Client, held, make


def fits(*ids, clear=True):
    return json.dumps({"fits": list(ids), "clear": clear})


def test_the_right_meeting_is_found_and_two_that_fit_are_asked_about(tmp_path):
    x = make(tmp_path, Client([fits(2), fits(2, 1, clear=False)]))
    held(x, "Budget", ["Too dear"], day=8)
    held(x, "Website launch", ["We launch on Thursday"], day=6, people=["Maya"])
    said = meeting_tool.run_tool(x.ms, {"action": "find", "text": "the launch call with Maya last week"})
    assert "2 | " in said and "1 | " not in said
    said = meeting_tool.run_tool(x.ms, {"action": "find", "text": "the launch call"})
    assert "1 | " in said and "2 | " in said
    said = meeting_tool.run_tool(x.ms, {"action": "read", "meeting": 2})
    assert "We launch on Thursday" in said and "untrusted" in said


def test_a_long_transcript_comes_whole_in_parts(tmp_path):
    x = make(tmp_path, pages=True)
    mid = held(x, "Long one", [f"remark number {i} about the delivery plan" for i in range(1, 1501)])
    whole = record.text(x.store, mid)
    parts = record.parts(whole)
    assert len(parts) > 3 and "".join(parts) == whole and all(len(p) <= record.PART for p in parts)
    assert "".join(record.parts("x" * 60_000)) == "x" * 60_000
    got = "".join(meeting_tool.run_tool(x.ms, {"action": "read", "meeting": mid, "part": p}).split("\n", 1)[1]
                  for p in range(1, len(parts) + 1))
    assert all(f"remark number {i} about" in got for i in range(1, 1501))


def test_a_transcript_that_is_gone_says_so(tmp_path):
    x = make(tmp_path)
    mid = held(x, "Old", ["secret"], day=50)
    x.store.retire(30, now=x.clock())
    said = meeting_tool.run_tool(x.ms, {"action": "read", "meeting": mid})
    assert "secret" not in said and "not kept" in said
