"""Notifications in the model's context and brought forward when they matter. Fakes only: no banner, no model, no Mac."""
import logging
from types import SimpleNamespace

import pytest

from novakit.assistant.notice_watch import FALLBACK, NoticeWatch
from novakit.core.types import Presence
from novakit.hands import notices
from novakit.hands.notices import Notices
from novakit.speech import outbox


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


class Nova:
    def __init__(self, **presence):
        self.said, self.shown, self.banners, self.pending_notices = [], [], [], []
        self._p = Presence(**presence)
        self.brain = SimpleNamespace(history=[], archive=lambda *a: None)
        self.overlay = SimpleNamespace(caption=self.shown.append, state=lambda m: None)
        self._say = self.said.append
        self.outbox = outbox.Outbox(self)

    def presence(self):
        return self._p

    def after_own_words(self):
        pass


@pytest.fixture(autouse=True)
def banners(monkeypatch):
    out = []
    monkeypatch.setattr(outbox, "notify", lambda title, body: out.append((title, body)))
    return out


def rig(texts, nova=None, cfg=None, judge=(0.9, 0.1), summary=("A message from Maya about dinner", "Maya asks if dinner is at eight."),
        sources=()):
    clock, state = Clock(), {"texts": list(texts)}
    store = Notices(reader=lambda: list(state["texts"]), clock=clock, limits=lambda: (30, 3600))
    nova = nova or Nova()
    cfg = {"read": True, "context": True, "surface": True, "gather_per_hour": 6, **(cfg or {})}
    asked = []
    watch = NoticeWatch(store, lambda t: asked.append(t) or judge, sources,
                        lambda t, c: summary(t, c) if callable(summary) else summary, nova.outbox.offer, lambda: cfg, clock)
    store.look()
    return store, watch, nova, asked, cfg


def test_the_context_block_holds_recent_notifications_with_codes_masked():
    store, *_ = rig([["Maya", "Dinner at 8? Your code is 482913"]])
    block = store.context()
    assert "Maya" in block and "Dinner" in block and "482913" not in block and "[code]" in block


def test_a_code_is_gone_from_the_list_after_five_minutes_but_the_words_stay():
    store, *_ = rig([["Maya", "Dinner? Code 482913"]])
    store.clock.t += 400
    assert "Dinner" in store.context()
    assert all(not i.codes and "482913" not in i.text for i in store.items)


def test_the_list_is_capped_by_count_and_by_age():
    clock = Clock()
    store = Notices(reader=lambda: [f"message number {n} from Alex" for n in range(5)], clock=clock, limits=lambda: (3, 600))
    store.look()
    assert len(store.items) == 3
    clock.t += 700
    assert store.context() == ""


