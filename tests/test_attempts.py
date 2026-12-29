"""The attempt ledger: routes that failed show up in the next task's first block for that app; merged routes count up;
a checked success is what last worked; old rows decay; typed text is never kept."""
from types import SimpleNamespace

from novakit.hands import act_result, attempts
from novakit.hands.attempts import Ledger
from novakit.hands.screen_run import ScreenRunMixin

VIEW = ("App: Mailer | window: Inbox\n"
        "e1 Button 'Share' [window]\ne2 Button 'Send' [window]\ne3 text field 'To' value='alice@example.com'\n"
        "e4 text field 'Secret' secret\n")


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def ledger(tmp_path, clock=None):
    return Ledger(tmp_path / "a.db", clock=clock or Clock())


def test_failed_route_shows_in_next_block_for_similar_goal(tmp_path):
    led = ledger(tmp_path)
    led.note("Mailer", "send the report to bob", "click Button 'Share'", "failed", "no_change")
    blk = led.block("mailer", "send the weekly report to carol")
    assert "click Button 'Share'" in blk and "changed nothing on screen" in blk
    assert led.block("Mailer", "water the plants") == ""         # a different goal
    assert led.block("Other", "send the report to bob") == ""    # a different app
    assert len(blk.splitlines()) <= 6


def test_same_route_merges_and_counts(tmp_path):
    led = ledger(tmp_path)
    for _ in range(3):
        led.note("Mailer", "send report", "click Button 'Share'", "failed", "step_failed")
    rows = led.db.execute("SELECT count, fails FROM routes").fetchall()
    assert rows == [(3, 3)]
    assert "3 times" in led.block("Mailer", "send report")


def test_checked_success_is_last_worked_and_confidence_grows(tmp_path):
    led = ledger(tmp_path)
    led.note("Mailer", "send report", "click Button 'Send'", "worked")
    assert "worked last" not in led.block("Mailer", "send report")      # not checked yet
    led.verified("Mailer", ["click Button 'Send'"])
    assert "worked last time" in led.block("Mailer", "anything else")
    c1 = led.db.execute("SELECT conf FROM routes").fetchone()[0]
    led.verified("Mailer", ["click Button 'Send'"])
    c2 = led.db.execute("SELECT conf FROM routes").fetchone()[0]
    assert 0 < c1 < c2 <= 1


def test_repeated_failures_retire_last_worked(tmp_path):
    led = ledger(tmp_path)
    led.note("Mailer", "send", "click Button 'Send'", "worked")
    led.verified("Mailer", ["click Button 'Send'"])
    for _ in range(attempts.RETIRE_AFTER):
        led.note("Mailer", "send", "click Button 'Send'", "failed", "no_change")
    assert "worked last" not in led.block("Mailer", "send")


def test_old_rows_decay(tmp_path):
    clock = Clock()
    led = ledger(tmp_path, clock)
    led.note("Mailer", "send report", "click Button 'Share'", "failed", "no_change")
    clock.t += attempts.MAX_AGE_S + 10
    assert led.block("Mailer", "send report") == ""
    led.prune()
    assert led.db.execute("SELECT COUNT(*) FROM routes").fetchone()[0] == 0


def test_routes_never_hold_typed_text_or_secret_labels():
    steps = [{"do": "type", "id": "e3", "text": "alice@example.com"}, {"do": "click", "id": "e4"},
             {"do": "click", "id": "e2"}, {"do": "wait", "ms": 300}, {"do": "key", "keys": "cmd+return"}]
    app, routes = attempts.routes_of(steps, VIEW)
    assert app == "Mailer"
    assert routes == ["type text field", "click text field", "click Button 'Send'", "key cmd+return"]
    assert not any("alice" in r or "Secret" in r for r in routes)


def test_outcomes_blame_the_last_step():
    assert attempts.outcomes_for(["a", "b"], "done") == [("a", "worked", ""), ("b", "worked", "")]
    assert attempts.outcomes_for(["a", "b"], "done", True)[-1] == ("b", "failed", "no_change")
    assert attempts.outcomes_for(["a"], "refused") == [("a", "refused", "refused")]
    assert attempts.outcomes_for(["a"], "not_run") == []


def test_a_broken_store_never_raises(tmp_path):
    led = ledger(tmp_path)
    led.db.close()
    led.note("Mailer", "x", "click Button 'Share'", "failed")
    led.verified("Mailer", ["click Button 'Share'"])
    assert led.block("Mailer", "x") == ""


def _mixin(tmp_path):
    m = ScreenRunMixin.__new__(ScreenRunMixin)
    m.attempts = ledger(tmp_path)
    m._tried, m.notes_shown, m._srlog = [], set(), lambda *_: None
    m.run = SimpleNamespace(request="send the report to bob", status=None)
    m._no_change = False
    return m


def test_task_flow_failure_then_next_task_sees_it(tmp_path):
    m = _mixin(tmp_path)
    inp = {"steps": [{"do": "click", "id": "e1"}]}
    m._no_change = True
    m.note_attempt(inp, act_result.ActResult("done", "ok", view=VIEW), VIEW)
    m.run.request = "send the monthly report to dana"
    m.notes_shown = set()
    blk = m.attempts.block("Mailer", m.run.request)
    assert "failed for a similar task: click Button 'Share'" in blk


def test_verified_done_task_promotes_route(tmp_path):
    m = _mixin(tmp_path)
    m.note_attempt({"steps": [{"do": "click", "id": "e2"}]}, act_result.ActResult("done", "ok", view=VIEW), VIEW)
    m.run.status = "done"
    m.keep_working_routes(m.run)
    assert "worked last time" in m.attempts.block("Mailer", "something")
    # an unverified task promotes nothing
    m2 = _mixin(tmp_path / "other")
    m2.note_attempt({"steps": [{"do": "click", "id": "e2"}]}, act_result.ActResult("done", "ok", view=VIEW), VIEW)
    m2.run.status = "unverified"
    m2.keep_working_routes(m2.run)
    assert "worked last" not in m2.attempts.block("Mailer", "something")


def test_first_screen_block_is_shown_once_per_exchange_for_apps_and_web_pages(tmp_path):
    m = _mixin(tmp_path)
    m.attempts.note("Mailer", "send the report to bob", "click Button 'Share'", "failed", "no_change")
    m.attempts.note("mail.example.com", "send the report to bob", "click Button 'Send'", "failed", "no_change")
    m.private_why = lambda app: None
    m.shortcuts = lambda app: ""
    m._cfg = lambda group: {"app_notes": True}
    m.app_notes = SimpleNamespace(for_app=lambda app: None)
    first = m.after_screen_tool("see", {}, VIEW)
    assert "click Button 'Share'" in first
    assert "click Button 'Share'" not in m.after_screen_tool("see", {}, VIEW)
    page = "Chrome page: Inbox | https://mail.example.com/inbox (scrolled 0 of 900px)\n[e1] Button 'Send'"
    assert "click Button 'Send'" in m.after_screen_tool("see", {}, page)     # found under the page's host, not the browser
