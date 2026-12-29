"""Recall: the pack that goes with every request (no model call) and the recall tool. Temp folders, a made-up clock,
no model."""
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from novakit.app import commands  # noqa: E402
from novakit.app.commands import CommandsMixin  # noqa: E402
from novakit.brain.memory.memory import NOTHING_MORE, Memory, recall_context, run_memory_tool  # noqa: E402
from novakit.brain.memory.skills import Skills  # noqa: E402
from novakit.core import store as store_mod  # noqa: E402
from novakit.core.store import Store  # noqa: E402


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(store_mod, "now_iso", lambda: "2027-03-01T10:00:00+00:00")
    st = Store(tmp_path / "nova.db")
    mem = Memory(tmp_path / "memory", store=st)
    lena = [{"name": "Lena", "type": "person", "relation": "sister"}]
    ids = {
        "porto": mem.remember("Lena lives in Porto.", about=lena),
        "pottery": mem.remember("Lena runs a pottery class on Thursdays.", about=lena, cues="ceramics clay hobby"),
        "cats": mem.remember("Maya is allergic to cats.", cues="pets animals fur sneezing"),
        "flat": mem.remember("Maya rents a flat on Rua Augusta.", cues="home apartment"),
        "exam": mem.remember("Maya's driving exam was on 12 Feb 2027.", kind="event", happens_at="2027-02-12",
                             cues="car licence test"),
    }
    berlin = mem.remember("Maya lives in Berlin.")
    ids["lisbon"] = mem.relate(berlin, "change", "Maya lives in Lisbon.", valid_from="2027-01-10")
    ids["berlin"] = berlin
    return st, mem, ids


def recall(mem, st, **kw):
    inp = {"queries": [], "about": "", "from_date": "", "to_date": "", "include_past": False, "session_id": 0,
           "around_message_id": 0, **kw}
    return run_memory_tool("recall", inp, mem, Skills(st.path.parent / "skills"), st)


def test_the_pack_brings_what_bears_on_the_words_by_name_or_cue(world):
    st, mem, ids = world
    got = [i["id"] for i in mem.recall_items("should I get a pet for the flat?")]
    assert ids["cats"] in got and ids["flat"] in got and ids["porto"] not in got
    by_relation = [i["id"] for i in mem.recall_items("what is my sister up to this week?")]
    assert {ids["porto"], ids["pottery"]} <= set(by_relation)
    assert mem.recall_items("set a timer for ten minutes") == []
    assert ids["berlin"] not in [i["id"] for i in mem.recall_items("tell me about Berlin")]    # ended: not here


def test_the_pack_leaves_out_what_the_active_block_shows(world):
    st, mem, ids = world
    mem.active_block()
    assert ids["cats"] in mem.active_ids
    assert ids["cats"] not in [i["id"] for i in mem.recall_items("a pet for the flat?", skip=mem.active_ids)]


def test_with_nothing_known_lines_from_past_talk_come_instead(world):
    st, mem, ids = world
    old = st.start_session()
    st.add_message(old, "user", "the plumber Jonas fixed the boiler")
    st.add_message(old, "nova", "Benevolent means kind and meaning well.")
    st.end_session(old)
    now = st.start_session()
    st.add_message(now, "user", "what did the plumber fix?")
    out = recall_context(mem, st, "what did the plumber fix?", skip=now)
    assert out.startswith("[Things you know that may bear on this.") and "fixed the boiler" in out
    assert "what did the plumber fix" not in out           # the conversation going on now is never among them
    assert "Benevolent" not in recall_context(mem, st, "what does benevolent mean, the plumber said it", skip=now)
    assert recall_context(mem, st, "zzz qqq", skip=now) == NOTHING_MORE                 # the look-up ran: it says so
    assert recall_context(mem, st, "it went really well, I passed", skip=now) == NOTHING_MORE   # one word is chance


