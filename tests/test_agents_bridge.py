"""The bridge to Hermes and OpenClaw, against fake agent folders in tmp. Nothing here touches the real ones."""
import builtins
import fcntl
import io
import os
import subprocess
import threading
import time
from pathlib import Path

import pytest

from novakit.integrations import agents_bridge as AB
from novakit.brain.tools import BrainToolsMixin
from novakit.core.types import Origin, Turn
from novakit.integrations import agents_base as AFbase
from novakit.brain.memory.memory import Memory
from novakit.settings import Settings
from novakit.brain.memory.skills import Skills

D = "\n§\n"


def make_hermes(home: Path, user=(), notes=(), limits=None, skills=None):
    h = home / ".hermes"
    (h / "memories").mkdir(parents=True)
    if user:
        (h / "memories" / "USER.md").write_text(D.join(user), encoding="utf-8")
    if notes:
        (h / "memories" / "MEMORY.md").write_text(D.join(notes), encoding="utf-8")
    lim = {"memory_char_limit": 2200, "user_char_limit": 1375, **(limits or {})}
    (h / "config.yaml").write_text("memory:\n" + "".join(f"  {k}: {v}\n" for k, v in lim.items()), encoding="utf-8")
    (h / "skills").mkdir()
    (h / "skills" / ".bundled_manifest").write_text("arxiv:abc\n", encoding="utf-8")
    for cat_name, desc in (skills or {}).items():
        (h / "skills" / cat_name).mkdir(parents=True)
        name = cat_name.split("/")[-1]
        (h / "skills" / cat_name / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {desc}\n---\n\n1. Do it.\n")
    (h / "auth.json").write_text('{"token": "SECRET-AUTH"}', encoding="utf-8")
    (h / ".env").write_text("OPENROUTER_API_KEY=SECRET-ENV\n", encoding="utf-8")
    return h


def make_openclaw(home: Path):
    root = home / ".openclaw"
    (root / "workspace").mkdir(parents=True)
    (root / "workspace" / "USER.md").write_text("# USER.md\n\n- **Name:** Sam\n- **Pronouns:** _(optional)_\n")
    (root / "openclaw.json").write_text('{"apiKey": "SECRET-CLAW"}', encoding="utf-8")
    (root / "credentials").mkdir()
    (root / "credentials" / "oauth.json").write_text('{"t": "SECRET-OAUTH"}', encoding="utf-8")
    return root


@pytest.fixture
def env(tmp_path):
    home, nova = tmp_path / "home", tmp_path / "nova"
    home.mkdir()
    mem, sk, st = Memory(nova / "memory"), Skills(nova / "skills"), Settings(nova / "settings.json")
    st.update({"agents.hermes.mode": "keep_updated", "agents.openclaw.mode": "keep_updated", "agents.share": "both"})

    def bridge(settings=st, **kw):
        b = AB.Bridge(mem, sk, settings, hearing_path=nova / "hearing.json", data_dir=nova, home=home, env={}, **kw)
        b.sort = lambda note: "people" if "Lina" in note else None
        return b
    return {"home": home, "nova": nova, "mem": mem, "skills": sk, "settings": st, "bridge": bridge}


def entries(h: Path, name="USER.md"):
    p = h / "memories" / name
    return [e.strip() for e in p.read_text(encoding="utf-8").split(D) if e.strip()] if p.exists() else []


def test_import_sorts_and_never_duplicates(env):
    make_hermes(env["home"], user=["Sam lives in Lisbon"], notes=["Lina is their co-founder", "Terminal needs -y"])
    b = env["bridge"]()
    assert b.sync("t", force_detect=True)["imported"] == 2
    assert env["mem"].entries("user") == ["[Hermes] Sam lives in Lisbon"]
    assert env["mem"].entries("people") == ["[Hermes] Lina is their co-founder"]
    assert b.sync("again")["imported"] == 0 and env["bridge"]().sync("restart", force_detect=True)["imported"] == 0


def test_export_keeps_their_entries_backs_up_first_and_respects_limits(env, monkeypatch):
    h = make_hermes(env["home"], user=["Sam lives in Lisbon"], limits={"user_char_limit": 60})
    env["mem"].add("user", "Sam prefers tea")
    env["mem"].add("user", "Sam prefers short spoken answers in the morning")
    b = env["bridge"]()
    r = b.sync("t", force_detect=True)
    assert entries(h) == ["Sam lives in Lisbon", "[Nova] Sam prefers tea"] and any("full" in s for s in r["skipped"])
    backs = list((env["nova"] / "backups" / "agents").glob("hermes-*"))
    assert (backs[0] / "user-USER.md").read_text(encoding="utf-8") == "Sam lives in Lisbon"
    b.sync("again")
    assert entries(h).count("[Nova] Sam prefers tea") == 1


def test_no_backup_no_write(env, monkeypatch):
    h = make_hermes(env["home"], user=["Sam lives in Lisbon"])
    env["mem"].add("user", "Sam prefers tea")
    b = env["bridge"]()
    monkeypatch.setattr(b, "backup", lambda agent: None)
    b.sync("t", force_detect=True)
    assert entries(h) == ["Sam lives in Lisbon"]


def test_waits_for_hermes_lock(env):
    h = make_hermes(env["home"], user=["Sam lives in Lisbon"])
    env["mem"].add("user", "Sam prefers tea")
    b = env["bridge"]()
    b.detect(force=True)
    fd = os.open(h / "memories" / "USER.md.lock", os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    done = threading.Event()
    threading.Thread(target=lambda: (b.sync("t"), done.set()), daemon=True).start()
    time.sleep(0.4)
    assert not done.is_set() and entries(h) == ["Sam lives in Lisbon"]
    fcntl.flock(fd, fcntl.LOCK_UN)
    os.close(fd)
    assert done.wait(5) and "[Nova] Sam prefers tea" in entries(h)


def test_private_kinds_are_never_shared(env):
    h = make_hermes(env["home"], user=["Sam lives in Lisbon"])
    env["mem"].add("user", "Sam keeps a secret recipe")
    env["mem"].add("nova", "Chrome needs a second click on the Gmail tab")
    env["mem"].add("user", "Sam prefers tea")
    env["bridge"]().sync("t", force_detect=True)
    out = entries(h) + entries(h, "MEMORY.md")
    assert "[Nova] Sam prefers tea" in out and not any("secret" in e or "Chrome" in e for e in out)


def test_conflicts_and_removals_never_delete_theirs(env):
    h = make_hermes(env["home"], user=["Sam lives in Lisbon", "Sam drinks coffee"])
    b = env["bridge"]()
    b.sync("t", force_detect=True)
    env["mem"].replace("user", "Lisbon", "Sam moved to Porto")
    env["mem"].remove("user", "coffee")
    b.sync("changes")
    b.sync("again")
    assert {"Sam lives in Lisbon", "Sam drinks coffee"} <= set(entries(h))
    assert len([e for e in entries(h) if "Porto" in e]) == 1
    assert not any("coffee" in e or "Lisbon" in e for e in env["mem"].entries("user"))


def test_secret_files_are_never_opened(env, monkeypatch):
    make_hermes(env["home"], user=["Sam lives in Lisbon"], skills={"research/own": "Use when x."})
    make_openclaw(env["home"])
    env["mem"].add("user", "Sam prefers tea")
    opened, real_open, real_io_open = [], builtins.open, io.open
    monkeypatch.setattr(builtins, "open", lambda f, *a, **k: opened.append(str(f)) or real_open(f, *a, **k))
    monkeypatch.setattr(io, "open", lambda f, *a, **k: opened.append(str(f)) or real_io_open(f, *a, **k))
    b = env["bridge"]()
    b.sync("t", force_detect=True)
    b.status_text()
    monkeypatch.undo()
    assert opened and not [p for p in opened if p.endswith(("auth.json", ".env", "openclaw.json", "oauth.json"))]
    with pytest.raises(AFbase.SecretPathError):
        AFbase.read_text(env["home"] / ".hermes" / "auth.json")
    assert not any("SECRET" in f.read_text() for f in (env["nova"] / "memory").glob("*.md"))


def test_skills_import_their_own_only_and_never_overwrite(env):
    make_hermes(env["home"], skills={"research/arxiv": "Use when papers.", "media/clips": "Use when clips.",
                                     "research/bench": "Use when benchmarking."})
    env["skills"].save("clips", "Use when Nova notes clips.", "Nova's own steps.")
    env["bridge"]().sync("t", force_detect=True)
    names = {s["name"] for s in env["skills"].index()}
    assert "bench" in names and "arxiv" not in names and "Nova's own steps." in env["skills"].read("clips")


@pytest.mark.parametrize("mode", ["ask", "once", "default"])
def test_import_modes_never_write_to_the_agent(env, mode):
    st = Settings(env["nova"] / f"{mode}.json")
    if mode == "ask":
        st.update({"agents.hermes.mode": "ask"})
    h = make_hermes(env["home"], user=["Sam lives in Lisbon"])
    env["mem"].add("user", "Sam prefers tea")
    b = env["bridge"](settings=st)
    if mode == "once":
        AB.import_now("hermes", "once", b)
    b.sync("start", force_detect=True)
    (h / "memories" / "USER.md").write_text(D.join(["Sam lives in Lisbon", "Sam likes chess"]))
    b.sync("change")
    assert entries(h) == ["Sam lives in Lisbon", "Sam likes chess"] and not (env["nova"] / "backups").exists()
    got = env["mem"].entries("user")
    assert ("[Hermes] Sam lives in Lisbon" in got) == (mode != "ask")
    assert ("[Hermes] Sam likes chess" in got) == (mode == "default")


def test_ask_only_on_the_users_turn_and_without_nova_keys(env, tmp_path):
    make_hermes(env["home"])
    br = type("B", (), {"turn": Turn(Origin.AGENT)})()
    br.agents = env["bridge"](runner=lambda *a, **k: pytest.fail("must not run"))
    assert BrainToolsMixin._run_tool(br, "agents", {"action": "ask", "agent": "hermes", "task": "x"}).startswith("Refused")
    cli, calls = tmp_path / "hermes", []
    cli.write_text("#!/bin/sh\nexit 0\n")
    cli.chmod(0o755)
    b = env["bridge"](runner=lambda cmd, **kw: calls.append(kw) or type("P", (), {"stdout": "Done.", "stderr": "",
                                                                                   "returncode": 0})())
    b.env.update(HERMES_HOME="/h", OPENAI_API_KEY="not for it")
    b.detect(force=True)
    b._agents["hermes"].cli = lambda: str(cli)
    assert b.ask("hermes", "Research vector databases", wait=True).startswith("Done.")
    assert calls[0]["input"] == "Research vector databases" and "OPENAI_API_KEY" not in calls[0]["env"]


def test_a_stop_ends_the_job_and_everything_it_started(env, tmp_path):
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
        b.cancel() if stop == "cancel" else said.set()
        job = next(iter(b.jobs.values()))
        wait_for(lambda: not job["running"])
        alive = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout
        assert not alive.strip().strip("Z") and not heard and not job["ok"]


def wait_for(true, seconds=10):
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end, "it did not happen"
        time.sleep(0.02)


def test_onboarding_api_never_raises(env, monkeypatch):
    b = env["bridge"]()
    monkeypatch.setattr(b, "describe", lambda: 1 / 0)
    assert AB.detect(b) == []
    monkeypatch.setattr(b, "import_now", lambda *a, **k: 1 / 0)
    assert AB.import_now("hermes", "once", b)["ok"] is False
