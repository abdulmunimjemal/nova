"""Live session: tools, check verifier, hand-off, barge-in and frame gating with fakes only.
No microphone, speakers, screen capture, network or real input."""
import queue
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from novakit.voice.live import frames  # noqa: E402
from novakit.voice.live.agent import (LIVE_PROMPT, LiveSession, nova_tool_specs, parse_probability, result_text,  # noqa: E402
                        tool_failed)
from novakit.voice.live.base import LiveEvent  # noqa: E402
from novakit.voice.live.fake import FakeLiveBackend  # noqa: E402

NOVA_TOOLS = [
    {"name": "see", "description": "Look", "input_schema": {"type": "object", "properties": {"find": {"type": "string"}}}},
    {"name": "act", "description": "Act", "input_schema": {"type": "object", "properties": {"steps": {"type": "array"}}}},
    {"name": "tasks", "description": "Tasks", "input_schema": {"type": "object", "properties": {}}},
    {"name": "show_window", "description": "x", "input_schema": {"type": "object"}},
    {"type": "computer_20250124", "name": "computer"},
]


def jpeg(change=False):
    a = np.full((200, 320), 90, np.uint8)
    if change:
        a[40:70, 100:140] = 250
    return frames.gray_jpeg(a)


class FakeAdapter:
    user_name = "Sam"

    def __init__(self):
        self.calls, self.users, self.said_ = [], [], []
        self.played, self.flushes, self.shown, self.states = [], 0, [], []
        self.mic: queue.Queue = queue.Queue()
        self.shot = jpeg()
        self.prob = 0.9
        self.handoff_gate = threading.Event()
        self.handoffs = []
        self.is_busy = False
        self.stop_flag = False
        self.job_stops = 0
        self.act_delay = 0.0

    def tools(self):
        return NOVA_TOOLS

    def run_tool(self, name, inp):
        self.calls.append((name, inp))
        if self.act_delay and name == "act":
            time.sleep(self.act_delay)
        if name == "see":
            return [{"type": "text", "text": "[3] button Send"}, {"type": "image", "source": {}}]
        if name == "act":
            return "Refused: ask first." if inp.get("refuse") else "Done."
        return "1. [open] buy milk"

    def user_said(self, text):
        self.users.append(text)

    def said(self, text):
        self.said_.append(text)

    def read_mic(self, timeout):
        try:
            return self.mic.get(timeout=timeout)
        except queue.Empty:
            return None

    def play(self, pcm, rate):
        self.played.append((len(pcm), rate))

    def flush_audio(self):
        self.flushes += 1

    def screenshot(self):
        return self.shot

    def caption(self, text):
        pass

    def show(self, text):
        self.shown.append(text)

    def state(self, s):
        self.states.append(s)

    def should_stop(self):
        return self.stop_flag

    def check(self, question, jpg):
        assert jpg
        return self.prob

    def busy(self):
        return self.is_busy

    def handoff(self, text):
        self.handoffs.append(text)
        self.handoff_gate.wait(3)
        return "All done, the report is open."

    def stop_job(self):
        self.job_stops += 1


