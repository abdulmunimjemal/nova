"""The bridge to Hermes and OpenClaw, against fake agent folders in tmp. Nothing here touches the real ones."""
import builtins
import fcntl
import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from novakit.integrations import agents_bridge as AB  # noqa: E402
from novakit.integrations import agents_files  # noqa: E402
from novakit.brain.memory.memory import Memory  # noqa: E402
from novakit.settings import Settings  # noqa: E402
from novakit.brain.memory.skills import Skills  # noqa: E402

D = "\n§\n"


def make_hermes(home: Path, user=(), notes=(), limits=None, bundled=("arxiv",), skills=None):
    h = home / ".hermes"
    (h / "memories").mkdir(parents=True)
    if user:
        (h / "memories" / "USER.md").write_text(D.join(user), encoding="utf-8")
    if notes:
        (h / "memories" / "MEMORY.md").write_text(D.join(notes), encoding="utf-8")
    lim = {"memory_char_limit": 2200, "user_char_limit": 1375, **(limits or {})}
    (h / "config.yaml").write_text("model:\n  default: some-model\nmemory:\n" + "".join(
        f"  {k}: {v}\n" for k, v in lim.items()), encoding="utf-8")
    (h / "skills").mkdir()
    (h / "skills" / ".bundled_manifest").write_text("".join(f"{b}:abc\n" for b in bundled), encoding="utf-8")
    for cat_name, desc in (skills or {}).items():
        d = h / "skills" / cat_name
        d.mkdir(parents=True)
        name = cat_name.split("/")[-1]
        (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {desc}\n---\n\n# {name}\n\n1. Do the thing.\n",
                                    encoding="utf-8")
    # secrets that must never be opened
    (h / "auth.json").write_text('{"token": "SECRET-AUTH"}', encoding="utf-8")
    (h / ".env").write_text("OPENROUTER_API_KEY=SECRET-ENV\n", encoding="utf-8")
    return h


USER_TEMPLATE = """# USER.md - About Your Human

- **Name:** Sam
- **What to call them:** Sam
- **Pronouns:** _(optional)_
- **Timezone:** Europe/Lisbon
- **Notes:**

## Context

_What do they care about? What projects are they working on?_

- Always answer in short sentences
"""


def make_openclaw(home: Path, user=USER_TEMPLATE, memory="# MEMORY.md\n\n- Lina is their co-founder at the startup\n"):
    root = home / ".openclaw"
    ws = root / "workspace"
    ws.mkdir(parents=True)
    (ws / "AGENTS.md").write_text("# AGENTS\n", encoding="utf-8")
    (ws / "SOUL.md").write_text("# SOUL\n", encoding="utf-8")
    if user is not None:
        (ws / "USER.md").write_text(user, encoding="utf-8")
    if memory is not None:
        (ws / "MEMORY.md").write_text(memory, encoding="utf-8")
    (root / "openclaw.json").write_text('{"apiKey": "SECRET-CLAW"}', encoding="utf-8")
    (root / "credentials").mkdir()
    (root / "credentials" / "oauth.json").write_text('{"t": "SECRET-OAUTH"}', encoding="utf-8")
    return root


def about(note):
    """Stands in for the model on this Mac (novakit/brain/decide/notes.py)."""
    return "people" if "Lina" in note else "projects" if "project" in note else None


