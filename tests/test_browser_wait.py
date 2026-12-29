"""A page the browser tool opened is read as soon as the screen has answered and stands still, never after a fixed
wait; the old wait is only the upper bound, and the whole of it only when nothing can watch the screen."""
import time
from types import SimpleNamespace

import pytest

from novakit.brain import tools
from novakit.hands import act_state


class Screen:
    """A screen that changes once, change_after seconds after it is watched from."""

    def __init__(self, change_after):
        self.at = time.monotonic() + change_after

    def changed_since(self, t, seconds=0.0):
        if self.at > t and self.at <= time.monotonic():
            return True
        if seconds > 0 and self.at > t and self.at <= time.monotonic() + seconds:
            time.sleep(max(0.0, self.at - time.monotonic()))
            return True
        time.sleep(seconds)                      # watched the whole time: nothing changed
        return False


def brain(run, monkeypatch, opened):
    monkeypatch.setattr(tools, "chrome", lambda action, query, url: opened.append((action, url)) or "Opened.")
    monkeypatch.setattr(act_state, "page_loading", lambda: False)
    b = SimpleNamespace(turn=None, wiring=None, run=run, fast=SimpleNamespace(see=lambda *a: "VIEW"))
    b.until_answered = lambda since, cap: tools.BrainToolsMixin.until_answered(b, since, cap)
    return b


def run_browser(b):
    from novakit.core.types import Origin, Turn
    b.turn = Turn(Origin.VOICE)
    t0 = time.monotonic()
    out = tools.BrainToolsMixin._run_tool(b, "browser", {"action": "open", "url": "https://example.com"})
    return out, time.monotonic() - t0


def test_the_page_is_read_once_it_answered_and_stood_still(monkeypatch):
    opened = []
    b = brain(SimpleNamespace(changed_since=Screen(0.1).changed_since), monkeypatch, opened)
    out, took = run_browser(b)
    assert out == "Opened.\nVIEW" and opened == [("open", "https://example.com")]
    assert 0.1 + act_state.STILL_S - 0.02 <= took < 0.5          # was always 0.8 s
    names = [n for n, _ in b.step_clock.events]
    assert names == ["begun", "acted", "reacted", "still", "view"]
    b.step_clock.mark("ready")
    b.step_clock.mark("written")
    line = b.step_clock.finish()
    assert line.startswith("  (step time in ms: before input") and "reaction" in line and "view read" in line


def test_a_screen_that_never_answers_waits_the_old_bound(monkeypatch):
    b = brain(SimpleNamespace(changed_since=Screen(5.0).changed_since), monkeypatch, [])
    assert 0.78 <= run_browser(b)[1] < 1.0


@pytest.mark.parametrize("run", [None, SimpleNamespace(changed_since=lambda t, s=0.0: None)])
def test_without_a_screen_watcher_it_waits_the_whole_bound_as_before(monkeypatch, run):
    b = brain(run, monkeypatch, [])
    assert 0.78 <= run_browser(b)[1] < 1.0