def test_recall_ahead_asks_once_per_words_and_never_stands_in_the_way(world, monkeypatch):
    st, mem, ids = world
    monkeypatch.setattr(commands, "log", lambda *a: None)
    calls = []
    n = CommandsMixin.__new__(CommandsMixin)
    n.brain = types.SimpleNamespace(
        settings=types.SimpleNamespace(get=lambda: {"decider": {"past_cut": 0.5}}),
        recall_context=lambda text, look=(), past=False: calls.append((text, tuple(look), past)) or "pack")
    n.ask_road = lambda text: types.SimpleNamespace(wait=lambda timeout=0.0: {"past": 0.9, "look": ["Lena"]})
    assert n.recall_ahead("how is Lena") == "pack" and n.recall_ahead("how  is Lena") == "pack"
    assert calls == [("how is Lena", ("Lena",), True)]
    n.brain.recall_context = None
    assert n.recall_ahead("something else") == ""


def test_the_recall_tool_answers_several_things_a_person_and_a_period(world):
    st, mem, ids = world
    out = recall(mem, st, queries=["allergic", "pottery"])
    assert "Maya is allergic to cats." in out and "pottery class" in out and out.startswith("What you know:")
    assert "Lena lives in Porto." in recall(mem, st, about="Lena")
    period = recall(mem, st, from_date="2027-02-01", to_date="2027-02-28")
    assert "Happened 17 days ago: Maya's driving exam" in period and "(Fri 12 Feb 2027)" in period
    now = recall(mem, st, queries=["where did Maya live"])                  # what holds now, with how it was before
    assert "Changed over time, in order:" in now
    assert now.index("Maya lives in Berlin") < now.index("NOW, since") < now.index("Maya lives in Lisbon")
    past = recall(mem, st, queries=["Berlin"], include_past=True)
    assert "No longer true, until Sun 10 Jan 2027 (ended 50 days ago): Maya lives in Berlin." in past


def test_what_changed_is_shown_with_its_timeline_and_the_pack_names_it_again_where_it_bears(world):
    st, mem, ids = world
    block = mem.active_block()                               # Lisbon is in the prompt with how it was before
    assert ids["lisbon"] in mem.active_ids
    assert block.index("Maya lives in Berlin.") < block.index("NOW, since") < block.index("Maya lives in Lisbon.")
    pack = recall_context(mem, st, "where did I live before?")
    assert pack.index("Maya lives in Berlin.") < pack.index("NOW, since") < pack.index("Maya lives in Lisbon.")
    assert pack.count("Maya lives in Lisbon.") == 1


def test_an_item_about_one_person_never_stands_in_for_one_about_another(world):
    st, mem, ids = world
    rafa = mem.remember("Nico is a chef at a tapas bar.", about=[{"name": "Nico", "type": "person"}])
    rafi = mem.remember("Nika is a vet in Lyon.", about=[{"name": "Nika", "type": "person"}])
    assert not mem.supersede(rafi, rafa, "refine") and mem.item(rafi)["status"] == "live"
    job = mem.remember("Maya started a new job at the harbour office.", kind="event", cues="work employer")
    old = mem.remember("Maya works at the bakery.", cues="job work employer")
    assert old in [i["id"] for i in mem.update_candidates(job)]          # news of another kind can end a fact
    assert not mem.supersede(old, job, "refine")                          # but never stands in for it
    assert mem.supersede(old, job, "change") and mem.item(old)["valid_until"]
    with pytest.raises(ValueError):
        mem.relate(old, "change", "Maya left the bakery.")                # what already ended does not end twice


def test_a_change_told_against_an_older_version_goes_to_the_one_that_holds_now(world):
    st, mem, ids = world
    first = mem.remember("Maya thinks remote work is the best.", kind="opinion")
    second = mem.relate(first, "change", "Maya misses the office.")
    third = mem.relate(first, "change", "Maya has settled on two days in the office.")
    assert mem.item(second)["superseded_by"] == third and not mem.item(third)["valid_until"]
    assert [i["id"] for i in mem.current() if i["kind"] == "opinion"] == [third]