@pytest.fixture
def env(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    nova = tmp_path / "nova"
    mem = Memory(nova / "memory")
    sk = Skills(nova / "skills")
    st = Settings(nova / "settings.json")
    # most tests exercise the full machinery: the user said "import and keep updated" and turned on two-way sharing
    st.update({"agents.hermes.mode": "keep_updated", "agents.openclaw.mode": "keep_updated", "agents.share": "both"})

    def bridge(**kw):
        b = AB.Bridge(mem, sk, st, hearing_path=nova / "hearing.json", data_dir=nova, home=home, env={}, **kw)
        b.sort = about
        return b
    return {"home": home, "nova": nova, "mem": mem, "skills": sk, "settings": st, "bridge": bridge}


def hermes_entries(h: Path, name="USER.md"):
    p = h / "memories" / name
    return [e.strip() for e in p.read_text(encoding="utf-8").split(D) if e.strip()] if p.exists() else []


# ---- detection ---------------------------------------------------------------------------------------------
def test_detects_nothing_then_both(env):
    b = env["bridge"]()
    assert b.detect(force=True) == {}
    make_hermes(env["home"])
    make_openclaw(env["home"])
    found = b.detect(force=True)
    assert set(found) == {"hermes", "openclaw"}
    assert found["openclaw"].workspace == env["home"] / ".openclaw" / "workspace"


def test_detect_env_overrides_and_settings_off(env, tmp_path):
    other = tmp_path / "elsewhere"
    (other / "memories").mkdir(parents=True)
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "MEMORY.md").write_text("- a fact about the user here\n", encoding="utf-8")
    b = AB.Bridge(env["mem"], env["skills"], env["settings"], data_dir=env["nova"], home=env["home"],
                  env={"HERMES_HOME": str(other), "OPENCLAW_WORKSPACE_DIR": str(ws)})
    found = b.detect(force=True)
    assert found["hermes"].root == other and found["openclaw"].workspace == ws
    env["settings"].update({"agents.hermes.enabled": "off", "agents.openclaw.enabled": "off"})
    assert b.detect(force=True) == {}


def test_legacy_clawdbot_workspace(env):
    ws = env["home"] / ".clawdbot" / "workspace"
    ws.mkdir(parents=True)
    (ws / "SOUL.md").write_text("x", encoding="utf-8")
    assert agents_files.find_openclaw(env["home"], {}).workspace == ws


# ---- import ------------------------------------------------------------------------------------------------
def test_import_tags_classifies_and_never_duplicates(env):
    make_hermes(env["home"], user=["Sam lives in Lisbon and prefers short answers"],
                notes=["Lina is their co-founder", "The Atlas project launched in December",
                       "Terminal tool needs --no-pager"])
    env["mem"].add("projects", "The Atlas project launched in December")       # Nova knew it already
    b = env["bridge"]()
    r = b.sync("test", force_detect=True)
    assert r["imported"] == 2
    assert env["mem"].entries("user") == ["[Hermes] Sam lives in Lisbon and prefers short answers"]
    assert env["mem"].entries("people") == ["[Hermes] Lina is their co-founder"]
    assert env["mem"].entries("projects") == ["The Atlas project launched in December"]   # no duplicate
    assert not any("Terminal" in e for s in ("user", "people", "projects") for e in env["mem"].entries(s))
    r2 = b.sync("again")
    assert r2["imported"] == 0
    assert len(env["mem"].entries("user")) == 1 and len(env["mem"].entries("people")) == 1
    # a fresh bridge with the saved ledger does not re-import either
    assert env["bridge"]().sync("restart", force_detect=True)["imported"] == 0
    hist = [json.loads(x) for x in (env["nova"] / "memory" / "history.jsonl").read_text().splitlines()]
    assert {h["source"] for h in hist if h["new"] and h["new"].startswith("[Hermes]")} == {"hermes"}


def test_openclaw_template_import(env):
    make_openclaw(env["home"])
    b = env["bridge"]()
    b.sync("t", force_detect=True)
    user = env["mem"].entries("user")
    assert "[OpenClaw] Name: Sam" in user and "[OpenClaw] Timezone: Europe/Lisbon" in user
    assert "[OpenClaw] Always answer in short sentences" in user
    assert not any("Pronouns" in u or "Notes" in u or "care about" in u for u in user)
    assert env["mem"].entries("people") == ["[OpenClaw] Lina is their co-founder at the startup"]


def test_removed_upstream_drops_unchanged_copy(env):
    h = make_hermes(env["home"], user=["Sam drinks tea", "Sam runs at 6am"])
    b = env["bridge"]()
    b.sync("t", force_detect=True)
    assert len(env["mem"].entries("user")) == 2
    (h / "memories" / "USER.md").write_text("Sam runs at 6am", encoding="utf-8")
    b.sync("t2")
    assert env["mem"].entries("user") == ["[Hermes] Sam runs at 6am"]


