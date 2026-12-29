"""Forgetting reaches every place Nova keeps the person's words: plant one name in each, forget it, and nothing holds it,
not a store, not a byte of any file in the data folder (the database, its log, the pages, the log file)."""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from novakit.brain.memory import words  # noqa: E402
from novakit.brain.memory.memory import Memory, Talk, default_stores, run_memory_tool  # noqa: E402
from novakit.core.store import Store  # noqa: E402

NAME = "Zorvath"
ROOT = Path(__file__).resolve().parent.parent / "novakit"


def _plant(tmp_path):
    """A data folder with the name in every store, through each owner's own code where it has one."""
    from novakit.assistant.activity import Activity
    from novakit.brain.memory.history import History
    from novakit.brain.memory.wiki import Wiki
    from novakit.brain.recipes import Recipes
    from novakit.hands.worktasks import TaskStore
    from novakit.settings import Settings
    from novakit.voice.listen.hearing import Hearing
    st = Store(tmp_path / "nova.db")
    mem = Memory(tmp_path / "memory", store=st)
    who = [{"name": NAME, "type": "person", "relation": "friend"}]
    it = mem.remember(f"{NAME} lends Sam a bike.", about=who, cues=f"{NAME.lower()} bike cycling")
    mem.relate(it, "change", f"{NAME} took the bike back.", about=who)
    mem.remember("Sam likes tea.", cues=f"tea {NAME}")
    eid = next(e["id"] for e in mem.entities() if e["name"] == NAME)
    mem.consolidated(eid, f"{NAME} is a friend with a bike.")
    sid = st.start_session()
    st.add_message(sid, "user", f"my friend {NAME} took the bike back")
    st.add_message(sid, "nova", f"That's a pity about {NAME}.")
    st.end_session(sid, title=f"Bike and {NAME}", summary=f"{NAME} took it back.")
    st._exec("INSERT INTO tasks(title, created_at, updated_at) VALUES (?, '2027-01-01', '2027-01-01')",
             (f"call {NAME}",))
    st._exec("INSERT INTO notices(ts, kind, title, body) VALUES ('2027-01-01', 'mail', ?, ?)",
             (f"Mail from {NAME}", "about the bike"))
    st.set_state("schedules", [{"say": f"call {NAME}", "at": "09:00"}, {"say": "drink water", "at": "10:00"}])
    mid = st.meetings.create(title=f"Coffee with {NAME}")
    st.meetings.add_lines(mid, [{"id": 1, "t0": 0.0, "t1": 1.0, "channel": "mic", "text": f"{NAME}, hello"}])
    Wiki(mem.dir / "wiki").save(f"people/{NAME.lower()}.md", f"# {NAME}\n\nA friend.\n", f"page for {NAME}")
    h = History(tmp_path / "history" / "tasks.jsonl")
    h.begin(f"text {NAME} that I am late")
    h.end("done")
    (tmp_path / "skills" / "texting").mkdir(parents=True)
    (tmp_path / "skills" / "texting" / "SKILL.md").write_text(f"# Texting\n\nAlways sign off to {NAME} with love.\n")
    rec = Recipes(tmp_path / "recipes.json")
    rec.data["recipes"].append({"request": f"message {NAME}", "steps": ["open Messages"]})
    rec._save()
    hear = Hearing(tmp_path / "hearing.json")
    hear.fixes["sore vath"] = NAME
    hear._save()
    act = Activity(path=tmp_path / "activity.json")
    act.visits.append({"app": "Mail", "title": f"Re: {NAME}", "url": "", "start": 1.0, "end": 2.0})
    act.save()
    (tmp_path / "app-notes.json").write_text(json.dumps({"version": 1, "apps": {"mail": [f"{NAME} uses the work address"]}}))
    wt = TaskStore(tmp_path / "work-tasks.db")
    wt.add(f"Plan the trip with {NAME}")
    from novakit.hands.attempts import Ledger
    Ledger(tmp_path / "attempts.db").note("Mail", f"write to {NAME} about the trip", f"click Button '{NAME}'", "failed")
    (tmp_path / "decider").mkdir()
    (tmp_path / "decider" / "shadow.jsonl").write_text(json.dumps({"said": f"open {NAME}'s photos"}) + "\n")
    cfg = Settings(tmp_path / "settings.json")
    cfg.update({"rules": [f"never call {NAME} after nine", "keep replies short"]})
    (tmp_path / "backups" / "agents" / "x").mkdir(parents=True)
    (tmp_path / "backups" / "agents" / "x" / "notes.md").write_text(f"- {NAME} is Sam's friend\n- unrelated\n")
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "nova.log").write_text(f"you: tell {NAME} hi\nnova: done\n")
    mem.words.register(words.TextFiles("log", logs, "*.log", in_place=True))
    history = [{"role": "user", "content": [{"type": "text", "text": f"forget {NAME}"}]}]
    return st, mem, (rec, hear, act), history


