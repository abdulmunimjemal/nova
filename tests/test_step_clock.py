"""The screen step's clock: the line lists what really happened after the last input, in time order, and the brain
logs it once, when the call that answers the step's results is written. A fake clock: nothing sleeps."""
from novakit.hands.stepclock import StepClock


def clock_at(events):
    c = StepClock(clock=lambda: 0.0)
    for name, t in events:
        c.mark(name, t)
    return c


def test_the_line_splits_a_step_in_the_order_it_happened():
    c = clock_at([("acted", 10.0), ("page_wait", 10.2), ("view", 10.25), ("reacted", 10.3), ("settled", 11.0),
                  ("ready", 11.01), ("built", 11.012), ("sent", 11.013), ("first_out", 11.8), ("written", 12.1)])
    assert c.line() == ("  (step time in ms: page wait 200, view read 50, reaction 50, settled 700, results ready 10, "
                        "request built 2, sent 1, model 787, call written 300)")


def test_the_time_before_the_first_input_leads_the_line():
    c = clock_at([("begun", 0.1), ("acted", 1.0), ("view", 1.2), ("acted", 2.0), ("view", 2.1), ("ready", 2.2),
                  ("written", 3.0)])
    assert c.parts()[0] == ("before input", 1900)          # from the act call starting to its last input


def test_a_later_batch_restarts_the_step_at_its_own_input():
    c = clock_at([("acted", 1.0), ("view", 1.2), ("acted", 2.0), ("view", 2.3), ("view", 2.9), ("ready", 3.0),
                  ("written", 4.0)])
    assert c.parts() == [("view read", 300), ("view read again", 600), ("results ready", 100), ("call written", 1000)]


def test_no_line_without_an_input_or_before_the_next_call():
    assert clock_at([("view", 1.0), ("ready", 1.1), ("written", 2.0)]).line() == ""
    c = clock_at([("acted", 1.0), ("view", 1.2)])
    assert c.line() == "" and not c.sent_back()
    c.mark("ready", 1.3)
    assert c.sent_back()


def test_a_finished_step_takes_no_more_marks():
    c = clock_at([("acted", 1.0), ("ready", 1.1), ("written", 2.0)])
    assert c.finish().startswith("  (step time in ms:")
    c.mark("acted", 3.0)
    assert c.start() == 1.0 and not c.sent_back()


def test_the_brain_logs_the_step_once_when_the_answering_call_is_written(monkeypatch):
    from novakit.brain import brain as brain_mod
    lines = []
    monkeypatch.setattr(brain_mod, "log", lines.append)
    b = brain_mod.Brain.__new__(brain_mod.Brain)
    now = [2.0]
    b.step_clock = StepClock(clock=lambda: now[0])
    b.step_clock.mark("acted", 1.0)
    b.step_clock.mark("view", 1.2)
    b._step_written()                               # a call in the same reply as the act: not this step's answer
    assert lines == [] and not b.step_clock.done
    b.step_clock.mark("ready", 1.5)
    b._step_written()
    b._step_written()
    assert len(lines) == 1 and lines[0].startswith("  (step time in ms: view read 200, results ready")