def test_someone_named_by_a_relation_brings_what_was_said_about_them_under_another_name(world):
    st, mem, ids = world
    theo = mem.remember("Theo, who lives with Lena, designs houses.", about=[{"name": "Theo", "type": "person"}])
    assert theo in [i["id"] for i in mem.recall_items("what does my sister's partner do?")]


def test_what_a_change_ended_with_it_comes_along_under_it(world):
    st, mem, ids = world
    job = mem.remember("Maya works at the bakery.", cues="job work")
    boss = mem.remember("Maya's manager at the bakery is Ines.", cues="boss")
    new = mem.relate(job, "change", "Maya works at the harbour office.", valid_from="2027-02-01")
    assert mem.supersede(boss, new, "change")
    pack = recall_context(mem, st, "where does Maya work these days?")
    assert pack.count("Changed over time") == 1 and pack.index("Ines") < pack.index("NOW, since")


def test_a_chain_of_changes_shows_how_it_went_and_items_of_one_talk_never_end_each_other(world):
    st, mem, ids = world
    a = mem.remember("Maya loves working from home.")
    b = mem.relate(a, "change", "Maya finds working from home lonely.", valid_from="2027-01-05")
    c = mem.relate(b, "change", "Maya works from home three days a week.", valid_from="2027-02-20")
    assert [i["id"] for i in mem.earlier(mem.item(c))] == [b, a]
    sid = st.start_session()
    x = mem.remember("Maya now cycles to work.", session=sid, cues="commute work")
    y = mem.remember("Maya sold her car to cycle to work.", session=sid, cues="commute work")
    assert x not in [i["id"] for i in mem.update_candidates(y)]


def test_words_that_fit_how_it_used_to_be_find_what_holds_now(world):
    st, mem, ids = world
    a = mem.remember("Maya thinks remote work is the best thing ever.")
    b = mem.relate(a, "change", "Maya prefers two office days and three at home.", valid_from="2027-02-20")
    pack = recall_context(mem, st, "what did I think of remote work?")
    assert pack.index("Maya thinks remote work") < pack.index("NOW, since") < pack.index("two office days")
    assert b in [i["id"] for i in mem.recall_items("remote work")]


def test_dated_matches_come_with_one_line_in_time_order_and_the_gaps(world):
    st, mem, ids = world
    mem.remember("Maya ran her first 10k.", kind="event", happens_at="2026-11-27", cues="race run")
    mem.remember("Maya visited her grandma in Dover.", kind="event", happens_at="2026-12-12", cues="grandma visit")
    pack = recall_context(mem, st, "which came first, my 10k or visiting grandma?")
    line = next(x for x in pack.splitlines() if x.startswith("In order: "))
    assert line.index("first Maya ran her first 10k") < line.index("then Maya visited her grandma")
    assert line.endswith(", 15 days later.")


def test_a_question_about_a_month_finds_that_months_things_by_the_plain_search(world):
    st, mem, ids = world
    ski = mem.remember("Maya went skiing with her brother.", kind="event", happens_at="2027-01-06")
    hall = mem.remember("Maya painted the hall.", kind="event", happens_at="2027-02-07")
    got = [i["id"] for i in mem.recall_items("what did I get up to in January?")]
    assert ski in got and ids["lisbon"] in got and hall not in got     # the move to Lisbon was in January too


def test_the_active_block_says_whether_it_holds_everything(world):
    st, mem, ids = world
    assert "This is everything you know about" in mem.active_block()
    for n in range(60):
        mem.remember(f"Maya mentioned small thing number {n} about her week, nothing much.", importance=1)
    assert "This is the most important part of what you know about" in mem.active_block(tokens=300)