# ---- export ------------------------------------------------------------------------------------------------
def test_two_way_hermes_format_lock_and_backup(env):
    h = make_hermes(env["home"], user=["Sam lives in Lisbon"], notes=["Server uses port 8080 here"])
    env["mem"].add("user", "Sam prefers short spoken answers")
    env["mem"].add("people", "Priya is their co-founder")
    b = env["bridge"]()
    r = b.sync("t", force_detect=True)
    assert r["exported"] >= 2
    raw = (h / "memories" / "USER.md").read_text(encoding="utf-8")
    assert raw == D.join(["Sam lives in Lisbon", "[Nova] Sam prefers short spoken answers"])
    assert hermes_entries(h, "MEMORY.md") == ["Server uses port 8080 here", "[Nova] Priya is their co-founder"]
    assert (h / "memories" / "USER.md.lock").exists()                     # Hermes's own lock file
    assert oct((h / "memories" / "USER.md.lock").stat().st_mode & 0o777) == "0o600"
    backs = list((env["nova"] / "backups" / "agents").glob("hermes-*"))
    assert len(backs) == 1
    assert (backs[0] / "user-USER.md").read_text(encoding="utf-8") == "Sam lives in Lisbon"   # before the write
    # the Hermes entry came back as an import, the Nova one is not re-imported or re-exported
    b.sync("again")
    assert hermes_entries(h).count("[Nova] Sam prefers short spoken answers") == 1
    assert env["mem"].entries("user") == ["Sam prefers short spoken answers", "[Hermes] Sam lives in Lisbon"]


def test_no_backup_no_write(env, monkeypatch):
    h = make_hermes(env["home"], user=["Sam lives in Lisbon"])
    env["mem"].add("user", "Sam prefers tea")
    b = env["bridge"]()
    monkeypatch.setattr(b, "backup", lambda agent: None)
    b.sync("t", force_detect=True)
    assert hermes_entries(h) == ["Sam lives in Lisbon"]


def test_openclaw_section_written_user_lines_untouched(env):
    root = make_openclaw(env["home"])
    env["mem"].add("user", "Sam prefers short spoken answers")
    env["mem"].add("projects", "Atlas is their security testing startup")
    b = env["bridge"]()
    b.sync("t", force_detect=True)
    ws = root / "workspace"
    user = (ws / "USER.md").read_text(encoding="utf-8")
    assert user.startswith(USER_TEMPLATE.rstrip("\n"))
    assert "## From Nova" in user and "- [Nova] Sam prefers short spoken answers" in user
    mem = (ws / "MEMORY.md").read_text(encoding="utf-8")
    assert "- Lina is their co-founder at the startup" in mem and "- [Nova] Atlas is their security testing startup" in mem
    # the relayed OpenClaw facts are not written back to OpenClaw, and a second sync changes nothing
    before = (user, mem)
    b.sync("again")
    assert ((ws / "USER.md").read_text(encoding="utf-8"), (ws / "MEMORY.md").read_text(encoding="utf-8")) == before
    assert user.count("[OpenClaw]") == 0


def test_hermes_fact_relayed_to_openclaw(env):
    make_hermes(env["home"], user=["Sam lives in Lisbon"])
    root = make_openclaw(env["home"], user="# USER.md\n", memory=None)
    env["bridge"]().sync("t", force_detect=True)
    assert "- [Hermes] Sam lives in Lisbon" in (root / "workspace" / "USER.md").read_text(encoding="utf-8")


def test_limits_respected(env):
    h = make_hermes(env["home"], user=["Sam lives in Lisbon"], limits={"user_char_limit": 40})
    env["mem"].add("user", "Sam prefers short spoken answers in the morning")
    r = env["bridge"]().sync("t", force_detect=True)
    assert hermes_entries(h) == ["Sam lives in Lisbon"]
    assert any("full" in s for s in r["skipped"])


