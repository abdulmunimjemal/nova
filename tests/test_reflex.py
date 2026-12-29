"""react: the target learnt from one point is found again wherever it shows, things of its colour but not its size
are left alone, a target just clicked is not clicked twice, and the run ends at its limits. Frames are drawn here; no
screen is read and no real click is sent."""
import numpy as np

from novakit.hands import reflex
from novakit.hands.act_state import NEXT, STOP, ActRun, Step

BG, TARGET = (209, 135, 43), (255, 255, 255)        # BGR: a blue page, white targets
W, H = 600, 400


def frame(targets=(), text=()):
    """A page with round targets (radius 24) at the given (x, y), and small specks of the same colour (like text)."""
    px = np.zeros((H, W, 4), np.uint8)
    px[..., :3] = BG
    yy, xx = np.mgrid[:H, :W]
    for x, y in targets:
        px[(xx - x) ** 2 + (yy - y) ** 2 <= 24 ** 2, :3] = TARGET
    for x, y in text:
        px[y:y + 6, x:x + 4, :3] = TARGET
    return px


def test_a_target_is_learnt_and_found_again_elsewhere():
    t = reflex.learn(frame([(100, 100)]), 100, 100)
    assert t is not None
    px = frame([(400, 300)])
    best = reflex.pick(px, reflex.patches(px, t.colour), t, reflex.Tally(), now=0.0)
    assert abs(best["col"] - 400) < 8 and abs(best["row"] - 300) < 8


def test_text_of_the_same_colour_is_not_a_target():
    t = reflex.learn(frame([(100, 100)]), 100, 100)
    px = frame(text=[(50, 20), (60, 20), (70, 20)])
    assert reflex.pick(px, reflex.patches(px, t.colour), t, reflex.Tally(), now=0.0) is None


def test_a_target_just_clicked_is_left_alone_for_a_moment():
    t = reflex.learn(frame([(100, 100)]), 100, 100)
    px = frame([(300, 200)])
    found = reflex.patches(px, t.colour)
    tally = reflex.Tally(recent=[(300, 200, 10.0)])
    assert reflex.pick(px, found, t, tally, now=10.1) is None              # the screen has not answered yet
    assert reflex.pick(px, found, t, tally, now=10.0 + reflex.RECLICK_S + 0.01) is not None


def test_no_target_at_the_point_says_so():
    assert reflex.learn(frame([(100, 100)]), 500, 350) is None


class Page:
    """A simulated screen: a white header, a blue play area with a white title, and an advert strip below it with
    white blobs as big as a target. Ring targets show one at a time at random spots in the play area; a hit shows the
    next after a short random delay. grab() crops it like the real screen grab; nothing real is clicked."""

    WIDTH, HEIGHT, PLAY = 900, 600, (80, 450)

    def __init__(self, n=30, seed=1, clock=None):
        rng = np.random.default_rng(seed)
        self.spots = [(int(rng.integers(120, 780)), int(rng.integers(190, 420))) for _ in range(n)]
        self.delays = [float(rng.uniform(0, 0.05)) for _ in range(n)]
        self.i, self.hits, self.wrong, self.shown_at, self.reaction = 0, 0, [], 0.0, []
        self.clock = clock or __import__("time").monotonic
        self.navigated = False
        self.shown_at = self.clock()

    def draw(self) -> np.ndarray:
        px = np.full((self.HEIGHT, self.WIDTH, 4), 255, np.uint8)              # white page
        if self.navigated:
            return px
        top, bottom = self.PLAY
        px[top:bottom, :, :3] = BG
        px[100:140, 300:600:12, :3] = TARGET                                     # the title, white bars
        px[470:590, 100:800, :3] = (40, 40, 40)                                  # a dark advert
        for x in (180, 420, 660):
            px[500:548, x:x + 48, :3] = TARGET                                   # white blobs, target sized
        if self.i < len(self.spots) and self.clock() >= self.shown_at:
            self._target(px, *self.spots[self.i])
        return px

    @staticmethod
    def _target(px, x, y):
        yy, xx = np.mgrid[:px.shape[0], :px.shape[1]]
        d = np.sqrt((xx - x) ** 2 + (yy - y) ** 2)
        px[d <= 30, :3] = (230, 200, 160)                                        # light fill
        px[(np.abs(d - 20) < 2) | ((d <= 30) & ((np.abs(xx - x) < 1.5) | (np.abs(yy - y) < 1.5))), :3] = TARGET

    def grab(self, area) -> np.ndarray:
        x, y, w, h = int(area.x), int(area.y), int(area.w), int(area.h)
        return self.draw()[y:y + h, x:x + w]

    def click(self, x, y, *a):
        if self.i < len(self.spots) and self.clock() >= self.shown_at:
            tx, ty = self.spots[self.i]
            if (x - tx) ** 2 + (y - ty) ** 2 <= 30 ** 2:
                self.reaction.append(self.clock() - self.shown_at)
                self.hits += 1
                self.i += 1
                self.shown_at = self.clock() + (self.delays[self.i - 1] if self.i < len(self.delays) else 0)
                return
        self.wrong.append((round(x), round(y)))