def test_nothing_reaches_the_disk_or_the_logs(tmp_path, monkeypatch, caplog, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    store, watch, nova, *_ = rig([["Maya", "Dinner? Code 482913"]])
    with caplog.at_level(logging.DEBUG):
        store.context(); watch.tick()
    out = capsys.readouterr()
    assert "482913" not in caplog.text + out.out + out.err
    assert list(tmp_path.rglob("*")) == []


def test_an_important_one_goes_through_the_outbox_and_is_spoken_when_it_may_be():
    _, watch, nova, *_ = rig([["Maya", "Dinner at 8?"]])
    watch.tick()
    assert nova.said == ["A message from Maya about dinner"]


def test_in_a_call_it_is_held_and_shown_in_full_not_spoken(banners):
    _, watch, nova, *_ = rig([["Maya", "Dinner at 8?"]], nova=Nova(in_call=True))
    watch.tick()
    assert nova.said == [] and nova.shown and banners and "dinner is at eight" in banners[0][1]


def test_asleep_only_the_wake_word_counts_so_it_is_shown_not_spoken():
    _, watch, nova, *_ = rig([["Maya", "Dinner at 8?"]], nova=Nova(asleep=True))
    watch.tick()
    assert nova.said == [] and nova.shown


def test_a_notification_that_does_not_matter_is_left_alone():
    _, watch, nova, *_ = rig([["Shop", "Big sale today"]], judge=(0.1, 0.0))
    watch.tick()
    assert nova.said == [] and nova.shown == []


@pytest.mark.parametrize("spoken", ["Your code is 482913", "Code four eight two nine one three is 4 8 2 9 1 3 482913",
                                    "It says dinner at eight tonight at the old place downtown"])
def test_spoken_words_never_hold_the_code_or_the_message(spoken):
    _, watch, nova, *_ = rig([["Maya", "dinner at eight tonight at the old place downtown. Code 482913"]],
                             summary=(spoken, "Maya asks about dinner. Code 482913"))
    watch.tick()
    assert nova.said == [FALLBACK]
    assert all("482913" not in s for s in nova.said + nova.shown)


def test_the_screen_text_has_the_code_masked_too(banners):
    _, watch, nova, *_ = rig([["Maya", "Code 482913"]], nova=Nova(in_call=True),
                             summary=("A message from Maya", "She sent code 482913"))
    watch.tick()
    assert "482913" not in banners[0][1] and "[code]" in banners[0][1]


def test_the_judge_never_sees_the_code():
    _, watch, _, asked, _ = rig([["Maya", "Code 482913"]])
    watch.tick()
    assert asked and "482913" not in asked[0]


def test_each_setting_turns_its_part_off():
    store, watch, nova, asked, cfg = rig([["Maya", "Dinner?"]])
    cfg["surface"] = False
    watch.tick()
    assert asked == [] and nova.said == [] and nova.shown == []
    assert store.context()                      # the context part is a separate setting
    store.enabled = lambda: False               # notifications.read off: nothing at all
    assert store.context() == ""


def test_a_partial_banner_gathers_context_read_only_in_order_and_the_offer_carries_it(banners):
    calls, focus = [], []
    def services(text, parts):
        calls.append("services"); return ""
    def window(text, parts):
        calls.append("window"); return "Maya: are we still on?\nMaya: dinner at 8?"
    def memory(text, parts):
        calls.append("memory"); return "never reached"
    def summary(text, context):
        return ("A message from Maya about dinner", "Maya asks about dinner. " + context.splitlines()[0])
    _, watch, nova, *_ = rig([["Maya", "dinner at 8"]], judge=(0.9, 0.9), summary=summary, sources=[services, window, memory],
                             nova=Nova(in_call=True))
    watch.tick()
    assert calls == ["services", "window"] and focus == []
    assert "are we still on" in banners[0][1]


def test_the_summary_with_context_reaches_the_screen(banners):
    _, watch, nova, *_ = rig([["Maya", "dinner at 8"]], judge=(0.9, 0.9), nova=Nova(in_call=True),
                             sources=[lambda t, p: "Maya: are we still on?"],
                             summary=lambda t, c: ("A message from Maya", "Summary: " + c))
    watch.tick()
    assert "are we still on" in banners[0][1]


def test_when_the_context_is_only_in_the_app_the_offer_asks_to_open_it(banners):
    _, watch, nova, *_ = rig([["Maya", "dinner at 8"]], judge=(0.9, 0.9), sources=[lambda t, p: ""])
    watch.tick()
    assert "open it" in nova.said[0]


def test_the_gather_cap_per_hour_is_kept():
    calls = []
    summed = []
    store, watch, nova, _, cfg = rig([["Maya", "one"]], judge=(0.9, 0.9), cfg={"gather_per_hour": 2},
                                     sources=[lambda t, p: calls.append(1) or "ctx"],
                                     summary=lambda t, c: summed.append(1) or ("A message from Maya", "About one."))
    watch.tick()
    store.reader = lambda: [["Maya", "two more words"]]
    store.look(); watch.tick()
    assert len(calls) == 1 and len(summed) == 1      # the gather and the summary shared the allowance of two
    assert len(nova.said) == 2 and nova.said[1].startswith(FALLBACK.rstrip("."))


def test_the_window_source_reads_without_focus_and_only_the_named_app():
    from novakit.app import notice_wiring
    read = []
    src = notice_wiring.window_source(running=lambda: [(1, "Other"), (2, "Chatter")], read=lambda pid: read.append(pid) or "the thread")
    assert src("Chatter Maya hi", ["Chatter", "Maya hi"]) == "the thread" and read == [2]
    assert src("nobody", ["nobody"]) == "" and read == [2]


def test_the_services_source_only_reads():
    from novakit.app import notice_wiring
    seen = {}
    class Services:
        def watched(self, asked=False):
            return [{"account": {"id": "a", "agent": "mcp"}, "label": "x"}]
        def read(self, rows, prompt, schema, **kw):
            seen.update(kw=kw, prompt=prompt)
            return {"found": True, "context": "thread text"}
    assert notice_wiring.services_source(Services())("hi", []) == "thread text"
    assert not seen["kw"].get("changes")


def test_the_services_source_never_reaches_a_coding_agent():
    from novakit.app import notice_wiring
    class Services:
        def watched(self, asked=False):
            return [{"account": {"id": "a", "agent": "claude"}, "label": "x"}]
        def read(self, *a, **kw):
            raise AssertionError("a notification started the user's coding agent")
    assert notice_wiring.services_source(Services())("hi", []) == ""


def test_the_summary_is_one_short_call_with_only_masked_text():
    from novakit.app import notice_wiring
    sent = []
    class Client:
        class beta:
            class messages:
                @staticmethod
                def create(**kw):
                    sent.append(kw)
                    return SimpleNamespace(content=[SimpleNamespace(text="A message from Maya\nShe asks about dinner.")])
    run = notice_wiring.summarize(lambda: Client, lambda: "the-background-model")
    got = run(notices.mask("Maya: code 482913, dinner?"), "")
    assert got == ("A message from Maya", "She asks about dinner.")
    assert len(sent) == 1 and sent[0]["max_tokens"] == 80 and sent[0]["model"] == "the-background-model"
    assert "482913" not in str(sent[0]["messages"])