def test_hermes_drift_refused(env):
    h = make_hermes(env["home"], limits={"user_char_limit": 50})
    (h / "memories" / "USER.md").write_text("x" * 80, encoding="utf-8")     # free text over the limit
    env["mem"].add("user", "Sam prefers tea")
    env["bridge"]().sync("t", force_detect=True)
    assert (h / "memories" / "USER.md").read_text(encoding="utf-8") == "x" * 80


def test_openclaw_user_cap(env):
    root = make_openclaw(env["home"], user="# USER.md\n\n" + ("filler line about nothing much\n" * 132), memory=None)
    env["mem"].add("user", "Sam prefers short spoken answers in the morning")
    r = env["bridge"]().sync("t", force_detect=True)
    assert "From Nova" not in (root / "workspace" / "USER.md").read_text(encoding="utf-8")
    assert any("full" in s for s in r["skipped"])


def test_waits_for_hermes_lock(env):
    h = make_hermes(env["home"], user=["Sam lives in Lisbon"])
    env["mem"].add("user", "Sam prefers tea")
    b = env["bridge"]()
    b.detect(force=True)
    lock = h / "memories" / "USER.md.lock"
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    done = threading.Event()
    t = threading.Thread(target=lambda: (b.sync("t"), done.set()), daemon=True)
    t.start()
    time.sleep(0.4)
    assert not done.is_set()                    # blocked on Hermes's lock
    assert hermes_entries(h) == ["Sam lives in Lisbon"]
    fcntl.flock(fd, fcntl.LOCK_UN)
    os.close(fd)
    assert done.wait(5)
    assert "[Nova] Sam prefers tea" in hermes_entries(h)


def test_privacy_and_kinds(env):
    h = make_hermes(env["home"], user=["Sam lives in Lisbon"])
    env["mem"].add("user", "Sam keeps a secret recipe")
    env["mem"].add("user", "Sam keeps the screen brightness low")
    env["mem"].add("nova", "Chrome needs a second click on the Gmail tab")
    env["mem"].add("user", "Sam prefers tea")
    env["bridge"]().sync("t", force_detect=True)
    out = hermes_entries(h) + hermes_entries(h, "MEMORY.md")
    assert "[Nova] Sam prefers tea" in out
    assert not any("secret" in e or "screen" in e or "Chrome" in e for e in out)


def test_corrections_one_entry_updated_in_place(env):
    h = make_hermes(env["home"], user=["Sam lives in Lisbon"])
    (env["nova"] / "hearing.json").write_text(json.dumps({"next reason": "NexReason", "next risen": "NexReason"}))
    b = env["bridge"]()
    b.sync("t", force_detect=True)
    corr = [e for e in hermes_entries(h) if "spellings" in e]
    assert corr == ["[Nova] Right spellings of names the user says (speech-to-text often mishears them): NexReason."]
    (env["nova"] / "hearing.json").write_text(json.dumps({"next reason": "NexReason", "pre ya": "Priya"}))
    b.sync("t2")
    corr = [e for e in hermes_entries(h) if "spellings" in e]
    assert corr == ["[Nova] Right spellings of names the user says (speech-to-text often mishears them): NexReason, Priya."]


# ---- conflicts -----------------------------------------------------------------------------------------------
def test_conflict_newest_wins_never_deletes_theirs(env):
    h = make_hermes(env["home"], user=["Sam lives in Lisbon"])
    b = env["bridge"]()
    b.sync("t", force_detect=True)
    env["mem"].add("user", "Sam drinks coffee")
    b.sync("export")
    assert "[Nova] Sam drinks coffee" in hermes_entries(h)
    # Nova's newer fact replaces the one from Hermes, and its own exported one
    env["mem"].replace("user", "Lisbon", "Sam moved to Porto in December")
    env["mem"].replace("user", "coffee", "Sam drinks tea, not coffee")
    b.sync("changes")
    entries = hermes_entries(h)
    assert "Sam lives in Lisbon" in entries                                  # theirs, untouched
    assert any(e.startswith("[Nova] Sam moved to Porto in December (newer than: Sam lives in Lisbon")
               for e in entries)
    assert "[Nova] Sam drinks tea, not coffee" in entries                   # own entry replaced in place
    assert "[Nova] Sam drinks coffee" not in entries
    b.sync("again")
    assert not any("[Hermes] Sam lives in Lisbon" == e for e in env["mem"].entries("user"))   # not re-imported
    assert len([e for e in hermes_entries(h) if "Porto" in e]) == 1