class FakeInput:
    def __init__(self, page):
        self.page = page

    def click(self, x, y, *a):
        self.page.click(x, y)


class FakeHands:
    mode = "drive"

    def __init__(self, stop_after=None, page=None, navigate_after=None):
        self.stop_after, self.calls, self.page, self.navigate_after = stop_after, 0, page, navigate_after

    def _to_global(self, x, y):
        return x, y

    def _own_pids(self):
        return set()

    def _check(self, *a):
        pass

    def front(self, pid):
        pass

    def _stop_reason(self, *a, **k):
        self.calls += 1
        if self.navigate_after and self.calls > self.navigate_after:
            self.page.navigated = True
        return "Esc was pressed twice" if self.stop_after and self.calls > self.stop_after else None


def _run(monkeypatch, page, hands, **fields):
    monkeypatch.setattr(reflex, "grab", page.grab)
    monkeypatch.setattr(reflex, "_area_at", lambda x, y, own: (reflex.Area(0, 0, page.WIDTH, page.HEIGHT), 7))
    monkeypatch.setattr(reflex.axread, "element_at", lambda x, y: {})
    run = ActRun(hands, "")
    run.input, run.log = FakeInput(page), []
    x, y = page.spots[0]
    return run, reflex.react(run, Step({"do": "react", "x": x, "y": y - 20, **fields}, "react", ""))


def test_every_target_is_hit_and_nothing_else_is_clicked(monkeypatch):
    page = Page(30)
    run, out = _run(monkeypatch, page, FakeHands(), count=30)
    assert out == NEXT and page.hits == 30 and page.wrong == [], (run.log, page.wrong)
    assert "reacted 30 times" in run.log[-1]


def test_it_ends_when_no_target_shows(monkeypatch):
    page = Page(2)
    run, out = _run(monkeypatch, page, FakeHands(), idle=0.5)
    assert out == NEXT and page.hits == 2 and page.wrong == [] and "no target for" in run.log[-1]


def test_a_stop_ends_it_and_stops_the_batch(monkeypatch):
    page = Page(30)
    run, out = _run(monkeypatch, page, FakeHands(stop_after=3))
    assert out == STOP and page.hits <= 3 and "stopped" in run.log[-1]


def test_a_page_that_changes_under_it_stops_it_without_stray_clicks(monkeypatch):
    page = Page(30)
    hands = FakeHands(page=page, navigate_after=5)
    run, out = _run(monkeypatch, page, hands)
    assert out == STOP and page.wrong == [] and "screen changed" in run.log[-1], run.log


def test_a_bigger_patch_of_the_same_colour_around_the_target_is_not_learnt():
    px = frame([(300, 200)])
    px[:30, :, :3] = TARGET                       # a bar along the top and down both sides, around the target
    px[:, :20, :3] = TARGET
    px[:, -20:, :3] = TARGET
    t = reflex.learn(px, 300, 200)
    assert t is not None and t.radius < 40, t


