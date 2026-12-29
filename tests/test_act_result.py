"""The act result as a value: the code around the hands reads its status, the model reads the same text as before."""
import types

import pytest

from novakit.hands import act_result
from novakit.hands.act_result import DONE, DRY, ActResult, combine, note
from novakit.hands.act_state import STOP, ActRun

VIEW = "App: Notes | window: Shopping\n  n1 text field 'Body'"


def test_the_model_reads_the_words_it_read_before():
    r = ActResult("done", "clicked n1; typed into n1", DONE, VIEW)
    assert r.text() == str(r) == "Done: clicked n1; typed into n1\n\nNow:\n" + VIEW
    assert ActResult("dry", "would click n1", DRY, "").text() == "Dry run, nothing was sent: would click n1\n\nNow:\n"
    assert note("not_run", "Nothing ran: no steps.").text() == "Nothing ran: no steps."


def test_lines_added_after_the_run_go_where_they_went_before():
    r = ActResult("done", "drew 3 strokes", DONE, VIEW)
    assert r.with_cut("2 strokes left out").text() == "Done: drew 3 strokes; 2 strokes left out\n\nNow:\n" + VIEW
    assert note("done", "Done: drew").with_cut("cut").text() == "Done: drew\ncut"
    settled = r.with_line("Nothing changed on screen.").with_view("App: Notes | window: x")
    assert settled.text() == "Done: drew 3 strokes\nNothing changed on screen.\n\nNow:\nApp: Notes | window: x"
    assert r.with_tail("\n\nNotes tip").text().endswith(VIEW + "\n\nNotes tip")


@pytest.mark.parametrize("status, failed", [("done", False), ("dry", False), ("drawn", False), ("failed", True),
                                            ("stopped", True), ("not_run", True), ("refused", True),
                                            ("needs_yes", True)])
def test_only_a_result_that_did_everything_lets_the_next_steps_run(status, failed):
    r = ActResult(status, "x")
    assert r.failed is failed and r.ok is (status == "done")


def test_an_unknown_status_is_refused():
    with pytest.raises(ValueError):
        ActResult("probably fine", "x")


def test_streamed_batches_read_as_one_call_and_keep_the_first_failure():
    a = ActResult("done", "clicked w1", DONE, "view 1")
    b = ActResult("failed", "could not click w2", DONE, "view 2")
    c = note("not_run", "Not run: the remaining 1 step (an earlier step failed or the task was stopped).")
    r = combine([a, b, c], skipped=1)
    assert r.status == "failed" and r.view == "view 2"
    assert r.text() == ("Done: clicked w1; could not click w2; Not run: the remaining 1 step (an earlier step failed or "
                        "the task was stopped).; skipped 1 repeated step\n\nNow:\nview 2")
    assert combine([a]) is a
    assert combine([note("stopped", "Stopped: Esc."), a]).text() == "Stopped: Esc.; clicked w1\n\nNow:\nview 1"


def test_the_model_gets_text_and_other_results_pass_unchanged():
    blocks = [{"type": "text", "text": "x"}]
    assert act_result.as_text(ActResult("done", "ok", DONE, "")) == "Done: ok\n\nNow:\n"
    assert act_result.as_text(blocks) is blocks and act_result.as_text("plain") == "plain"


@pytest.mark.parametrize("line", ["could not find the Save button", "Save is gone", "the app said fine"])
def test_a_step_that_missed_marks_the_batch_whatever_it_says(line):
    run = ActRun(types.SimpleNamespace(mode="drive"), "Notes")
    run.next("clicked n1")
    assert not run.broke
    run.miss(line)
    assert run.broke and run.log == ["clicked n1", line]
    other = ActRun(types.SimpleNamespace(mode="drive"), "Notes")
    assert other.stop(line) == STOP and other.broke