def test_openclaw_conflict_daily_note(env):
    root = make_openclaw(env["home"], user="# USER.md\n\n- Sam lives in Lisbon\n", memory=None)
    b = env["bridge"]()
    b.sync("t", force_detect=True)
    env["mem"].replace("user", "Lisbon", "Sam moved to Porto")
    b.sync("changes")
    ws = root / "workspace"
    assert "- Sam lives in Lisbon" in (ws / "USER.md").read_text(encoding="utf-8")
    notes = list((ws / "memory").glob("*.md"))
    assert len(notes) == 1 and "[Nova] Update: Sam moved to Porto" in notes[0].read_text(encoding="utf-8")


def test_removed_in_nova_stays_removed(env):
    h = make_hermes(env["home"], user=["Sam lives in Lisbon"])
    b = env["bridge"]()
    b.sync("t", force_detect=True)
    env["mem"].remove("user", "Lisbon")
    b.sync("t2")
    assert env["mem"].entries("user") == []
    assert hermes_entries(h) == ["Sam lives in Lisbon"]        # never deleted in Hermes


# ---- secrets ------------------------------------------------------------------------------------------------
def test_secrets_never_opened(env, monkeypatch):
    make_hermes(env["home"], user=["Sam lives in Lisbon"], skills={"research/own-skill": "Use when x. Does y."})
    make_openclaw(env["home"])
    env["mem"].add("user", "Sam prefers tea")
    opened = []
    real_open, real_io_open = builtins.open, io.open

    def spy(f, *a, **k):
        opened.append(str(f))
        return real_open(f, *a, **k)

    def spy_io(f, *a, **k):
        opened.append(str(f))
        return real_io_open(f, *a, **k)
    monkeypatch.setattr(builtins, "open", spy)
    monkeypatch.setattr(io, "open", spy_io)
    b = env["bridge"]()
    b.sync("t", force_detect=True)
    b.status_text()
    monkeypatch.setattr(builtins, "open", real_open)
    monkeypatch.setattr(io, "open", real_io_open)
    bad = [p for p in opened if p.endswith(("auth.json", ".env", "openclaw.json", "oauth.json"))]
    assert bad == [] and opened                      # it did read files, just never those
    with pytest.raises(agents_files.SecretPathError):
        agents_files.read_text(env["home"] / ".hermes" / "auth.json")
    with pytest.raises(agents_files.SecretPathError):
        agents_files.read_text(env["home"] / ".openclaw" / "credentials" / "oauth.json", env["home"] / ".openclaw")
    for f in (env["nova"] / "memory").glob("*.md"):
        assert "SECRET" not in f.read_text()


# ---- skills -------------------------------------------------------------------------------------------------
def test_skills_import_own_only_no_overwrite(env):
    make_hermes(env["home"], skills={"research/arxiv": "Use when searching papers.",
                                     "research/shorts-benchmark": "Use when benchmarking channels.",
                                     "media/clip-notes": "Use when noting clips."})
    env["skills"].save("clip-notes", "Use when Nova notes clips.", "Nova's own steps.")
    b = env["bridge"]()
    r = b.sync("t", force_detect=True)
    names = {s["name"] for s in env["skills"].index()}
    assert "shorts-benchmark" in names and "arxiv" not in names
    assert "Nova's own steps." in env["skills"].read("clip-notes")
    text = env["skills"].read("shorts-benchmark")
    assert "created_by: hermes" in text and "Imported from Hermes" in text
    assert r["skills"] == 1 and b.sync("again")["skills"] == 0