def test_of_two_same_coloured_shapes_the_one_drawn_like_the_example_is_chosen():
    """Text in the target's colour, as big as the target, against a target drawn with a fill of its own."""
    def page(target_at, text_at):
        px = frame()
        yy, xx = np.mgrid[:H, :W]
        tx, ty = target_at
        px[(xx - tx) ** 2 + (yy - ty) ** 2 <= 30 ** 2, :3] = (230, 200, 160)        # a light fill
        ring = np.abs(np.sqrt((xx - tx) ** 2 + (yy - ty) ** 2) - 20) < 2
        px[ring, :3] = TARGET                                                       # a white ring on it
        x, y = text_at
        px[y:y + 40, x:x + 40:6, :3] = TARGET                                       # bars as big, on the page
        return px
    first = page((150, 150), (400, 100))
    t = reflex.learn(first, 150, 130)                     # pointed at the ring
    later = page((420, 300), (100, 280))
    best = reflex.pick(later, reflex.patches(later, t.colour), t, reflex.Tally(), now=0.0)
    assert best and abs(best["col"] - 420) < 12 and abs(best["row"] - 300) < 12, best


class NamedHands(FakeHands):
    """A list where a "Load more" control is there for a few rounds, then gone; each click is counted."""

    def __init__(self, rounds, stop_after=None):
        super().__init__(stop_after)
        self.rounds, self.clicked = rounds, 0

    def resolve_target(self, words, pid, typing=False):
        return {"id": "e7"} if words == "Load more" and self.clicked < self.rounds else {"error": "not found"}


def _named(hands, **fields):
    run = ActRun(hands, "")
    run.log, run.until_still = [], lambda *a, **k: None

    def click_step(r, step):
        assert step.do == "click" and step.get("id") == "e7"            # an ordinary click step on the control
        hands.clicked += 1
        return NEXT
    return run, reflex.react(run, Step({"do": "react", "target": "Load more", **fields}, "react", ""), click_step)


def test_a_named_control_is_clicked_each_time_it_is_there_until_it_is_gone():
    hands = NamedHands(rounds=4)
    run, out = _named(hands, idle=0.5)
    assert out == NEXT and hands.clicked == 4 and "reacted 4 times" in run.log[-1] and "no 'Load more'" in run.log[-1]


def test_a_named_control_stops_at_the_count_and_on_a_stop():
    hands = NamedHands(rounds=50)
    run, out = _named(hands, count=3)
    assert out == NEXT and hands.clicked == 3
    hands = NamedHands(rounds=50, stop_after=2)
    run, out = _named(hands)
    assert out == STOP and hands.clicked == 2


def test_call_after_call_on_one_quick_click_is_noticed_once():
    now = [0.0]
    rep = reflex.Repeats(clock=lambda: now[0])
    said = []
    for _ in range(4):
        now[0] += 2.0
        said.append(rep.note([{"do": "click", "x": 10, "y": 10}], ok=True))
    assert [bool(s) for s in said] == [False, False, True, False] and "react" in said[2]


def test_other_work_between_clicks_is_not_a_repeat():
    now = [0.0]
    rep = reflex.Repeats(clock=lambda: now[0])
    steps = [[{"do": "click", "id": "e1"}], [{"do": "type", "text": "x"}], [{"do": "click", "id": "e2"}],
             [{"do": "click", "id": "e3"}, {"do": "key", "keys": "return"}]]
    assert not any(rep.note(s, ok=True) for s in steps)


def test_a_target_drawn_with_lines_one_pixel_thin_stays_one_piece():
    """Thin lines on odd pixels: a reader that skips pixels breaks the target into bits and stops seeing it."""
    def page(x, y):
        px = frame()
        yy, xx = np.mgrid[:H, :W]
        d = np.sqrt((xx - x) ** 2 + (yy - y) ** 2)
        px[d <= 30, :3] = (230, 200, 160)
        px[(np.abs(d - 29.5) < 0.6) | (np.abs(d - 15.5) < 0.6) | ((d <= 30) & ((xx == x) | (yy == y))), :3] = TARGET
        return px
    t = reflex.learn(page(151, 151), 151, 151)
    later = page(401, 251)
    best = reflex.pick(later, reflex.patches(later, t.colour), t, reflex.Tally(), now=0.0)
    assert best and abs(best["col"] - 401) < 12 and abs(best["row"] - 251) < 12, best