def test_a_change_leaves_behind_the_place_it_no_longer_names(world):
    st, mem, ids = world
    lena = [{"name": "Lena", "type": "person", "relation": "sister"}]
    old = mem.remember("Lena lives in Bergen.", about=[*lena, {"name": "Bergen", "type": "place"}])
    new = mem.relate(old, "change", "Lena lives in Oslo.", about=[{"name": "Oslo", "type": "place"}])
    assert {a["name"] for a in mem.item(new)["about"] if a["type"] != "self"} == {"Lena", "Oslo"}
    mem.forget([old])
    assert "Bergen" not in mem.active_block() and not mem.holding(["Bergen"])


def test_forgetting_a_place_leaves_no_trace_in_what_stays(world):
    st, mem, ids = world
    old = mem.remember("Maya's home is Utrecht.", about=[{"name": "Utrecht", "type": "place"}])
    new = mem.relate(old, "change", "Maya's home is Kilkenny.", cues="new city, moving away from Utrecht",
                     about=[{"name": "Kilkenny", "type": "place"}, {"name": "Utrecht", "type": "place"}])
    mem.forget([old], words=["Utrecht"])                              # the item the model picked, and the word
    assert mem.item(new) and mem.item(new)["status"] == "live" and "Utrecht" not in mem.item(new)["cues"]
    assert not mem.store._all("SELECT rowid FROM memories_fts WHERE memories_fts MATCH 'Utrecht'")
    assert all(e["name"] != "Utrecht" for e in mem.entities())


def test_a_rewritten_item_is_no_longer_about_a_place_it_stopped_naming(world):
    st, mem, ids = world
    old = mem.remember("Maya's home is Utrecht.", about=[{"name": "Utrecht", "type": "place"}])
    new = mem.relate(old, "change", "Maya's home is Kilkenny, having moved from Utrecht.",
                     about=[{"name": "Kilkenny", "type": "place"}, {"name": "Utrecht", "type": "place"}])
    mem.relate(new, "refine", "Maya's home is Kilkenny.", source="update")
    assert {a["name"] for a in mem.item(new)["about"]} == {"", "Kilkenny"}
    mem.forget([old])                                                  # no words given: its own names are used
    assert all(e["name"] != "Utrecht" for e in mem.entities())
    assert not mem.store._all("SELECT rowid FROM memories_fts WHERE memories_fts MATCH 'Utrecht'")


def test_news_of_how_an_event_went_keeps_its_day_and_closes_the_question(world, monkeypatch):
    st, mem, ids = world
    test = mem.remember("Maya's driving test.", kind="event", happens_at="2027-02-27", importance=3, source="reflect")
    mem.store._exec("UPDATE memories SET follow_up = 'open' WHERE id = ?", (test,))     # told before its day
    assert [i["id"] for i in mem.follow_ups()] == [test]
    new = mem.relate(test, "change", "Maya passed her driving test first time.", kind="event", source="reflect")
    assert mem.item(new)["happens_at"][:10] == "2027-02-27" and mem.item(test)["follow_up"] == "closed"
    assert mem.follow_ups() == []


def test_a_faded_thing_comes_back_when_the_request_names_it_beside_something_current(world):
    st, mem, ids = world
    wine = mem.remember("Maya went to a wine tasting.", kind="event", happens_at="2027-01-02")
    mem.store._exec("UPDATE memories SET status = 'faded' WHERE id = ?", (wine,))
    tooth = mem.remember("Maya had a wisdom tooth out.", kind="event", happens_at="2027-02-02")
    got = [i["id"] for i in mem.recall_items("which came first, the wine tasting or the wisdom tooth?")]
    assert wine in got and tooth in got
    assert wine not in [i["id"] for i in mem.recall_items("is wine ok after the wisdom tooth?")]   # one word: no