# ---- modes --------------------------------------------------------------------------------------------------
def test_import_only_and_off(env):
    h = make_hermes(env["home"], user=["Sam lives in Lisbon"])
    env["mem"].add("user", "Sam prefers tea")
    env["settings"].update({"agents.share": "import"})
    b = env["bridge"]()
    b.sync("t", force_detect=True)
    assert hermes_entries(h) == ["Sam lives in Lisbon"]
    assert "[Hermes] Sam lives in Lisbon" in env["mem"].entries("user")
    assert not (env["nova"] / "backups").exists()
    env["settings"].update({"agents.share": "off"})
    (h / "memories" / "USER.md").write_text(D.join(["Sam lives in Lisbon", "Sam likes chess"]))
    b.sync("t2")
    assert not any("chess" in e for e in env["mem"].entries("user"))


def test_watch_signature(env):
    h = make_hermes(env["home"], user=["Sam lives in Lisbon"])
    b = env["bridge"]()
    b.sync("t", force_detect=True)
    assert not b.changed()
    time.sleep(0.01)
    (h / "memories" / "USER.md").write_text(D.join(["Sam lives in Lisbon", "Sam likes chess"]))
    assert b.changed()


# ---- hand-off and voice ---------------------------------------------------------------------------------------
class FakeProc:
    def __init__(self, out, err="", code=0):
        self.stdout, self.stderr, self.returncode = out, err, code


def test_ask_hermes_builds_safe_command_and_saves(env, tmp_path):
    h = make_hermes(env["home"])
    cli = tmp_path / "hermes"
    cli.write_text("#!/bin/sh\nexit 0\n")
    cli.chmod(0o755)
    calls = []

    def runner(cmd, **kw):
        calls.append((cmd, kw))
        return FakeProc("Here is the research summary. It has three parts. More detail follows.",
                        "\nsession_id: 20261216_abc\n")
    b = env["bridge"](runner=runner)
    b.env.update(HERMES_HOME="/h", OPENAI_API_KEY="not for it")
    b.detect(force=True)
    b._agents["hermes"].cli = lambda: str(cli)
    out = b.ask("hermes", "Research the best vector databases", wait=True)
    cmd, kw = calls[0]
    assert cmd[:6] == [str(cli), "chat", "--query-file", "-", "-Q", "--source"] and "-z" not in cmd
    assert kw["input"] == "Research the best vector databases"
    assert kw["env"]["HERMES_HOME"] == "/h" and "OPENAI_API_KEY" not in kw["env"]
    assert out.startswith("Here is the research summary.")
    job = next(iter(b.jobs.values()))
    saved = Path(job["path"]).read_text()
    assert "session: 20261216_abc" in saved and "Research the best vector databases" in saved
    assert h.exists()


def test_a_stop_ends_a_job_and_what_it_started(env, tmp_path):
    """Said stop, ask_agent's stop and quitting all end the agent's whole process group, and nothing is announced."""
    make_hermes(env["home"])
    cli, child = tmp_path / "hermes", tmp_path / "child"
    cli.write_text(f"#!/bin/sh\nsleep 60 &\necho $! > {child}\nwait\n")
    cli.chmod(0o755)
    for stop in ("cancel", "said"):
        child.unlink(missing_ok=True)
        b, said, heard = env["bridge"](), threading.Event(), []
        b.detect(force=True)
        b._agents["hermes"].cli = lambda: str(cli)
        b.ask("hermes", "A long job", on_done=heard.append, should_stop=said.is_set)
        wait_for(lambda: child.exists() and child.read_text().strip())
        pid = int(child.read_text())
        assert b.cancel() == ["Hermes"] if stop == "cancel" else said.set() is None
        job = next(iter(b.jobs.values()))
        wait_for(lambda: not job["running"])
        assert not alive(pid) and not heard and not job["ok"] and "stopped" in job["answer"]


def wait_for(true, seconds=10):
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end, "it did not happen"
        time.sleep(0.02)


def alive(pid: int) -> bool:
    return bool(subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip().strip("Z"))