def wait_for(pred, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def live():
    a = FakeAdapter()
    be = FakeLiveBackend(script=[])
    s = LiveSession(a, be, idle_gap_s=0.05)
    s.start()
    yield s, a, be
    s.stop()


def test_prompt_and_tools_never_name_the_vendor_model(live):
    s, a, be = live
    assert "Sam" in be.system and "Claude" not in be.system and "Nova" in be.system
    names = [t.name for t in be.tools]
    assert names[:3] == ["see", "act", "tasks"] and {"check", "say", "task"} <= set(names)
    assert "show_window" not in names and "computer" not in names
    assert "Claude" not in LIVE_PROMPT


def test_nova_tool_runs_and_answers(live):
    s, a, be = live
    be.call("see", {"find": "Send"}, "c1")
    assert wait_for(lambda: be.results)
    cid, name, res = be.results[0]
    assert (cid, name) == ("c1", "see") and res["ok"]
    assert "[3] button Send" in res["result"] and "screenshot taken" in res["result"]


def test_failed_tool_reports_not_ok(live):
    s, a, be = live
    be.call("act", {"steps": [{"id": 3}], "refuse": True}, "c1")
    assert wait_for(lambda: be.results)
    assert be.results[0][2]["ok"] is False


def test_repeated_call_never_runs_twice(live):
    s, a, be = live
    be.call("act", {"steps": [{"id": 3}]}, "same")
    assert wait_for(lambda: len(be.results) == 1)
    be.call("act", {"steps": [{"id": 3}]}, "same")       # a reconnect resends it
    assert wait_for(lambda: len(be.results) == 2)
    assert [c for c in a.calls if c[0] == "act"] == [("act", {"steps": [{"id": 3}]})]
    assert be.results[1][2] == be.results[0][2] and s.repeated_calls == 1


def test_cancelled_call_gets_no_answer(live):
    s, a, be = live
    a.act_delay = 0.3
    be.call("act", {"steps": []}, "c9")
    assert wait_for(lambda: "c9" in s._running)
    be.push(LiveEvent("tool_cancel", args={"ids": ["c9"]}))
    time.sleep(0.5)
    assert not be.results
    assert s._answered["c9"]["error"] == "cancelled"


def test_unknown_tool(live):
    s, a, be = live
    be.call("format_disk", {}, "c1")
    assert wait_for(lambda: be.results)
    assert be.results[0][2] == {"ok": False, "error": "unknown tool format_disk"}


def test_act_steps_capped_at_twelve(live):
    s, a, be = live
    be.call("act", {"steps": [{"id": i} for i in range(20)]}, "c1")
    assert wait_for(lambda: be.results)
    assert len(a.calls[-1][1]["steps"]) == 12


def test_check_yes_and_no(live):
    s, a, be = live
    be.call("check", {"question": "Is it open?"}, "c1")
    assert wait_for(lambda: be.results)
    assert be.results[0][2] == {"ok": True, "answer": "yes", "probability": 0.9}
    a.prob = 0.2
    be.call("check", {"question": "Is it open?"}, "c2")
    assert wait_for(lambda: len(be.results) == 2)
    assert be.results[1][2]["answer"] == "no"
    a.prob = None                                            # malformed verifier answer
    be.call("check", {"question": "?"}, "c3")
    assert wait_for(lambda: len(be.results) == 3)
    assert be.results[2][2]["ok"] is False


def test_check_without_screen(live):
    s, a, be = live
    a.shot = None
    be.call("check", {"question": "x"}, "c1")
    assert wait_for(lambda: be.results)
    assert be.results[0][2] == {"ok": False, "error": "no screen frame"}


def test_handoff_runs_in_background_and_reports_back(live):
    s, a, be = live
    be.call("task", {"op": "delegate", "text": "Write the weekly report from my notes and email it"}, "c1")
    assert wait_for(lambda: be.results)
    r = be.results[0][2]
    assert r["ok"] and r["state"] == "running" and a.handoffs
    # While the planner owns the turn, acting tools are refused; looking still works.
    be.call("act", {"steps": [{"id": 1}]}, "c2")
    be.call("see", {}, "c3")
    assert wait_for(lambda: len(be.results) == 3)
    by = {c: res for c, _, res in be.results}
    assert by["c2"]["ok"] is False and "busy" in by["c2"]["error"]
    assert by["c3"]["ok"]
    be.call("task", {"op": "delegate", "text": "another"}, "c4")
    assert wait_for(lambda: len(be.results) == 4)
    assert "busy" in be.results[3][2]["error"]
    a.handoff_gate.set()
    assert wait_for(lambda: be.texts)
    assert be.texts[0].startswith("[Nova note] Handed-over task #1 ended (done): All done")


def test_handoff_stop_and_status(live):
    s, a, be = live
    be.call("task", {"op": "delegate", "text": "long job"}, "c1")
    assert wait_for(lambda: be.results)
    be.call("task", {"op": "status"}, "c2")
    assert wait_for(lambda: len(be.results) == 2)
    st = be.results[1][2]
    assert st["delegated"]["state"] == "running" and "buy milk" in st["tasks"]
    be.call("task", {"op": "stop"}, "c3")
    assert wait_for(lambda: len(be.results) == 3)
    assert a.job_stops == 1
    a.handoff_gate.set()
    assert wait_for(lambda: be.texts)
    assert "(stopped)" in be.texts[0]


def test_handoff_refused_while_nova_busy(live):
    s, a, be = live
    a.is_busy = True
    be.call("task", {"op": "delegate", "text": "x"}, "c1")
    assert wait_for(lambda: be.results)
    assert be.results[0][2]["ok"] is False


def test_task_add_goes_to_nova_tasks(live):
    s, a, be = live
    be.call("task", {"op": "add", "text": "call the bank"}, "c1")
    assert wait_for(lambda: be.results)
    assert ("tasks", {"action": "add", "title": "call the bank"}) in a.calls


def test_say_shows_text(live):
    s, a, be = live
    be.call("say", {"text": "Look at the top right"}, "c1")
    assert wait_for(lambda: be.results)
    assert a.shown == ["Look at the top right"]


def test_user_turns_counted_once_per_utterance(live):
    s, a, be = live
    be.push(LiveEvent("transcript_in", text="send it"))          # Gemini-style chunks without a final flag
    be.push(LiveEvent("transcript_in", text=" now"))
    be.call("see", {}, "c1")                                     # the model reacts: the utterance is over
    be.push(LiveEvent("transcript_out", text="Sending."))
    be.push(LiveEvent("turn_complete"))
    assert wait_for(lambda: a.said_)
    assert a.users == ["send it now"] and a.said_ == ["Sending."]
    be.push(LiveEvent("transcript_in", text="yes", final=True))
    assert wait_for(lambda: len(a.users) == 2)


def test_audio_out_plays_and_barge_in_flushes(live):
    s, a, be = live
    be.push(LiveEvent("audio_out", audio=b"\x00\x01" * 100, rate=24000))
    assert wait_for(lambda: a.played)
    assert a.played[0] == (200, 24000)
    be.push(LiveEvent("activity", active=True))
    be.push(LiveEvent("interrupted"))
    assert wait_for(lambda: a.flushes >= 2)
    assert s.metrics.interrupts == 1


def test_mic_is_batched_and_sent():
    a = FakeAdapter()
    be = FakeLiveBackend(script=[])
    s = LiveSession(a, be, idle_gap_s=10)
    s.start()
    try:
        for _ in range(10):
            a.mic.put(np.zeros(512, np.float32))
        assert wait_for(lambda: be.audio_bytes >= 3200)       # 100 ms at 16 kHz, PCM16
    finally:
        s.stop()


def test_sleep_request_ends_the_session():
    a = FakeAdapter()
    be = FakeLiveBackend(script=[])
    s = LiveSession(a, be, idle_gap_s=10)
    s.start()
    a.stop_flag = True
    assert s.wait(2) and s.stop_reason == "asked to sleep"


def test_closed_connection_ends_the_session():
    a = FakeAdapter()
    be = FakeLiveBackend(script=[])
    s = LiveSession(a, be, idle_gap_s=10)
    s.start()
    be.close()
    assert s.wait(2) and "closed" in s.stop_reason


@pytest.mark.skipif(frames.Quartz is None, reason="needs Quartz")
def test_frames_are_change_gated_and_cropped():
    a = FakeAdapter()
    be = FakeLiveBackend(script=[])
    be.prefers_crops = True
    s = LiveSession(a, be)
    holder = [None]
    assert s.send_one_frame(holder) and be.frames[-1][1] == ""          # first frame: whole
    assert not s.send_one_frame(holder)                                  # nothing changed: skipped
    assert s.metrics.frames_skipped == 1
    a.shot = jpeg(change=True)
    assert s.send_one_frame(holder)
    f, note = be.frames[-1]
    assert "crop" in f.meta and note.startswith("Screen update: only the region")
    assert f.width < 320 and s.metrics.crops_sent == 1


@pytest.mark.skipif(frames.Quartz is None, reason="needs Quartz")
def test_keepalive_frame_after_idle():
    a = FakeAdapter()
    be = FakeLiveBackend(script=[])
    s = LiveSession(a, be, keepalive_s=60)
    holder = [None]
    s.send_one_frame(holder)
    be.idle_s = 61
    assert s.send_one_frame(holder)           # unchanged, but past the idle timer


def test_frame_gap_paces_by_activity():
    a = FakeAdapter()
    be = FakeLiveBackend(script=[])
    t = [1000.0]
    s = LiveSession(a, be, idle_gap_s=3.0, clock=lambda: t[0])
    assert s.frame_gap() == 3.0
    s.last_voice_t = t[0] - 0.5
    assert s.frame_gap() == 1.0


def test_helpers():
    assert parse_probability('{"probability": 0.7}') == 0.7
    assert parse_probability("```json\n{\"probability\": 1}\n```") == 1.0
    assert parse_probability('{"probability": 2}') is None
    assert parse_probability("yes") == 1.0 and parse_probability("maybe") is None
    assert tool_failed("Refused: no") and tool_failed("") and not tool_failed("Done.")
    assert result_text([{"type": "text", "text": "a"}]) == "a"
    specs = nova_tool_specs(NOVA_TOOLS)
    assert [t.name for t in specs] == ["see", "act", "tasks"]


def test_adapter_handoff_reads_last_reply():
    """NovaAdapter against a stand-in Nova object (no real Nova)."""
    from novakit.voice.live.agent import NovaAdapter

    class B:
        history = []
        user_turns = 0
        turn_from_user = False

        def tools(self):
            return NOVA_TOOLS

        def archive(self, *a):
            pass

    class N:
        brain = B()
        busy = False

        def converse(self, content):
            self.brain.history += [{"role": "user", "content": content},
                                   {"role": "assistant", "content": [{"type": "text", "text": "Report sent."}]}]

    ad = NovaAdapter.__new__(NovaAdapter)
    ad.nova, ad.brain, ad.live = N(), N.brain, {}
    assert ad.handoff("do the report") == "Report sent."
    assert "[handed over from the live voice session] do the report" in str(N.brain.history[0])


def test_the_adapter_finds_the_real_novas_helpers():
    """The real Nova object lives in novakit.app.runtime: the adapter gets the screenshot, image block, log and
    the user's name from novakit (it once imported nova.py again for them)."""
    from novakit.app import runtime
    from novakit.hands import displays
    from novakit.voice.live import agent
    m = agent.nova_module(object.__new__(runtime.Nova))
    assert m.screenshot_jpeg is displays.screenshot_jpeg and m.image_block is displays.image_block
    assert callable(m.log) and isinstance(m.USER_NAME, str)