def test_forgetting_a_name_leaves_it_in_no_store_and_no_file(tmp_path):
    st, mem, live, history = _plant(tmp_path)
    mem.snapshots.make("2027-03-01")                                   # yesterday's backup has it too
    before = mem.words.audit([NAME])
    assert sum(1 for n in before.values() if n) >= 15, before        # the name really is everywhere
    assert before["snapshots"] == 1
    talk = Talk(history)
    out = run_memory_tool("forget", {"items": [NAME], "words": [NAME]}, mem, None, st, None, holders=[talk])
    assert out.startswith("Forgotten")
    assert {k: v for k, v in mem.words.audit([NAME]).items() if v} == {}
    assert talk.holds(words.touching([NAME])) == 0
    assert "keep replies short" in json.dumps(json.loads((tmp_path / "settings.json").read_text()))   # the rest stays
    # the database stays open, as in the running Nova: neither its file nor its write-ahead log keeps the old text
    leaks = [str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*")
             if p.is_file() and p.name != "forget.key" and NAME.lower().encode() in p.read_bytes().lower()]
    assert leaks == []


def test_a_running_copy_cannot_write_a_forgotten_name_back(tmp_path):
    """Routines, hearing fixes and the activity list are kept in memory by the running Nova and saved whole later:
    the forget scrubs those copies, so the next save does not bring the name back."""
    st, mem, (rec, hear, act), _ = _plant(tmp_path)
    run_memory_tool("forget", {"items": [NAME], "words": [NAME]}, mem, None, st)
    rec._save()
    hear._save()
    act.save()
    for f in ("recipes.json", "hearing.json", "activity.json"):
        assert NAME not in (tmp_path / f).read_text(), f


def _written_names() -> set[str]:
    names = set()
    for p in ROOT.rglob("*.py"):
        src = p.read_text(encoding="utf-8")
        names |= set(re.findall(r'(?:paths\.DATA|data_dir\(\)|DATA|self\.data)\s*/\s*"([\w.-]+)', src))
        names |= {n.rstrip(".") for n in re.findall(r'Application Support/Nova/([\w.-]+)', src)}
        names |= set(re.findall(r"CREATE (?:VIRTUAL )?TABLE IF NOT EXISTS (\w+)", src))
    return names


def test_every_place_the_code_writes_is_scrubbed_or_said_to_hold_no_words():
    names = _written_names()
    assert {"nova.db", "messages", "recipes.json"} <= names                  # the scan finds the places
    unknown = sorted(n for n in names if n not in words.COVERED and n not in words.NO_USER_WORDS)
    assert unknown == [], f"decide where these keep the person's words: {unknown}"


def test_every_store_the_manifest_names_is_registered(tmp_path):
    st = Store(tmp_path / "nova.db")
    mem = Memory(tmp_path / "memory", store=st)
    registered = {s.name for s in default_stores(mem)}
    assert set(words.COVERED.values()) <= registered