def test_what_ended_alongside_a_change_is_not_shown_as_an_older_version_of_it(world):
    st, mem, ids = world
    clinic = [{"name": "Kirkgate", "type": "place"}]
    job = mem.remember("Maya works at Kirkgate hospital.", about=clinic)
    boss = mem.remember("Maya's manager at Kirkgate is Sasha.", about=clinic)
    new = mem.relate(job, "change", "Maya works at the Harrowfield clinic.")
    assert mem.supersede(boss, new, "change", source="update")          # the manager went with the job
    shown = mem.show(mem.item(new), "2027-03-01")
    assert "1. " in shown and "Maya works at Kirkgate hospital." in shown.split("Ended with it")[0]
    assert "Ended with it: " in shown and "Sasha" in shown.split("Ended with it")[1]
    assert "Sasha" not in shown.split("Ended with it")[0]


def test_a_new_version_of_a_lasting_thing_stays_that_kind_and_its_day_is_when_it_began(world):
    st, mem, ids = world
    home = mem.remember("Maya lives in Kotor.")
    new = mem.relate(home, "change", "Maya lives in Aarhus.", kind="event", happens_at="2027-06-22")
    it = mem.item(new)
    assert it["kind"] == "fact" and not it["happens_at"] and it["valid_from"][:10] == "2027-06-22"


def test_each_part_of_a_request_brings_its_own_best_item(world):
    st, mem, ids = world
    mem.remember("Maya works as a chef at Larchmont Health.", importance=1)
    mem.remember("Maya got a rescue dog, Biscuit, and Biscuit has since died.", importance=5,
                 about=[{"name": "Biscuit", "type": "pet"}])      # named, and weighs more than the line about work
    got = " ".join(i["text"] for i in mem.recall_items("where was I working when we got Biscuit?"))
    assert "Larchmont" in got


def test_one_person_named_brings_more_than_their_best_known_line(world):
    st, mem, ids = world
    teddy = [{"name": "Teddy", "type": "person"}]
    mem.remember("Teddy does not eat pork, and never has.", importance=5, about=teddy)
    mem.remember("Teddy has started learning Portuguese.", importance=1, about=teddy)
    got = " ".join(i["text"] for i in mem.recall_items("what's Teddy up to these days?"))
    assert "Portuguese" in got


def test_forget_finds_the_item_by_another_form_of_its_words(world):
    st, mem, ids = world
    debt = mem.remember("Maya owes their sister Lena about four hundred.")
    assert debt in mem.holding(["owe", "owing"])


def test_a_question_about_what_was_forgotten_is_told_it_was_let_go_without_the_words_kept(world):
    st, mem, ids = world
    crush = mem.remember("Maya has a crush on Verity from the climbing gym.",
                         about=[{"name": "Verity", "type": "person"}])
    mem.forget([crush], words=["Verity"])
    marks = [r["mark"] for r in st._all("SELECT mark FROM forgotten_marks")]
    assert marks and not any("crush" in m or "verity" in m.lower() for m in marks)
    from novakit.brain.memory.memory import LET_GO, recall_context
    assert "let that go" in LET_GO and "let that go" in recall_context(mem, st, "is Verity still at the gym?")
    assert "let that go" not in recall_context(mem, st, "where does Lena live?")


def test_a_birthday_told_last_year_is_shown_as_its_next_time_and_never_asked_about(world):
    """The person asks when a birthday is in February: Nova must see it as coming, not as already gone, and must
    not ask how it went."""
    st, mem, ids = world                       # today is 1 Mar 2027 in this world
    bday = mem.remember("Lena's birthday is on 25 August.", happens_at="2026-08-25", precision="yearly",
                        about=[{"name": "Lena", "type": "person"}])
    from novakit.brain.memory.memory import render_item
    shown = render_item(mem.item(bday), "2027-03-01")
    assert "25 August" in shown and "in 5 months" in shown and "ago" not in shown
    assert bday not in [i["id"] for i in mem.follow_ups("2027-09-01")]


