"""ask_agent build jobs, the review pass and parallel jobs (novakit/integrations/delegate_run.py). Every run of an agent
is a fake runner (Delegator._exec replaced), so nothing here starts a process, runs a real agent or reads the real
home folder."""
import json
import re
import stat
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from novakit.integrations import delegate as D  # noqa: E402
from novakit.integrations import delegate_deliver, delegate_folders, delegate_prompts, delegate_tool  # noqa: E402
from novakit.settings import Settings  # noqa: E402
from novakit.settings import agents as agents_settings  # noqa: E402
from novakit.brain import tools as nova_tools  # noqa: E402

CLAUDE_HELP = "Usage: claude [options]\n  --permission-prompts <target>\n  --strict-mcp-config\n  --output-format <f>\n"
CODEX_HELP = "Usage: codex exec\n  --sandbox <MODE>\n  --skip-git-repo-check\n  --color <C>\n  -C, --cd <DIR>\n" \
             "  -o, --output-last-message <FILE>\n"
DANGEROUS = ("--dangerously-skip-permissions", "--allow-dangerously-skip-permissions", "bypassPermissions",
             "--dangerously-bypass-approvals-and-sandbox", "danger-full-access", "--yolo", "-z")


class FakeStatus:
    def __call__(self, argv, env, cwd, timeout):
        key = " ".join([Path(argv[0]).name, *argv[1:]])
        return {"claude auth status": (0, json.dumps({"loggedIn": True})), "claude --help": (0, CLAUDE_HELP),
                "codex login status": (0, "Logged in using ChatGPT"), "codex exec --help": (0, CODEX_HELP)}.get(key)


def make(tmp_path, settings=None, have=("claude", "codex")):
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    s = settings or Settings(tmp_path / "settings.json")
    s.update({"agents.work_dir": str(tmp_path / "work")})
    bins = {b: f"/fake/bin/{b}" for b in have}
    d = D.Delegator(s, env={"PATH": "/usr/bin:/bin"}, home=home, data_dir=tmp_path / "nova",
                    finder=lambda b, e, h: bins.get(b), status=FakeStatus(), poll=0.02)
    return d, s


def until(pred, t=5.0):
    end = time.monotonic() + t
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return False


class Script:
    """A fake runner that answers each step from a list (or a function), and records what it was asked."""

    def __init__(self, answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, job, agent, kind, prompt, timeout, on_progress, should_stop, others=(), main=False):
        self.calls.append((kind, prompt, job.folder))
        a = self.answers.pop(0) if self.answers else ("done", "ok\nSpoken summary: Done.", "")
        return a(job) if callable(a) else a


class Gate:
    """A fake runner that stays busy until released (one job by number, or all), counting how many run at once."""

    def __init__(self):
        self.lock, self.now, self.peak, self.order = threading.Lock(), 0, 0, []
        self.open_all = threading.Event()
        self.opened: set[int] = set()

    def release(self, num=None):
        if num is None:
            self.open_all.set()
        else:
            self.opened.add(num)

    def __call__(self, job, agent, kind, prompt, timeout, on_progress, should_stop, others=(), main=False):
        with self.lock:
            self.now += 1
            self.peak = max(self.peak, self.now)
            self.order.append(("start", job.num))
        try:
            while not (self.open_all.is_set() or job.num in self.opened):
                if job.cancel.is_set():
                    return "cancelled", "", ""
                time.sleep(0.01)
            return "done", f"ok {job.num}\nSpoken summary: Job {job.num} is done.", ""
        finally:
            with self.lock:
                self.now -= 1
                self.order.append(("end", job.num))


