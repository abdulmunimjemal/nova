"""A batch of act steps stops early at a step whose expect the screen does not meet, and the attempt ledger blames
that step. No real screen, shell or app: the hands are a stand-in that reads scripted views."""

from novakit.hands import act_expect, act_run, act_state, attempts
from novakit.hands.act_state import NEXT
from novakit.safety import approvals

VIEW = "App: Mailer | window: Inbox\ne1 Button 'Open'\ne2 Button 'Send'\n"


class Hands:
    """Reads the next scripted view each time the batch looks at the screen."""

    def __init__(self, views):
        self.views, self.reads = list(views), 0
        self.mode, self.web_only, self.last_mode = "drive", True, "ax"
        self.changed_since, self.clicks, self.t_mark = None, [0, 0], None
        self.acted_at, self.stepped = None, None

    def see(self, app=""):
        self.reads += 1
        return self.views.pop(0) if len(self.views) > 1 else self.views[0]

    def _sleep(self, *a):
        pass

    def barrier(self):
        pass


def batch(views, steps, monkeypatch):
    hands = Hands(views)
    run = act_state.ActRun(hands, "")
    ran = []
    monkeypatch.setattr(act_run, "_one_step", lambda r, st: ran.append(st.do) or NEXT)
    monkeypatch.setattr(act_run.time, "sleep", lambda s: None)
    act_run._run_steps(run, steps)
    return run, hands, ran


def test_no_expect_reads_nothing(monkeypatch):
    run, hands, ran = batch([VIEW], [{"do": "click", "id": "e1"}, {"do": "click", "id": "e2"}], monkeypatch)
    assert ran == ["click", "click"] and hands.reads == 0 and run.broke_at is None


def test_matching_expect_goes_on(monkeypatch):
    steps = [{"do": "click", "id": "e1", "expect": "change"}, {"do": "click", "id": "e2"}]
    run, hands, ran = batch([VIEW, VIEW + "e3 Sheet 'New message'\n"], steps, monkeypatch)
    assert ran == ["click", "click"] and run.broke_at is None and not run.broke


def test_expected_change_that_did_not_happen_stops_the_batch(monkeypatch):
    steps = [{"do": "click", "id": "e1", "expect": "change"}, {"do": "click", "id": "e2"}, {"do": "key", "keys": "return"}]
    run, hands, ran = batch([VIEW], steps, monkeypatch)
    assert ran == ["click"] and run.broke and run.broke_at == 0 and run.why == "no_change"
    assert "expected 'change'" in run.log[-1] and "not run" in run.log[-1]


def test_unpredicted_change_stops_the_batch(monkeypatch):
    steps = [{"do": "click", "id": "e1", "expect": "same"}, {"do": "click", "id": "e2"}]
    run, hands, ran = batch([VIEW, VIEW + "e3 Dialog 'Delete?'\n"], steps, monkeypatch)
    assert ran == ["click"] and run.broke_at == 0 and run.why == "step_failed" and "screen changed" in run.log[-1]


def test_expected_words_must_show(monkeypatch):
    ok = [{"do": "click", "id": "e1", "expect": "new message"}, {"do": "click", "id": "e2"}]
    run, _h, ran = batch([VIEW, VIEW + "e3 Sheet 'New  Message'\n"], ok, monkeypatch)
    assert ran == ["click", "click"] and run.broke_at is None
    run, _h, ran = batch([VIEW, VIEW], ok, monkeypatch)
    assert ran == ["click"] and run.broke_at == 0 and "does not show 'new message'" in run.log[-1]


def test_last_step_is_not_checked_and_the_pointer_line_is_ignored(monkeypatch):
    run, hands, ran = batch([VIEW], [{"do": "click", "id": "e1", "expect": "change"}], monkeypatch)
    assert hands.reads == 0 and run.broke_at is None
    a, b = VIEW + "\nPointer: 1,2 in look pixels", VIEW + "\nPointer: 9,9 in look pixels"
    assert act_expect.view_hash(a) == act_expect.view_hash(b)


def test_a_step_between_checked_ones_rereads_the_baseline(monkeypatch):
    steps = [{"do": "click", "id": "e1", "expect": "change"}, {"do": "click", "id": "e2"},
             {"do": "click", "id": "e2", "expect": "same"}, {"do": "key", "keys": "x"}]
    run, hands, ran = batch([VIEW, VIEW + "e3 X\n", VIEW + "e3 X\n", VIEW + "e3 X\n", VIEW + "e3 X\n"], steps, monkeypatch)
    assert ran == ["click"] * 3 + ["key"] and run.broke_at is None


def test_expect_does_not_change_the_approval_identity():
    a = {"do": "click", "id": "e2"}
    assert approvals.step_key(a) == approvals.step_key({**a, "expect": "words"})


def test_ledger_blames_the_step_that_broke_not_the_last():
    routes = ["click A", "click B", "click C"]
    got = attempts.outcomes_for(routes, "failed", False, [0, 1, 2], 1, "no_change")
    assert got == [("click A", "worked", ""), ("click B", "failed", "no_change")]       # C never ran
    got = attempts.outcomes_for(routes, "failed", False, [0, 2, 3], 1, "step_failed")  # step 1 has no route
    assert got == [("click A", "worked", "")]
    assert attempts.outcomes_for(routes, "failed")[-1] == ("click C", "failed", "step_failed")   # no index: as before