def test_a_birthday_a_few_days_off_is_under_coming_up(world):
    st, mem, ids = world
    mem.remember("Lena's birthday is on 3 March.", happens_at="2025-03-03", precision="yearly",
                 about=[{"name": "Lena", "type": "person"}])
    block = mem.active_block()
    assert "Coming up" in block and "3 March" in block.split("Coming up", 1)[1]


def test_something_told_but_never_kept_is_found_in_the_talk_even_when_other_things_match(world):
    """A weird dream was told once and never saved as an item. Asked about it later, Nova gets the line itself, even
    though other items share words with the question."""
    st, mem, ids = world
    old = st.start_session()
    st.add_message(old, "user", "I had the weirdest dream last night, penguins running a bank")
    st.end_session(old)
    mem.remember("Maya finds the new office weird at first.", kind="opinion")
    now = st.start_session()
    st.add_message(now, "user", "what was that weird dream I told you about ages ago?")
    from novakit.brain.memory.memory import recall_context
    assert "penguins" in recall_context(mem, st, "what was that weird dream I told you about ages ago?", skip=now)


def test_an_ex_is_not_called_a_partner_after_the_split(world):
    """After a breakup told as a change, the people list must call them by the new relation, as one person."""
    st, mem, ids = world
    lived = mem.remember("Maya lives with their partner Leopold.",
                         about=[{"name": "Leopold", "type": "person", "relation": "partner"}])
    mem.relate(lived, "change", "Maya and Leopold have split up.",
               about=[{"name": "Leopold", "type": "person", "relation": "ex-partner"}])
    people = [e for e in mem.entities() if e["name"] == "Leopold"]
    assert len(people) == 1 and people[0]["relation"] == "ex-partner"
    assert "Leopold, partner" not in mem.active_block()


def test_a_nickname_brings_what_was_told_under_the_full_name(world):
    """Penelope now goes by Pip. Asked what Pip is up to, Nova must get the news told about Penelope, even old news
    that has faded, and see one person."""
    st, mem, ids = world
    pen = [{"name": "Penelope", "type": "person", "relation": "friend"}]
    sail = mem.remember("Penelope got a place on a sailing course.", kind="event", importance=1,
                        happens_at="2026-05-02", about=pen)
    mem.store._exec("UPDATE memories SET status = 'faded' WHERE id = ?", (sail,))
    mem.remember("Maya's friend Penelope wants to be called Pip now.",
                 about=[{"name": "Penelope", "type": "person", "aliases": ["Pip"]}])
    assert len([e for e in mem.entities() if e["name"] == "Penelope"]) == 1
    assert sail in [i["id"] for i in mem.recall_items("what's Pip up to these days?")]


def test_something_told_once_is_found_when_nothing_known_matches_the_question(tmp_path):
    """The dream was told once and nothing is saved yet: the one line holding the rare word still comes back, so Nova
    never says it was never told."""
    st = Store(tmp_path / "nova.db")
    mem = Memory(tmp_path / "memory", store=st)
    for n in range(12):
        s = st.start_session()
        st.add_message(s, "user", f"set a timer for {n + 2} minutes please")
        st.end_session(s)
    old = st.start_session()
    st.add_message(old, "user", "I had the weirdest dream last night, penguins running a bank")
    st.end_session(old)
    now = st.start_session()
    assert "penguins" in recall_context(mem, st, "what was that strange dream I mentioned ages ago?", skip=now)


def test_news_of_a_new_job_is_learned_with_the_old_job_in_view(tmp_path):
    """The person says they got the job at Ostrander. The learning step must see the job they hold now, though the news
    shares no words with it, so it can end it instead of keeping both."""
    st = Store(tmp_path / "nova.db")
    mem = Memory(tmp_path / "memory", store=st)
    job = mem.remember("Maya starts at Brightwater Foods next month.", importance=4)
    for n in range(60):
        mem.remember(f"Maya tried recipe number {n} with Ostrander friends.", importance=2)
    assert job in [i["id"] for i in mem.related("I got the job at Ostrander Engineering after the interview!")]