def test_ask_gated_on_his_turn(env):
    make_hermes(env["home"])

    class B:
        turn_from_user = False
    br = B()
    br.agents = env["bridge"](runner=lambda *a, **k: pytest.fail("must not run"))
    assert AB.run_tool(br, {"action": "ask", "agent": "hermes", "task": "x"}).startswith("Refused")
    env["settings"].update({"agents.ask.enabled": "off"})
    br.turn_from_user = True
    assert "off" in AB.run_tool(br, {"action": "ask", "agent": "hermes", "task": "x"})


def test_openclaw_answer_parsing():
    a = agents_files.OpenClaw(Path("/tmp/x"))
    out, sid = a.parse_answer(json.dumps({"result": {"payloads": [{"text": "Done."}], "meta": {"sessionId": "s1"}}}), "")
    assert out == "Done." and sid == "s1"
    assert a.ask_command("openclaw", {"agent_id": "main"}, 60)[:4] == ["openclaw", "agent", "--agent", "main"]


def test_settings_validation(env):
    st = env["settings"]
    assert Settings(env["nova"] / "fresh.json").get()["agents"]["share"] == "import"
    assert Settings(env["nova"] / "fresh.json").get()["agents"]["hermes"]["mode"] == "keep_updated"
    assert st.update({"agents.share": "read only"}).startswith("Changed")
    assert st.get()["agents"]["share"] == "import"
    assert st.update({"agents.share_kinds": "user, people"}).startswith("Changed")
    assert st.get()["agents"]["share_kinds"] == ["user", "people"]
    assert st.update({"agents.share_kinds": "user, screen"}).startswith("Nothing changed")
    assert st.update({"agents": {"poll_seconds": "5"}}).startswith("Nothing changed")
    assert st.update({"agents.hermes.home": "relative/path"}).startswith("Nothing changed")
    assert st.update({"agents.hermes.home": "~/.hermes"}).startswith("Changed")

    assert st.update({"agents.hermes.mode": "import and keep updated"}).startswith("Nothing changed")  # already
    assert st.update({"agents.hermes.mode": "keep separate"}).startswith("Changed")
    assert st.get()["agents"]["hermes"]["mode"] == "separate"
    assert st.update({"agents.hermes.mode": "maybe"}).startswith("Nothing changed")


# ---- the user's consent and the onboarding API -------------------------------------------------------------------
@pytest.fixture
def fresh(env):
    """Not asked yet (mode "ask"), import-only: the bridge's consent path, which "ask" still offers."""
    st = Settings(env["nova"] / "fresh-settings.json")
    st.update({"agents.hermes.mode": "ask", "agents.openclaw.mode": "ask"})
    env["settings"] = st

    def bridge(**kw):
        b = AB.Bridge(env["mem"], env["skills"], st, hearing_path=env["nova"] / "hearing.json",
                      data_dir=env["nova"], home=env["home"], env={}, **kw)
        b.sort = about
        return b
    env["bridge"] = bridge
    return env


def test_shipped_defaults_import_read_only_without_asking(env):
    """Since 16 Dec setup asks nothing: Nova imports what Hermes knows and keeps it updated, read-only."""
    st = Settings(env["nova"] / "shipped-settings.json")
    assert st.get()["agents"]["hermes"]["mode"] == "keep_updated" and st.get()["agents"]["share"] == "import"
    h = make_hermes(env["home"], user=["Sam lives in Lisbon"])
    b = AB.Bridge(env["mem"], env["skills"], st, hearing_path=env["nova"] / "hearing.json", data_dir=env["nova"],
                  home=env["home"], env={})
    b.sync("start", force_detect=True)
    assert "[Hermes] Sam lives in Lisbon" in env["mem"].entries("user")
    assert hermes_entries(h) == ["Sam lives in Lisbon"]                         # never written
    assert not (env["nova"] / "backups").exists()
    assert AB.pending(b) == []                                                   # nothing to ask


