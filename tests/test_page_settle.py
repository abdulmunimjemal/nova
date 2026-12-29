"""The wait after page steps: no navigation since the steps began means no wait; one that started is waited for until
the new page has loaded; a page that cannot say is watched for 0.4 s as before. A fake page and a fake clock: no
browser, nothing sleeps for real."""
import json

import pytest

from novakit.hands import fasthands, webpage


class Page:
    """Answers the settle's question from a script of (seconds after the settle began, href, state, nav age ms)."""
    def __init__(self, clock, script):
        self.clock, self.script, self.asked = clock, script, 0

    def __call__(self, js):
        self.asked += 1
        now = self.clock.t - self.clock.t0
        row = [r for r in self.script if r[0] <= now][-1]
        return json.dumps(list(row[1:]))


class Clock:
    def __init__(self):
        self.t0 = self.t = 1000.0

    def sleep(self, s):
        self.t += s


@pytest.fixture
def fake(monkeypatch):
    c = Clock()
    monkeypatch.setattr(fasthands.time, "time", lambda: c.t)
    monkeypatch.setattr(fasthands.time, "monotonic", lambda: c.t)
    monkeypatch.setattr(fasthands.time, "sleep", c.sleep)
    return c


def settle(monkeypatch, clock, script, since_ago=1.0):
    page = Page(clock, script)
    monkeypatch.setattr(webpage, "chrome_js", page)
    fasthands.FastHands.settle("https://a.example/", clock.t - since_ago)
    return clock.t - clock.t0


def test_no_navigation_since_the_steps_began_needs_no_wait(monkeypatch, fake):
    took = settle(monkeypatch, fake, [(0, "https://a.example/", "complete", 60_000)])
    assert took == 0


def test_a_navigation_the_steps_started_is_waited_for_until_the_new_page_loads(monkeypatch, fake):
    took = settle(monkeypatch, fake, [(0, "https://a.example/", "complete", 200),
                                      (0.3, "https://a.example/next", "loading", 500),
                                      (0.9, "https://a.example/next", "complete", 1100)])
    assert 0.9 <= took <= 1.3


def test_a_page_that_cannot_say_is_watched_for_a_while_as_before(monkeypatch, fake):
    took = settle(monkeypatch, fake, [(0, "https://a.example/", "complete", None)])
    assert 0.4 <= took <= 0.5