# ---- command lines ---------------------------------------------------------------------------------------------
def test_claude_build_and_review_command_lines(tmp_path):
    d, _ = make(tmp_path)
    a = d.detect()["claude"]
    build = d.command(a, "/w", kind="build")
    assert build == ["/fake/bin/claude", "-p", "--output-format", "json", "--permission-mode", "acceptEdits",
                     "--allowedTools", "Read,Glob,Grep,WebSearch,WebFetch,Edit,Write,NotebookEdit,Bash",
                     "--permission-prompts", "none", "--strict-mcp-config"]
    review = d.command(a, "/w", kind="review")
    assert review == ["/fake/bin/claude", "-p", "--output-format", "json", "--allowedTools", "Read,Glob,Grep",
                      "--disallowedTools", "Edit,Write,NotebookEdit,Bash,WebSearch,WebFetch",
                      "--permission-prompts", "none", "--strict-mcp-config"]
    assert "--permission-mode" not in review
    a["flags"] = set()                                     # an older version: optional flags left out
    old = d.command(a, "/w", kind="build")
    assert "--permission-prompts" not in old and "--strict-mcp-config" not in old
    assert old[old.index("--permission-mode") + 1] == "acceptEdits"
    for cmd in (build, review, old):
        assert not any(x in DANGEROUS for x in cmd)


def test_codex_build_and_review_command_lines(tmp_path):
    d, _ = make(tmp_path)
    a = d.detect()["codex"]
    build = d.command(a, "/w", out_file="/tmp/o.txt", kind="build")
    assert build == ["/fake/bin/codex", "exec", "--sandbox", "workspace-write", "--skip-git-repo-check", "--color",
                     "never", "--cd", "/w", "--output-last-message", "/tmp/o.txt", "-"]
    assert "--search" not in build                         # its exec --help does not list it
    review = d.command(a, "/w", out_file="/tmp/o.txt", kind="review")
    assert review[:4] == ["/fake/bin/codex", "exec", "--sandbox", "read-only"] and review[-1] == "-"
    answer = d.command(a, "/w", kind="answer")
    assert answer[answer.index("--sandbox") + 1] == "read-only"
    a["flags"] = a["flags"] | {"--search"}
    assert "--search" in d.command(a, "/w", kind="build")
    assert "--search" not in d.command(a, "/w", kind="review")
    a["flags"] = set()
    assert d.command(a, "/w", kind="build") == ["/fake/bin/codex", "exec", "--sandbox", "workspace-write", "-"]
    for cmd in (build, review, answer):
        assert not any(x in DANGEROUS for x in cmd)


# ---- the work folder -------------------------------------------------------------------------------------------
def test_build_job_gets_a_fresh_private_folder_and_a_review(tmp_path):
    d, _ = make(tmp_path)

    def build(job):
        (Path(job.folder) / "deck.md").write_text("# Slides\n", encoding="utf-8")
        return "done", "Made deck.md, five slides.\nSpoken summary: I made a five slide deck about solar power.", ""
    run = Script([build, ("done", "PASS", "")])
    d._exec = run
    spoken = []
    brain = SimpleNamespace(nova=SimpleNamespace(deliver=spoken.append), wiring=None, archive=lambda *a, **k: None)
    out = d.ask("Prepare a short slide deck about solar power for my team", mode="build",
                on_done=lambda j: delegate_deliver.deliver(brain, j), wait=True)
    j = d.last
    folder = Path(j.folder)
    assert folder.parent == (tmp_path / "work").resolve()
    assert re.match(r"^\d{4}-\d{2}-\d{2} slide-deck-solar-power$", folder.name)
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700 and stat.S_IMODE(folder.parent.stat().st_mode) == 0o700
    assert [c[0] for c in run.calls] == ["build", "review"] and all(c[2] == str(folder) for c in run.calls)
    assert "Prepare a short slide deck" in run.calls[0][1] and "web search is allowed" in run.calls[0][1]
    assert "run your code" in run.calls[0][1] and str(folder) in run.calls[0][1]
    assert "Do not change anything" in run.calls[1][1] and "Made deck.md" in run.calls[1][1]
    assert j.status == "done" and j.review == "passed" and j.files == ["deck.md"]
    assert out == "I made a five slide deck about solar power."
    said = spoken[0]["spoken"]
    assert said.startswith("Claude Code is done. I made a five slide deck") and folder.name in said
    assert "it passed" in said
    saved = Path(j.path).read_text()
    assert "Kind: build" in saved and "Review: passed" in saved and "- deck.md" in saved
    assert not any(x in DANGEROUS for c in j.cmds for x in c)


