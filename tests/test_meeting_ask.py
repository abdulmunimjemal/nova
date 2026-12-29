"""Questions about meetings that were held: the right meeting is found, the proof is real, and "not there" stays that."""
import json

from novakit.assistant.meeting import tool as meeting_tool
from tests.meeting_fakes import Client, held, make, prompt, until


def ask(x, text, mid=None):
    r = x.ms.handle({"do": "ask", "text": text, "meeting_id": mid})
    until(lambda: x.kinds("meeting.answer") and x.kinds("meeting.answer")[-1]["status"] in ("done", "failed"))
    last = x.kinds("meeting.answer")[-1]
    assert last["answer_id"] == r["answer_id"]
    return last


def test_one_meeting_is_read_whole_and_only_real_lines_are_proof(tmp_path):
    x = make(tmp_path, Client(["On Thursday, after the bank test.\n@@ 1:2, 1:99, 7:1"]))
    held(x, "Website launch", ["Hello all", "We launch on Thursday after the bank test"])
    got = ask(x, "When do we launch?", 1)
    assert got["text"] == "On Thursday, after the bank test." and got["status"] == "done"
    assert got["sources"] == [{"meeting_id": 1, "line_id": 2, "title": "Website launch", "t": 20}]
    assert len(x.client.calls) == 1 and "Hello all" in prompt(x.client.calls[0])
    assert not any("@@" in e["text"] for e in x.kinds("meeting.answer"))


def test_the_right_one_among_two_hundred_in_two_languages(tmp_path):
    def model(kw):
        said = prompt(kw)
        if "output_config" in kw:                                  # picks like a reader of the index would
            want = "الميزانية" if "الميزانية" in said.rsplit("QUESTION", 1)[1] else "scanner"
            return json.dumps({"meetings": [int(ln.split(" | ")[0]) for ln in said.splitlines() if want in ln and " | " in ln][:3] + [9999]})
        return "ok\n@@ " + ", ".join(f"{m}:1" for m in range(1, 203))
    x = make(tmp_path, Client(default=model))
    for i in range(200):
        held(x, f"Weekly {i}", [f"We talked about topic {i} and nothing else"], day=i + 2)
    warehouse = held(x, "Warehouse", ["The scanner is slow on two phones"])
    budget = held(x, "اجتماع الميزانية", ["الميزانية ثلاثة آلاف"])
    assert [s["meeting_id"] for s in ask(x, "What was wrong with the scanner?")["sources"]] == [warehouse]
    x.sent.clear()
    assert [s["meeting_id"] for s in ask(x, "كم كانت الميزانية؟")["sources"]] == [budget]
    assert "topic 7 " not in prompt(x.client.calls[-1])                # only what was picked is read


def test_not_there_stays_not_there(tmp_path):
    x = make(tmp_path, Client([json.dumps({"meetings": []}), "I do not find that in your meetings.\n@@ none"]))
    held(x, "A", ["one"]), held(x, "B", ["two"])
    got = ask(x, "What did we pay for the boat?")
    assert got["text"] == "I do not find that in your meetings." and got["sources"] == []
    assert "TRANSCRIPT" not in prompt(x.client.calls[1])


def test_a_question_the_model_does_not_get_fails_in_plain_words(tmp_path):
    x = make(tmp_path, Client([RuntimeError("offline")]))
    held(x, "A", ["one"])
    assert ask(x, "What?", 1) | {"answer_id": ""} == {"answer_id": "", "text": "", "status": "failed", "sources": [],
                                                      "error": "The model could not be reached. Try again."}


def test_the_running_meeting_can_be_asked_about(tmp_path):
    x = make(tmp_path, Client(default="Maya does it.\n@@ 0:1"), store="nothing")
    x.ms.call_started("zoom.us")
    x.ms.command("start")
    x.ms.m.wait_idle()
    x.ms.m.hearing.others("Maya writes the notes", x.clock(), x.clock() + 1)
    assert ask(x, "Who writes?", 0)["sources"][0]["line_id"] == 1


def test_a_long_transcript_gives_the_parts_that_matter(tmp_path, monkeypatch):
    monkeypatch.setattr("novakit.assistant.meeting.ask.WHOLE_CHARS", 3000)
    x = make(tmp_path, Client(default="Blue.\n@@ 1:150"))
    held(x, "A", [f"filler words number {i}" if i != 150 else "the cupboards are blue" for i in range(1, 301)])
    assert ask(x, "Which colour are the cupboards?", 1)["sources"]
    said = prompt(x.client.calls[0])
    assert "the cupboards are blue" in said and "number 160" in said and "number 20\n" not in said


def test_by_voice(tmp_path):
    x = make(tmp_path, Client(["On Thursday.\n@@ 1:1"]))
    held(x, "Website launch", ["Thursday it is"])
    said = meeting_tool.run_tool(x.ms, {"action": "ask", "text": "When do we launch?"})
    assert "On Thursday." in said and "Website launch 00:10" in said and "untrusted" in said
