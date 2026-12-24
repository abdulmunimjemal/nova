"""Memory's daily pass with canned model answers: small things add up to a lasting one that covers them without losing
them, copies merge with their uses added up, a disagreeing pair ends the older one, and items copied from the old
notebook get their details without a change to their text. Nothing the model was not shown can be touched."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from novakit.brain.memory import consolidate as C  # noqa: E402
from novakit.brain.memory.memory import Memory  # noqa: E402
from novakit.core import store as store_mod  # noqa: E402


class FakeClient:
    def __init__(self, answer):
        self.calls, self._answer = [], answer
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.calls.append(kw)
        ans = self._answer(kw) if callable(self._answer) else self._answer
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(ans))])


def answer(**kw):
    return {"gists": [], "duplicates": [], "changes": [], "summaries": [], "raw": [], **kw}


@pytest.fixture
def clock(monkeypatch):
    now = {"ts": "2027-03-01T10:00:00+00:00"}
    monkeypatch.setattr(store_mod, "now_iso", lambda: now["ts"])
    return now


@pytest.fixture
def mem(tmp_path, clock):
    return Memory(tmp_path / "memory")


LENA = [{"name": "Lena", "type": "person", "relation": "sister"}]


def test_small_things_add_up_to_a_lasting_one_that_keeps_them(mem, clock):
    runs = [mem.remember(t, kind="event", about=LENA, importance=3, happens_at=d) for t, d in [
        ("Lena ran 8 km on Sat 6 Feb 2027.", "2027-02-06"), ("Lena bought running shoes.", ""),
        ("Lena ran 12 km on Sat 20 Feb 2027.", "2027-02-20"),
        ("Lena's half marathon is on Sun 16 May 2027.", "2027-05-16"),
        ("Lena joined a running club.", "")]]
    mem.came_up([runs[0]])
    shown = []

    def reply(kw):
        shown.append(kw["messages"][0]["content"])
        return answer(gists=[{"text": "Lena is training for a half marathon on Sun 16 May 2027.", "kind": "fact",
                              "importance": 4, "about": [{"name": "Lena", "type": "person", "relation_to_user": "sister",
                                                          "role": "about"}],
                              "covers": [runs[0], runs[2], runs[3], 9999]}],
                      summaries=[{"group": 1, "summary": "Maya's sister, training for her first half marathon"}])
    fake = FakeClient(reply)
    out = C.consolidate_if_due(mem, lambda: fake, "background-model")
    assert out["gists"] == 1 and out["merged"] == 2 and out["summaries"] == 1
    assert "GROUP 1: Lena (sister)" in shown[0] and "Today is 2027-03-01" in shown[0]
    gist = mem.item(max(i["id"] for i in mem.items()))
    assert gist["source"] == "consolidate" and gist["uses"] == 1 and gist["importance"] == 4
    assert {i["id"] for i in mem.items() if i["merged_into"] == gist["id"]} == {runs[0], runs[2]}
    assert mem.item(runs[3])["status"] == "live"                  # still ahead: never covered
    assert runs[0] not in {i["id"] for i in mem.recall_items("Lena ran 8 km")}          # not on its own
    found = mem.render_recalled(mem.search_items(["half marathon training"]))
    assert "Lena ran 8 km on Sat 6 Feb 2027" in found                                     # but read back through it
    assert "training for her first half marathon" in mem.active_block()
    assert C.consolidate_if_due(mem, lambda: fake, "background-model") is None           # once a day
    clock["ts"] = "2027-03-02T10:00:00+00:00"
    assert C.consolidate_if_due(mem, lambda: fake, "background-model")["groups"] == 0   # nothing new: no call
    assert len(fake.calls) == 1


def test_copies_merge_and_a_disagreeing_pair_ends_the_older(mem, clock):
    a = mem.remember("Sam drinks oat milk.", kind="preference", importance=3)
    b = mem.remember("Sam likes oat milk in coffee.", kind="preference", importance=3)
    lena = [{"type": "self"}, {"name": "Lena", "type": "person", "relation": "sister"}]
    old = mem.remember("Sam's sister Lena works at the bakery.", importance=4, about=lena)
    phone = mem.remember("Sam has a Pixel phone.", importance=3)
    clock["ts"] = "2027-03-01T11:00:00+00:00"
    new = mem.remember("Sam's sister Lena works at the bookshop.", importance=4, about=lena)
    job = mem.remember("Sam works at the clinic.", importance=4)
    pinned = mem.remember("Sam's locker code is 4417.", importance=3, pinned=True)
    mem.came_up([a, a])
    fake = FakeClient(answer(duplicates=[{"keep": b, "drop": a}, {"keep": b, "drop": pinned}, {"keep": job, "drop": a}],
                             changes=[{"older": old, "newer": new}, {"older": new, "newer": old},
                                      {"older": phone, "newer": job}]))
    out = C.consolidate_if_due(mem, lambda: fake, "background-model")
    assert out["merged"] == 1 and out["changes"] == 1
    assert mem.item(phone)["status"] == "live" and not mem.item(phone)["valid_until"]   # nothing in common but Sam
    assert mem.item(a)["merged_into"] == b and mem.item(b)["uses"] == 1
    assert mem.item(pinned)["status"] == "live"                   # pinned things are never merged away
    assert mem.item(old)["superseded_by"] == new and not mem.item(new)["valid_until"]


def test_copied_notebook_items_get_details_but_keep_their_words(tmp_path, clock):
    folder = tmp_path / "memory"
    folder.mkdir()
    (folder / "user.md").write_text("Alex's dentist is Dr Okafor in Leeds.\n§\nAlex has a cat called Miso.\n")
    mem = Memory(folder)
    ids = [i["id"] for i in mem.items()]
    fake = FakeClient(lambda kw: answer(raw=[{"id": ids[0], "kind": "fact", "cues": "teeth checkup clinic",
                                              "happens_at": "", "about": [{"name": "Dr Okafor", "type": "person",
                                                                           "relation_to_user": "dentist",
                                                                           "role": "about"}]}]))
    out = C.consolidate_if_due(mem, lambda: fake, "background-model")
    assert out["raw"] == 2 and out["details"] == 1
    first = mem.item(ids[0])
    assert first["text"] == "Alex's dentist is Dr Okafor in Leeds." and first["cues"] == "teeth checkup clinic"
    assert "Dr Okafor" in {a["name"] for a in first["about"]}
    assert "raw" in fake.calls[0]["messages"][0]["content"].lower()
    clock["ts"] = "2027-03-02T10:00:00+00:00"
    assert C.consolidate_if_due(mem, lambda: fake, "background-model")["raw"] == 0     # each copied item once


def test_a_failed_call_changes_nothing(mem):
    ids = [mem.remember(f"Maya visited museum number {n}.", kind="event", importance=4) for n in range(5)]

    class Broken:
        messages = SimpleNamespace(create=lambda **kw: (_ for _ in ()).throw(RuntimeError("down")))
    out = C.consolidate_if_due(mem, lambda: Broken(), "background-model")
    assert out["error"] == "RuntimeError" and all(mem.item(i)["status"] == "live" for i in ids)