def test_two_build_jobs_never_share_a_folder(tmp_path):
    a, why = delegate_folders.make_work_folder("Write a report", tmp_path / "w", home=tmp_path / "home", today="2026-12-18")
    b, _ = delegate_folders.make_work_folder("Write a report", tmp_path / "w", home=tmp_path / "home", today="2026-12-18")
    assert why == "" and Path(a).name == "2026-12-18 report" and Path(b).name == "2026-12-18 report 2"


def test_work_folder_refuses_home_root_and_system_folders(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    for bad in (home, "/", "/System/Library", "/usr/local/x", "/Library/Nova"):
        folder, why = delegate_folders.make_work_folder("x", bad, home=home)
        assert folder == "" and why, bad
    assert delegate_folders.work_parent_problem(home / "Documents" / "Nova Work", home) == ""
    v = agents_settings.validate
    assert v("agents.work_dir", "")[0] == "" and v("agents.work_dir", "~/Documents/Nova Work")[1] is None
    for bad in ("/", "~", "/System/Library/x", "/usr/local/work", "relative/path"):
        assert v("agents.work_dir", bad)[1], bad
    d, s = make(tmp_path)
    s.update({"agents.work_dir": str(tmp_path / "home")})
    d.home = home
    d._exec = Script([])
    assert d.ask("Make a script", mode="build").startswith("Not started: the home folder itself")


def test_build_in_a_named_folder_needs_edit_rights(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    d, s = make(tmp_path)
    run = Script([("done", "x\nSpoken summary: Fixed.", ""), ("done", "PASS", "")])
    d._exec = run
    out = d.ask("Add a README", mode="build", folder=str(proj))
    assert out.startswith("Not started") and "agents.delegate_can_edit" in out and not run.calls
    s.update({"agents.delegate_can_edit": "on"})
    d.ask("Add a README", mode="build", folder=str(proj), wait=True)
    assert [c[0] for c in run.calls] == ["build", "review"] and run.calls[0][2] == str(proj.resolve())
    assert "Work in this project folder" in run.calls[0][1]


def test_build_jobs_setting_off(tmp_path):
    d, s = make(tmp_path)
    s.update({"agents.build_jobs": "off"})
    d._exec = Script([])
    assert "agents.build_jobs" in d.ask("Make a deck", mode="build")
    assert not (tmp_path / "work").exists()


# ---- the review pass -------------------------------------------------------------------------------------------
def test_review_finds_problems_then_one_fix_run(tmp_path):
    d, _ = make(tmp_path)
    run = Script([("done", "Made it.\nSpoken summary: I made the script.", ""),
                  ("done", "PROBLEMS\n- the script has no usage line\n- the test file is empty", ""),
                  ("done", "Fixed both.\nSpoken summary: I made the script and fixed two problems.", "")])
    d._exec = run
    spoken = []
    brain = SimpleNamespace(nova=SimpleNamespace(deliver=spoken.append), wiring=None, archive=lambda *a, **k: None)
    d.ask("Write a script that renames photos by date", mode="build", on_done=lambda j: delegate_deliver.deliver(brain, j),
          wait=True)
    j = d.last
    assert [c[0] for c in run.calls] == ["build", "review", "build"]          # one fix round by default
    assert "the script has no usage line" in run.calls[2][1] and "the test file is empty" in run.calls[2][1]
    assert j.review == "fixed" and j.fixes == 1 and j.spoken == "I made the script and fixed two problems."
    assert "found problems and they were fixed" in spoken[0]["spoken"]
    saved = Path(j.path).read_text()
    assert "no usage line" in saved and "### first report" in saved and "Made it." in saved


def test_review_rounds_zero_and_two(tmp_path):
    d, s = make(tmp_path)
    s.update({"agents.review_rounds": 0})
    run = Script([("done", "x\nSpoken summary: Made.", "")])
    d._exec = run
    d.ask("Make a page", mode="build", wait=True)
    assert [c[0] for c in run.calls] == ["build"] and d.last.review == "off"
    s.update({"agents.review_rounds": 2})
    run = Script([("done", "x\nSpoken summary: Made.", ""), ("done", "PROBLEMS\n- no title", ""),
                  ("done", "y\nSpoken summary: Fixed.", ""), ("done", "PASS", "")])
    d._exec = run
    d.ask("Make a page", mode="build", wait=True)
    assert [c[0] for c in run.calls] == ["build", "review", "build", "review"]
    assert d.last.review == "passed" and d.last.fixes == 1


def test_review_is_skipped_when_no_time_is_left(tmp_path):
    d, _ = make(tmp_path)

    def slow_build(job):
        job.deadline -= 10_000                             # as if the build used the whole time limit
        return "done", "x\nSpoken summary: Made.", ""
    run = Script([slow_build])
    d._exec = run
    d.ask("Make a page", mode="build", wait=True)
    assert [c[0] for c in run.calls] == ["build"] and d.last.review == "skipped" and d.last.status == "done"


def test_parse_review_and_slug():
    assert delegate_prompts.parse_review("PASS") == (True, "")
    assert delegate_prompts.parse_review("**PASS**\nLooks good.") == (True, "")
    ok, problems = delegate_prompts.parse_review("PROBLEMS\n- a\n- b")
    assert not ok and problems == "- a\n- b"
    assert delegate_prompts.parse_review("")[0] is False
    assert delegate_prompts.parse_review("PASS\nPROBLEMS\n- a")[0] is False
    assert delegate_folders.slug("Please make me a slide deck about the Q3 sales numbers") == "slide-deck-q3-sales"
    assert delegate_folders.slug("!!!") == "job"


# ---- parallel jobs ---------------------------------------------------------------------------------------------
def test_parallel_limit_queues_the_rest(tmp_path):
    d, s = make(tmp_path)
    s.update({"agents.max_parallel_jobs": 2})
    gate = Gate()
    d._exec = gate
    done = []
    outs = [d.ask(f"Question {n}", on_done=done.append) for n in range(1, 4)]
    assert outs[0].startswith("Started") and outs[1].startswith("Started")
    assert outs[2].startswith("Queued") and "the most at once" in outs[2]
    assert until(lambda: gate.now == 2)
    time.sleep(0.1)
    assert gate.now == 2 and len(d.running_jobs()) == 3 and "waiting for a free slot" in d.status_text()
    folders = {j.folder for j in d.running_jobs()}
    assert len(folders) == 3                               # each its own scratch folder
    gate.release()
    assert until(lambda: len(done) == 3)
    assert gate.peak == 2 and {j.status for j in done} == {"done"}
    assert len({j.path for j in done}) == 3 and len({j.id for j in done}) == 3


def test_same_folder_runs_in_order_and_other_folders_run_alongside(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    d, _ = make(tmp_path)
    gate = Gate()
    d._exec = gate
    done = []
    d.ask("First in a", folder=str(a), on_done=done.append)
    out = d.ask("Second in a", folder=str(a), on_done=done.append)
    d.ask("First in b", folder=str(b), on_done=done.append)
    assert "another job is working in that folder" in out
    assert until(lambda: gate.now == 2)                    # job 1 (a) and job 3 (b) side by side
    assert {n for e, n in gate.order if e == "start"} == {1, 3}
    gate.release(3)
    gate.release(2)
    assert until(lambda: len(done) == 1)
    time.sleep(0.1)
    assert ("start", 2) not in gate.order                  # still waits for job 1's folder
    gate.release(1)
    assert until(lambda: len(done) == 3)
    assert gate.order.index(("end", 1)) < gate.order.index(("start", 2))


def test_stop_one_job_by_number_or_all(tmp_path):
    d, s = make(tmp_path)
    gate = Gate()
    d._exec = gate
    brain = SimpleNamespace(settings=s, delegator=d, turn_from_user=True, nova=None, wiring=None,
                            archive=lambda *a, **k: None)
    out = delegate_tool.run_tool(brain, {"action": "ask", "jobs": [{"question": "One"}, {"question": "Two"},
                                                        {"question": "Three", "mode": "build"}]})
    assert out.startswith("1. Started") and "\n2. Started" in out and "\n3. Started: Claude Code is building" in out
    assert until(lambda: gate.now == 3)
    assert delegate_tool.run_tool(brain, {"action": "stop", "job": "2"}) == "Stopping Claude Code (job 2)."
    assert until(lambda: d.find(2).ended)
    assert d.find(2).status == "cancelled" and d.find(1).running and d.find(3).running
    st = delegate_tool.run_tool(brain, {"action": "status"})
    assert st.startswith("2 jobs:") and "job 3, Claude Code, building" in st
    assert "Job 2 is over" in delegate_tool.run_tool(brain, {"action": "status", "job": "2"})
    assert delegate_tool.run_tool(brain, {"action": "stop"}).startswith("Stopping 2 jobs")
    assert until(lambda: not d.running_jobs())
    assert d.find(3).status == "cancelled"


def test_stop_while_waiting_cancels_without_running(tmp_path):
    d, s = make(tmp_path)
    s.update({"agents.max_parallel_jobs": 1})
    gate = Gate()
    d._exec = gate
    done = []
    d.ask("One", on_done=done.append)
    d.ask("Two", on_done=done.append)
    assert until(lambda: gate.now == 1)
    assert d.cancel("asked", "2") == "Stopping Claude Code (job 2)."
    assert until(lambda: len(done) == 1)
    assert done[0].num == 2 and done[0].status == "cancelled" and ("start", 2) not in gate.order
    gate.release()
    assert until(lambda: len(done) == 2)


def test_the_tool_explains_build_and_parallel_jobs():
    t = delegate_tool.ASK_AGENT_TOOL
    words = t["description"]
    assert "mode build" in words and "in parallel" in words and "jobs" in words and "on screen" in words
    props = t["input_schema"]["properties"]
    assert props["mode"]["enum"] == ["answer", "build"] and props["jobs"]["type"] == "array" and "job" in props
    assert "\u2014" not in words


# ---- settings ----------------------------------------------------------------------------------------------------
def test_new_settings_defaults_and_ranges(tmp_path):
    a = Settings(tmp_path / "s.json").get()["agents"]
    assert (a["delegate_timeout_s"], a["build_jobs"], a["work_dir"], a["max_parallel_jobs"], a["review_rounds"]) \
        == (3600, True, "", 4, 1)
    v = agents_settings.validate
    assert v("agents.delegate_timeout_s", 14400) == (14400, None) and v("agents.delegate_timeout_s", 14401)[1]
    assert v("agents.delegate_timeout_s", 29)[1]
    assert v("agents.max_parallel_jobs", 8) == (8, None) and v("agents.max_parallel_jobs", 0)[1]
    assert v("agents.max_parallel_jobs", 9)[1]
    assert v("agents.review_rounds", 0) == (0, None) and v("agents.review_rounds", 4)[1]
    assert v("agents.build_jobs", "off") == (False, None)
    d, _ = make(tmp_path / "d")
    assert d.cfg()["timeout"] == 3600 and d.cfg()["parallel"] == 4 and d.cfg()["rounds"] == 1


def test_the_old_default_time_limit_is_raised_once(tmp_path):
    s = Settings(tmp_path / "s.json")
    s.update({"agents.delegate_timeout_s": 300})
    make(tmp_path, settings=s)
    assert s.get()["agents"]["delegate_timeout_s"] == 3600
    s.update({"agents.delegate_timeout_s": 300})           # picked again later: kept
    make(tmp_path, settings=s)
    assert s.get()["agents"]["delegate_timeout_s"] == 300


def test_build_jobs_and_work_dir_change_only_in_the_users_words(tmp_path):
    s = Settings(tmp_path / "settings.json")
    brain = SimpleNamespace(settings=s, turn_from_user=False, nova=None, wiring=None)
    run = nova_tools.BrainToolsMixin._run_tool
    for changes in ([{"key": "agents.build_jobs", "value": "false"}],
                    [{"key": " agents.build_jobs", "value": "false"}],
                    [{"key": "agents", "value": {"build_jobs": False}}],
                    [{"key": "agents.work_dir", "value": "~/Desktop"}]):
        assert run(brain, "update_settings", {"changes": changes}).startswith("Refused"), changes
    a = s.get()["agents"]
    assert a["build_jobs"] is True and a["work_dir"] == ""
    assert nova_tools.touches_safety([{"key": "agents.max_parallel_jobs", "value": 2}]) is False
    brain.turn_from_user = True
    run(brain, "update_settings", {"changes": [{"key": "agents.build_jobs", "value": "false"}]})
    assert s.get()["agents"]["build_jobs"] is False
