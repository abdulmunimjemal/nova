"""Goals that take more than one sitting: progress notes on a task survive between sittings, and show gives them back."""
from types import SimpleNamespace

from novakit.brain import tools, tools_run
from novakit.core.store import Store


def _run(brain, **kw):
    inp = {"action": "", "id": 0, "title": "", "details": "", "status": "", "due": "", "note": ""}
    return tools.BrainToolsMixin.run_tasks_tool(brain, {**inp, **kw})


def test_notes_build_up_on_the_task_and_come_back_in_a_later_sitting(tmp_path):
    brain = SimpleNamespace(store=Store(tmp_path / "nova.db"))
    tid = int(_run(brain, action="add", title="Find a riding school", details="Near home, weekends").split()[2].rstrip(":"))
    assert _run(brain, action="note", id=tid, note="Searched two sites; one had no weekend classes") == f"Noted on task {tid}."
    _run(brain, action="note", id=tid, note="Next: call the second school")
    later = SimpleNamespace(store=Store(tmp_path / "nova.db"))         # another day, a new process
    shown = _run(later, action="show", id=tid)
    assert "Find a riding school" in shown and "Near home, weekends" in shown
    assert shown.index("no weekend classes") < shown.index("call the second school")


def test_notes_are_capped_and_bad_input_is_said_plainly(tmp_path):
    brain = SimpleNamespace(store=Store(tmp_path / "nova.db"))
    tid = int(_run(brain, action="add", title="Long job").split()[2].rstrip(":"))
    for i in range(tools_run.TASK_NOTES_KEPT + 5):
        _run(brain, action="note", id=tid, note=f"step {i} " + "x" * 400)
    lines = brain.store.get_task(tid)["details"].splitlines()
    assert len(lines) == tools_run.TASK_NOTES_KEPT and lines[-1].split(": ", 1)[1].startswith(f"step {tools_run.TASK_NOTES_KEPT + 4}")
    assert all(len(x.split(": ", 1)[1]) <= tools_run.TASK_NOTE_CHARS for x in lines)
    assert _run(brain, action="note", id=tid, note="  ") == "A note needs its text."
    assert _run(brain, action="show", id=999) == "There is no task 999."