def test_ask_mode_imports_nothing_until_asked_and_never_writes(fresh):
    h = make_hermes(fresh["home"], user=["Sam lives in Lisbon"])
    fresh["mem"].add("user", "Sam prefers tea")
    b = fresh["bridge"]()
    r = b.sync("start", force_detect=True)
    assert r["agents"] == [] and r["imported"] == 0
    assert fresh["mem"].entries("user") == ["Sam prefers tea"]
    assert hermes_entries(h) == ["Sam lives in Lisbon"]
    assert not (fresh["nova"] / "backups").exists()
    assert "haven't told me yet" in b.status_text("hermes")


def test_detect_api_counts_and_question(fresh):
    make_hermes(fresh["home"], user=["Sam lives in Lisbon"], notes=["Lina is their sister", "Terminal needs -y"],
                skills={"research/own-skill": "Use when x. Does y.", "research/arxiv": "Use when papers."})
    b = fresh["bridge"]()
    found = AB.detect(b)
    assert len(found) == 1
    d = found[0]
    assert d["agent"] == "hermes" and d["mode"] == "ask"
    assert d["question"] == "Hermes found on this Mac. Import what it knows about you?"
    assert [o["id"] for o in d["options"]] == ["keep_updated", "once", "separate"]
    assert [o["label"] for o in d["options"]] == ["Import and keep updated", "Import once", "Keep separate"]
    assert d["counts"] == {"user": 1, "people": 1, "projects": 0, "kept_there": 1, "skills": 1, "skills_total": 2}
    assert AB.pending(b) == found
    assert fresh["mem"].entries("user") == []                       # detect is read-only


def test_import_once_then_ignores_later_changes(fresh):
    h = make_hermes(fresh["home"], user=["Sam lives in Lisbon"])
    b = fresh["bridge"]()
    r = AB.import_now("hermes", "once", b)
    assert r["ok"] and r["imported"] == 1 and r["by_section"] == {"user": 1}
    assert r["message"] == "Imported from Hermes: 1 about you."
    assert fresh["settings"].get()["agents"]["hermes"]["mode"] == "once"
    (h / "memories" / "USER.md").write_text(D.join(["Sam lives in Lisbon", "Sam likes chess"]))
    b.sync("change")
    assert fresh["mem"].entries("user") == ["[Hermes] Sam lives in Lisbon"]
    assert AB.pending(b) == []
    assert hermes_entries(h) == ["Sam lives in Lisbon", "Sam likes chess"]   # never written
    assert not (fresh["nova"] / "backups").exists()


def test_import_keep_updated_reads_new_knowledge(fresh):
    h = make_hermes(fresh["home"], user=["Sam lives in Lisbon"])
    fresh["mem"].add("user", "Sam prefers tea")
    b = fresh["bridge"]()
    r = AB.import_now("hermes", "keep_updated", b)
    assert r["message"].endswith("Nova will keep reading what it learns.")
    (h / "memories" / "USER.md").write_text(D.join(["Sam lives in Lisbon", "Sam likes chess"]))
    assert b.changed()
    b.sync("change")
    assert "[Hermes] Sam likes chess" in fresh["mem"].entries("user")
    assert hermes_entries(h) == ["Sam lives in Lisbon", "Sam likes chess"]   # import mode: read-only
    assert not (fresh["nova"] / "backups").exists()


def test_keep_separate_and_voice(fresh):
    make_hermes(fresh["home"], user=["Sam lives in Lisbon"])
    b = fresh["bridge"]()
    r = AB.import_now("hermes", "separate", b)
    assert r["ok"] and r["imported"] == 0 and "Kept separate" in r["message"]
    assert fresh["mem"].entries("user") == []
    assert AB.import_now("nobody", "once", b)["ok"] is False


def test_api_never_raises(fresh, monkeypatch):
    b = fresh["bridge"]()
    monkeypatch.setattr(b, "describe", lambda: 1 / 0)
    assert AB.detect(b) == []
    monkeypatch.setattr(b, "import_now", lambda *a, **k: 1 / 0)
    assert AB.import_now("hermes", "once", b)["ok"] is False
