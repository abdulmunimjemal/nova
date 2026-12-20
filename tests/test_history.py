"""Task history (novakit/brain/memory/history.py): six clocks per action, the live step list, typed and dry-run requests,
saving and replay. Offline: fake clocks and a fake Nova, no model calls, no input."""
import json
import os
import stat
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from novakit.brain.memory import history  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t

    def tick(self, s):
        self.t += s


def make(tmp_path, settings=None):
    c = Clock()
    return history.History(tmp_path / "h" / "tasks.jsonl", settings=settings, clock=c, wall=lambda: 1_700_000_000.0), c


def test_six_clocks_from_one_action(tmp_path):
    h, c = make(tmp_path)
    h.begin("Open the deck")
    h.mark_frame()                       # screenshot taken
    c.tick(0.05)
    rec = h.request_started()            # request goes out
    c.tick(0.10)
    h.stream_headers()                   # first byte back
    c.tick(0.30)
    h.tool_block_start("b1", "act")      # the model starts writing the action
    c.tick(0.02)
    h.tool_block_stop("b1")
    h.request_finished()
    tok = h.tool_started("act", {"action": "click", "target": "e14"})
    c.tick(0.01)
    h.mark_posted()
    c.tick(0.20)
    h.mark_settled()
    h.tool_finished(tok, "Clicked e14.")
    c.tick(0.04)
    h.request_started()                  # the next request carries the result back: feedback ends
    t = h.end("done")
    assert rec["turn"] == 1
    row = t["actions"][0]
    clocks = row["clocks"]
    assert set(clocks) >= {"observation", "transport", "inference", "dispatch", "app_response", "feedback", "total"}
    assert clocks["observation"] == 50.0
    assert clocks["app_response"] == 200.0
    assert clocks["feedback"] == 40.0
    assert t["state"] == "done" and t["duration"] > 0
    table = history.timing_table(t["actions"])
    assert "app" in table and "680" in table


def test_live_step_list_and_failed_outcome(tmp_path):
    h, c = make(tmp_path)
    h.begin("Tell Sara")
    tok = h.tool_started("see", {"app": "Slack"})
    live = h.live()
    assert live["title"] == "Tell Sara" and live["steps"][0]["status"] == "active"
    h.tool_finished(tok, "Slack window: ...")
    tok = h.tool_started("act", {"action": "click", "target": "e9"})
    h.tool_finished(tok, "Error: no element e9")
    t = h.end("done")
    assert [s["status"] for s in t["steps"]] == ["done", "failed"]
    assert t["state"] == "failed"
    assert h.live() is None


def test_typed_text_is_not_stored_unless_allowed(tmp_path):
    h, _ = make(tmp_path)
    h.begin("Reply")
    tok = h.tool_started("act", {"steps": [{"do": "type", "id": "e5", "text": "my secret words"},
                                            {"do": "insert", "text": "more secret"}]})
    h.tool_finished(tok, "Typed.")
    t = h.end()
    blob = json.dumps(t)
    assert "my secret words" not in blob
    assert "more secret" not in blob
    assert "15 characters" in blob
    assert [s["text"] for s in t["steps"]] == ["Type 15 characters into e5", "Type 11 characters"]


def test_saved_file_is_private_trimmed_and_searchable(tmp_path):
    class S:
        def get(self):
            return {"history": {"enabled": True, "keep_tasks": 10, "keep_typed_text": False}}
    h, _ = make(tmp_path, settings=S())
    for i in range(14):
        h.begin(f"Task number {i}")
        h.end()
    assert stat.S_IMODE(os.stat(h.path).st_mode) == 0o600
    tasks = h.tasks()
    assert len(tasks) == 10 and tasks[0]["title"] == "Task number 13"
    assert [t["title"] for t in h.tasks(query="number 12")] == ["Task number 12"]
    assert h.get(tasks[0]["id"])["title"] == "Task number 13"


def test_history_off_saves_nothing(tmp_path):
    class S:
        def get(self):
            return {"history": {"enabled": False}}
    h, _ = make(tmp_path, settings=S())
    h.begin("Anything")
    h.end()
    assert not h.path.exists()


def test_typed_marker_matches_once(tmp_path):
    h, _ = make(tmp_path)
    h.expect_typed("Open  the deck", dry_run=True)
    assert h.take_typed("Hey Nova, open the deck") == {"dry_run": True}
    assert h.take_typed("open the deck") is None


class FakeBrain:
    def __init__(self):
        self.ran = []
        self.archived = []
        self.settings = None
        self.fast = None
        self.keys = None

    def archive(self, role, text, meta=None):
        self.archived.append((role, text))

    def _stream(self, out, result, cancel):
        return None

    def run_tool(self, name, inp):
        self.ran.append(name)
        return f"{name} done."


class FakeNova:
    def __init__(self):
        self.brain = FakeBrain()

    def converse(self, user_content, t_heard=None):
        self.brain.archive("user", "open the deck")
        self.brain.run_tool("see", {"app": "Keynote"})
        self.brain.run_tool("act", {"action": "click", "target": "e1"})
        self.seen_content = user_content
        return "spoke"


def test_instrument_dry_run_blocks_actions_but_allows_reading(tmp_path):
    nova = FakeNova()
    h = history.History(tmp_path / "t.jsonl")
    history.instrument(nova, h)
    h.expect_typed("open the deck", dry_run=True)
    # the title comes from the archived user text; archive happens inside converse in this fake, so seed it
    nova.brain.archive("user", "open the deck")
    nova.converse([{"type": "text", "text": "open the deck"}])
    assert nova.brain.ran == ["see"]                         # act was not run
    assert any(history.DRY_RUN_NOTE in b.get("text", "") for b in nova.seen_content)
    t = h.tasks()[0]
    assert t["mode"] == "dry run" and t["source"] == "typed"


def test_instrument_live_run_and_silent_discard(tmp_path):
    nova = FakeNova()
    h = history.History(tmp_path / "t.jsonl")
    history.instrument(nova, h)
    nova.converse([{"type": "text", "text": "open the deck"}])
    assert nova.brain.ran == ["see", "act"]
    assert h.tasks()[0]["mode"] == "live"
    nova2 = FakeNova()
    nova2.converse = lambda content, t_heard=None: "silent"
    h2 = history.History(tmp_path / "t2.jsonl")
    history.instrument(nova2, h2)
    nova2.converse([{"type": "text", "text": "hmm"}])
    assert h2.tasks() == []


def test_replay_text_and_cli(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("NOVA_DATA_DIR", str(tmp_path))
    h = history.History()
    h.begin("Open the Q3 deck")
    h.end()
    rec = h.tasks()[0]
    assert "Open the Q3 deck" in history.replay_text(rec)
    assert history.main(["list"]) == 0
    assert "Open the Q3 deck" in capsys.readouterr().out
