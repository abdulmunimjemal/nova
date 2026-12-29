"""ask_agent: the user's own Claude Code or Codex, with fake CLIs (small shell scripts in tmp). Nothing here runs a
real agent, reads the real home or makes a paid call."""
import json
import os
import stat
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from novakit.integrations import delegate as D  # noqa: E402
from novakit.core.types import Origin, Turn
from novakit.integrations import delegate_deliver, delegate_folders, delegate_run  # noqa: E402
from novakit.settings import Settings  # noqa: E402
from novakit.brain.memory.memory import Memory  # noqa: E402
from novakit.brain import tools as nova_tools  # noqa: E402

CLAUDE_HELP = "Usage: claude [options]\n  --permission-prompts <target>\n  --strict-mcp-config\n  --output-format <f>\n"
CODEX_HELP = "Usage: codex exec\n  --sandbox <MODE>\n  --skip-git-repo-check\n  --color <C>\n  -C, --cd <DIR>\n" \
             "  -o, --output-last-message <FILE>\n"
DANGEROUS = ("--dangerously-skip-permissions", "--allow-dangerously-skip-permissions", "bypassPermissions",
             "--dangerously-bypass-approvals-and-sandbox", "danger-full-access", "--yolo", "-z")


def script(path: Path, body: str) -> str:
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


class FakeStatus:
    """doctor.run_status stand-in: canned (code, text) per command; records the env each call got."""

    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def __call__(self, argv, env, cwd, timeout):
        self.calls.append((list(argv), dict(env)))
        key = " ".join([Path(argv[0]).name, *argv[1:]])
        return self.answers.get(key)


def make(tmp_path, have=("claude", "codex"), signed=("claude", "codex"), settings=None, exes=None, env=None):
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    bins = {b: (exes or {}).get(b, f"/fake/bin/{b}") for b in have}
    answers = {
        "claude auth status": (0, json.dumps({"loggedIn": "claude" in signed})),
        "claude --help": (0, CLAUDE_HELP),
        "codex login status": (0 if "codex" in signed else 1, "Logged in using ChatGPT" if "codex" in signed
                               else "Not logged in"),
        "codex exec --help": (0, CODEX_HELP),
    }
    st = FakeStatus(answers)
    s = settings or Settings(tmp_path / "settings.json")
    d = D.Delegator(s, env=env if env is not None else {"PATH": "/usr/bin:/bin"}, home=home,
                    data_dir=tmp_path / "nova", finder=lambda b, e, h: bins.get(b), status=st, poll=0.05)
    return d, st, s


# ---- detection -------------------------------------------------------------------------------------------------
def test_detection_finds_signed_in_agents_and_caches_for_an_hour(tmp_path):
    clock = [1000.0]
    d, st, _ = make(tmp_path)
    d.clock = lambda: clock[0]
    found = d.detect()
    assert list(found) == ["claude", "codex"]
    assert found["claude"]["state"] == "ready" and found["codex"]["state"] == "ready"
    assert "--permission-prompts" in found["claude"]["flags"] and "--sandbox" in found["codex"]["flags"]
    n = len(st.calls)
    clock[0] += 3000
    d.detect()
    assert len(st.calls) == n                     # cached: no new status call within the hour
    clock[0] += 700
    d.detect()
    assert len(st.calls) == 2 * n                 # rechecked after an hour


def test_detection_status_commands_get_a_trimmed_environment(tmp_path):
    env = {"PATH": "/usr/bin", "SLACK_TOKEN": "xoxb-secret", "ANTHROPIC_API_KEY": "sk-secret", "HOME": "/x"}
    d, st, _ = make(tmp_path, env=env)
    d.detect()
    for argv, e in st.calls:
        assert "SLACK_TOKEN" not in e and "ANTHROPIC_API_KEY" not in e
    run_env = d.child_env({"id": "claude", "exe": "/fake/bin/claude"})
    assert run_env["ANTHROPIC_API_KEY"] == "sk-secret"       # its own account's variables only
    assert "SLACK_TOKEN" not in run_env and run_env["HOME"] == str(d.home)
    assert "ANTHROPIC_API_KEY" not in d.child_env({"id": "codex", "exe": "/fake/bin/codex"})
    d.env = {**d.env, "CLAUDE_CONFIG_DIR": "/other", "CODEX_HOME": "/other"}         # started in a terminal of another account
    assert not any("/other" in d.child_env({"id": i, "exe": f"/fake/bin/{i}"}).values() for i in ("claude", "codex"))


def test_detection_sees_hermes_with_its_tool_unless_turned_off(tmp_path):
    d, _, s = make(tmp_path)
    (d.home / ".hermes" / "memories").mkdir(parents=True)
    assert "hermes" not in d.detect(force=True)              # no command line tool: nothing to hand a job to
    (d.home / ".local" / "bin").mkdir(parents=True)
    exe = script(d.home / ".local" / "bin" / "hermes", "exit 0\n")
    found = d.detect(force=True)
    assert found["hermes"]["exe"] == exe and found["hermes"]["state"] == "found"
    assert list(found) == ["claude", "codex", "hermes"]
    assert d.choose()[0]["id"] == "claude"                   # auto never picks a bridged agent
    s.update({"agents.hermes.enabled": False})
    assert "hermes" not in d.detect(force=True)


def test_an_agent_signed_in_only_in_another_account_is_ready_and_its_jobs_run_there(tmp_path):
    """Claude Code used with CLAUDE_CONFIG_DIR=~/.claude-work: the normal folder is signed out, that one is not."""
    d, st, _ = make(tmp_path, have=("claude",), signed=())
    work = d.home / ".claude-work"
    work.mkdir()
    (work / ".claude.json").write_text("{}")
    plain = st.answers.copy()

    def status(argv, env, cwd, timeout):
        st.calls.append((list(argv), dict(env)))
        if argv[1:] == ["auth", "status"]:
            return 0, json.dumps({"loggedIn": env.get("CLAUDE_CONFIG_DIR") == str(work)})
        return plain.get(" ".join([Path(argv[0]).name, *argv[1:]]))
    d.status_run = status
    found = d.detect(force=True)
    assert found["claude"]["state"] == "ready"
    assert found["claude"]["account"]["dir"] == str(work)
    assert d.choose()[0]["id"] == "claude"
    answer = status

    def slow(argv, env, cwd, timeout):                           # the work account gives no answer in time (a busy Mac)
        return None if env.get("CLAUDE_CONFIG_DIR") == str(work) and argv[1:] == ["auth", "status"] else answer(argv, env, cwd, timeout)
    d.status_run = slow
    found = d.detect(force=True)
    assert found["claude"]["state"] == "unknown" and found["claude"]["account"]["dir"] == str(work)
    d.status_run = status
    work.joinpath(".claude.json").unlink()                     # no longer a used account: signed out again
    assert d.detect(force=True)["claude"]["state"] == "signed_out"


def test_signed_out_and_missing_agents(tmp_path):
    d, _, _ = make(tmp_path, have=("codex",), signed=())
    pick, why = d.choose("codex")
    assert pick is None and "not signed in" in why and "codex login" in why
    pick, why = d.choose("claude")
    assert pick is None and "not installed" in why
    pick, why = d.choose()
    assert pick is None and "web search" in why


def test_no_agent_installed_falls_back_in_words(tmp_path):
    d, _, _ = make(tmp_path, have=())
    out = d.ask("Write a script that renames my photos")
    assert "Neither Claude Code nor Codex is installed" in out
    assert "web search" in out and "on screen" in out
    assert d.running_jobs() == [] and d.jobs == {}


def test_preference_and_auto_order(tmp_path):
    d, _, s = make(tmp_path)
    assert d.choose()[0]["id"] == "claude"                  # auto: Claude Code first
    s.update({"agents.delegate_prefer": "Codex"})
    assert d.choose()[0]["id"] == "codex"
    assert d.choose("claude")[0]["id"] == "claude"          # the one the user named wins
    d2, _, _ = make(tmp_path / "b", have=("claude", "codex"), signed=("codex",))
    assert d2.choose()[0]["id"] == "codex"                  # Claude Code signed out: Codex


# ---- command lines ---------------------------------------------------------------------------------------------
def test_claude_command_is_read_only_by_default(tmp_path):
    d, _, _ = make(tmp_path)
    a = d.detect()["claude"]
    cmd = d.command(a, str(tmp_path), can_edit=False)
    assert cmd[:4] == ["/fake/bin/claude", "-p", "--output-format", "json"]
    assert cmd[cmd.index("--allowedTools") + 1] == "Read,Glob,Grep,WebSearch"
    assert set(cmd[cmd.index("--disallowedTools") + 1].split(",")) >= {"Edit", "Write", "Bash", "NotebookEdit"}
    assert cmd[cmd.index("--permission-prompts") + 1] == "none" and "--strict-mcp-config" in cmd
    assert "--permission-mode" not in cmd                    # its own default mode
    assert not any(x in DANGEROUS for x in cmd)
    a["flags"] = set()                                       # an older version without those flags
    old = d.command(a, str(tmp_path), can_edit=False)
    assert "--permission-prompts" not in old and "--strict-mcp-config" not in old


def test_claude_command_when_edits_are_allowed(tmp_path):
    d, _, _ = make(tmp_path)
    cmd = d.command(d.detect()["claude"], str(tmp_path), can_edit=True)
    assert cmd[cmd.index("--permission-mode") + 1] == "acceptEdits"
    assert "Edit" in cmd[cmd.index("--allowedTools") + 1].split(",")
    assert cmd[cmd.index("--disallowedTools") + 1] == "Bash"
    assert not any(x in DANGEROUS for x in cmd)


def test_codex_command_is_sandboxed(tmp_path):
    d, _, _ = make(tmp_path)
    a = d.detect()["codex"]
    cmd = d.command(a, "/work/proj", can_edit=False, out_file="/tmp/last.txt")
    assert cmd[:4] == ["/fake/bin/codex", "exec", "--sandbox", "read-only"]
    assert cmd[cmd.index("--cd") + 1] == "/work/proj" and cmd[-1] == "-"
    assert cmd[cmd.index("--output-last-message") + 1] == "/tmp/last.txt"
    assert not any(x in DANGEROUS for x in cmd)
    edit = d.command(a, "/work/proj", can_edit=True)
    assert edit[edit.index("--sandbox") + 1] == "workspace-write"
    assert not any(x in DANGEROUS for x in edit)


# ---- running, timeout, cancel ----------------------------------------------------------------------------------
def fake_claude(tmp_path, body):
    exe = script(tmp_path / "claude", body)
    return make(tmp_path, have=("claude",), exes={"claude": exe})


def test_ask_runs_in_the_background_and_delivers(tmp_path):
    folder = tmp_path / "proj"
    folder.mkdir()
    d, _, _ = fake_claude(tmp_path, 'Q=$(cat)\nprintf \'%s\' "$Q" > "$PWD/question.txt"\n'
                          'printf \'%s\\n\' \'{"type":"result","subtype":"success","is_error":false,'
                          '"result":"Use `print(55)`.\\nSpoken summary: The tenth Fibonacci number is fifty five."}\'\n')
    done = threading.Event()
    got = {}
    out = d.ask("What is the tenth Fibonacci number?", folder=str(folder),
                on_done=lambda j: (got.update(job=j), done.set()))
    assert out.startswith("Started: Claude Code is working on it") and "read-only" in out
    assert done.wait(10)
    j = got["job"]
    assert j.status == "done" and j.spoken == "The tenth Fibonacci number is fifty five."
    assert j.card == "Use `print(55)`." and "Spoken summary" not in j.card
    asked = (folder / "question.txt").read_text()        # ran in the folder, question on stdin
    assert asked.startswith("What is the tenth Fibonacci number?") and "Do not change any files" in asked
    assert "What is the tenth" not in " ".join(j.cmds[0])    # never on the command line
    assert stat.S_IMODE(os.stat(j.path).st_mode) == 0o600
    assert "Nothing running. Last: Claude Code, done" in d.status_text()


def test_same_folder_waits_and_stop_cancels_every_job(tmp_path):
    d, _, _ = fake_claude(tmp_path, "cat >/dev/null\necho $$ > \"$PWD/pid\"\nexec sleep 30\n")
    done = threading.Event()
    got = []
    d.ask("A long job", folder=str(tmp_path), on_done=lambda j: (got.append(j), len(got) == 2 and done.set()))
    for _ in range(100):
        if (tmp_path / "pid").exists():
            break
        time.sleep(0.05)
    out = d.ask("Another job", folder=str(tmp_path), on_done=lambda j: (got.append(j), len(got) == 2 and done.set()))
    assert out.startswith("Queued") and "another job is working in that folder" in out
    assert len(d.running_jobs()) == 2 and "waiting for its folder" in d.status_text()
    assert d.cancel("asked").startswith("Stopping 2 jobs")
    assert done.wait(10)
    assert [j.status for j in got] == ["cancelled", "cancelled"] or {j.status for j in got} == {"cancelled"}
    pid = int((tmp_path / "pid").read_text())
    time.sleep(0.2)
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)                                   # the agent's process is gone
    assert d.cancel() == "No agent job is running."


def test_saying_stop_cancels_it(tmp_path):
    d, _, _ = fake_claude(tmp_path, "cat >/dev/null\nexec sleep 30\n")
    nova = SimpleNamespace(interrupt=threading.Event(), stop_note=None)
    done = threading.Event()
    got = {}
    d.ask("A long job", folder=str(tmp_path), on_done=lambda j: (got.update(job=j), done.set()),
          should_stop=delegate_run.should_stop_for(nova))
    time.sleep(0.3)
    nova.stop_note = "pause"                 # a pause or a reminder alone does not cancel it
    nova.interrupt.set()
    time.sleep(0.3)
    assert d.running_jobs()
    nova.stop_note = "stop"
    assert done.wait(10) and got["job"].status == "cancelled"


def test_time_limit(tmp_path, monkeypatch):
    d, _, s = fake_claude(tmp_path, "cat >/dev/null\nexec sleep 30\n")
    cfg = d.cfg
    monkeypatch.setattr(d, "cfg", lambda: {**cfg(), "timeout": 1})
    t0 = time.monotonic()
    out = d.ask("A long job", folder=str(tmp_path), wait=True)
    assert "ran out of time" in out and time.monotonic() - t0 < 8
    assert d.last.status == "timeout"


def test_a_failing_agent_hands_over_to_the_next_one(tmp_path):
    codex = script(tmp_path / "codex", "cat >/dev/null\necho 'ERROR: {\"type\":\"error\",\"status\":400,\"error\":"
                   "{\"message\":\"The model is not supported when using Codex with a ChatGPT account.\"}}' >&2\nexit 1\n")
    claude = script(tmp_path / "claude", "cat >/dev/null\nprintf '%s\\n' '{\"result\":\"Done.\\nSpoken summary: All good.\"}'\n")
    d, _, s = make(tmp_path, exes={"claude": claude, "codex": codex})
    s.update({"agents.delegate_prefer": "codex"})
    spoken = []
    brain = SimpleNamespace(nova=SimpleNamespace(deliver=spoken.append), wiring=None, archive=lambda *a, **k: None)
    d.ask("Anything", folder=str(tmp_path), on_done=lambda j: delegate_deliver.deliver(brain, j), wait=True)
    j = d.last
    assert j.status == "done" and j.label == "Claude Code"
    assert j.tried == [("Codex", "it stopped: The model is not supported when using Codex with a ChatGPT account")]
    assert spoken[0]["spoken"] == "Codex could not answer, so I asked Claude Code. Claude Code is done. All good."
    assert "Tried first: Codex" in Path(j.path).read_text()
    d.ask("Anything", agent="codex", folder=str(tmp_path), wait=True)     # named by the user: no hand-over
    assert d.last.label == "Codex" and d.last.status == "failed" and "not supported" in d.last.error


def test_a_failed_run_tries_the_way_the_model_names_and_remembers_what_works(tmp_path):
    codex = script(tmp_path / "codex", 'case "$*" in\n'
                   '  *debug*) echo \'{"models":[{"slug":"good"},{"slug":"bad"}]}\';;\n'
                   '  *"--model good"*) cat >/dev/null; echo "All fine.";;\n'
                   '  *) cat >/dev/null; echo "ERROR: that model is not available" >&2; exit 1;;\n'
                   'esac\n')
    d, _, _ = make(tmp_path, have=("codex",), exes={"codex": codex})
    d.memory = Memory(tmp_path / "memory")
    asked = []
    d.advise = lambda system, what, schema: asked.append(what) or {"again": True, "model": "good", "account": ""}
    d.ask("Anything", agent="codex", folder=str(tmp_path), model="bad", wait=True)
    assert d.last.status == "done" and d.last.answer == "All fine."
    assert asked[0]["models"] == ["good", "bad"] and "not available" in asked[0]["error"]
    assert "works with model good" in d.remembered("codex")
    d.advise = lambda *a: pytest.fail("the way that works is remembered")
    d.ask("Anything else", agent="codex", folder=str(tmp_path), wait=True)
    cmd = d.last.cmds[0]
    assert d.last.status == "done" and cmd[cmd.index("--model") + 1] == "good"


def test_a_failure_without_an_error_line_says_the_agents_last_words(tmp_path):
    d, _, _ = fake_claude(tmp_path, "cat >/dev/null\necho 'starting' >&2\necho 'You are not logged in.' >&2\nexit 3\n")
    d.ask("Anything", folder=str(tmp_path), wait=True)
    assert d.last.status == "failed"
    assert d.last.error == "it stopped without an answer (exit code 3): You are not logged in"


def test_edit_mode_needs_a_named_project_folder(tmp_path):
    d, _, s = make(tmp_path)
    s.update({"agents.delegate_can_edit": "on"})
    assert "Which folder" in d.ask("Fix the bug")
    assert "home folder is too wide" in d.ask("Fix the bug", folder=str(d.home))
    assert "no folder" in d.ask("Fix the bug", folder=str(tmp_path / "nope"))
    assert delegate_folders.folder_problem("/", False) and delegate_folders.folder_problem("/System/Library", True)
    assert delegate_folders.folder_problem(str(tmp_path), True, home=d.home) == ""


def test_read_only_without_a_folder_uses_its_own_scratch_folder(tmp_path):
    d, _, _ = fake_claude(tmp_path, 'cat >/dev/null\npwd > "$HOME/where"\necho \'{"result":"ok"}\'\n')
    d.ask("Write a one-liner", wait=True)
    scratch = (tmp_path / "nova" / "agents" / "delegate" / "scratch").resolve()
    first = Path((d.home / "where").read_text().strip()).resolve()
    assert first.parent == scratch and first.name == d.last.id      # one folder per job, never shared
    assert not first.exists()                                        # left empty, so removed
    d.ask("Write another one-liner", wait=True)
    second = Path((d.home / "where").read_text().strip()).resolve()
    assert second.parent == scratch and second != first


# ---- the answer ------------------------------------------------------------------------------------------------
def test_deliver_speaks_short_and_shows_the_card(tmp_path):
    spoken, cards = [], []
    nova = SimpleNamespace(deliver=lambda n: spoken.append(n))
    drawer = SimpleNamespace(answer=lambda text, at, turn=None: cards.append(text))
    brain = SimpleNamespace(nova=nova, wiring=SimpleNamespace(drawer=drawer), user_turns=3,
                            archive=lambda *a, **k: None)
    j = delegate_run.Job("1", "codex", "q", str(tmp_path), False)
    j.status, j.answer, j.card, j.spoken, j.path = "done", "x" * 9000, "x" * 9000, "It worked.", "/p.md"
    delegate_deliver.deliver(brain, j)
    assert spoken[0]["spoken"] == "Codex is done. It worked." and spoken[0]["suggested_channel"] == "speak"
    assert cards[0].startswith("**Codex**") and len(cards[0]) <= delegate_deliver.CARD_MAX and "/p.md" in cards[0]
    j.status, j.error = "cancelled", "stopped"
    delegate_deliver.deliver(brain, j)
    assert spoken[1]["suggested_channel"] == "notify" and not spoken[1]["spoken"]


def made(tmp_path, *files):
    j = delegate_run.Job("1", "claude", "q", str(tmp_path), False)
    j.mode, j.status, j.files = "build", "done", list(files)
    for f in files:
        (tmp_path / f).write_text("x")
    return j


def test_the_one_document_a_job_made_is_opened_and_nothing_that_runs(tmp_path):
    def opened(*files, run=()):
        j, calls = made(tmp_path, *files), []
        for f in run:
            (tmp_path / f).chmod(0o755)
        delegate_deliver.show_files(j, run=lambda cmd, **k: calls.append(cmd[1:]))
        return calls
    assert opened("notes.pdf") == opened("notes.pdf", "source.md", "build.py") == [[str(tmp_path / "notes.pdf")]]
    assert opened("notes.md") == [[str(tmp_path / "notes.md")]]
    for files in (("a.pdf", "b.pdf"), ("run.command",), ("tool.py",), ("Tool.app",), ("a.md", "b.md")):
        assert opened(*files) == [[str(tmp_path)]]
    assert opened("odd.txt", run=["odd.txt"]) == [[str(tmp_path)]]


def test_nothing_opens_over_a_call(tmp_path, monkeypatch):
    shown, said = [], []
    monkeypatch.setattr(delegate_deliver, "show_files", lambda job: shown.append(job) or "notes.pdf")
    nova = SimpleNamespace(deliver=lambda n: said.append(n["spoken"]), call_app="zoom.us")
    brain = SimpleNamespace(nova=nova, wiring=None, archive=lambda *a, **k: None)
    delegate_deliver.deliver(brain, made(tmp_path, "notes.pdf"))
    assert shown == [] and "opened" not in said[0]
    nova.call_app = ""
    delegate_deliver.deliver(brain, made(tmp_path, "notes.pdf"))
    assert len(shown) == 1 and said[1].endswith("I have opened it for you.")


# ---- the tool ----------------------------------------------------------------------------------------------------
def test_tool_is_offered_and_refuses_without_the_user(tmp_path):
    names = [t["name"] for t in nova_tools.TOOLS]
    assert "ask_agent" in names
    d, _, s = make(tmp_path)
    brain = SimpleNamespace(settings=s, delegator=d, turn=Turn(Origin.AGENT), nova=None)
    run = lambda inp: nova_tools.BrainToolsMixin._run_tool(brain, "ask_agent", inp)      # noqa: E731
    assert run({"action": "ask", "question": "x"}).startswith("Refused")
    assert "Claude Code: signed in" in run({"action": "list"})
    assert run({"action": "status"}) == "Nothing running and nothing asked yet."


def test_the_model_cannot_allow_edits_on_its_own(tmp_path):
    s = Settings(tmp_path / "settings.json")
    brain = SimpleNamespace(settings=s, turn=Turn(Origin.AGENT), nova=None, wiring=None)
    out = nova_tools.BrainToolsMixin._run_tool(brain, "update_settings",
                                               {"changes": [{"key": "agents.delegate_can_edit", "value": "true"}]})
    assert out.startswith("Refused") and s.get()["agents"]["delegate_can_edit"] is False


# ---- settings ----------------------------------------------------------------------------------------------------
# ---- the working folder ----------------------------------------------------------------------------------------
def test_front_project_from_vs_code(tmp_path):
    home = tmp_path / "home"
    proj, other = home / "work" / "voice-assistant", home / "work" / "other"
    proj.mkdir(parents=True)
    other.mkdir(parents=True)
    st = home / "Library" / "Application Support" / "Code" / "User" / "globalStorage"
    st.mkdir(parents=True)
    (st / "storage.json").write_text(json.dumps({"windowsState": {
        "lastActiveWindow": {"folder": "file://" + str(other)},
        "openedWindows": [{"folder": "file://" + str(proj)}]}}))
    front = {"app": "Code", "title": "single.py \u2014 voice-assistant"}
    assert delegate_folders.front_project(front, home) == str(proj)
    assert delegate_folders.front_project({"app": "Code", "title": "x \u2014 unknown"}, home) == ""


def test_front_project_from_a_terminal(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    asked = []
    outputs = {"/bin/ps": "  10     1 ??\n  11    10 ??\n  12    11 ttys001\n  13    10 ??\n  99     1 ttys002\n",
               "/usr/sbin/lsof": f"p12\nfcwd\nn{proj}\n"}
    run = lambda argv: asked.append(argv) or outputs.get(argv[0], "")      # noqa: E731
    assert delegate_folders.terminal_folders(10, run) == [str(proj)]
    assert asked[-1][-1] == "12"                     # only what runs in a terminal under that app, never other apps'
    assert delegate_folders.front_project({"app": "Any Terminal", "pid": 10, "title": "zsh"}, tmp_path / "home", run) == str(proj)
    assert delegate_folders.front_project({"app": "Safari", "title": f"Files in {proj}"}, tmp_path / "home") == str(proj)


def test_build_files_list_the_top_first_and_skip_hidden(tmp_path):
    (tmp_path / "deps" / "a" / "b").mkdir(parents=True)
    for n in range(50):
        (tmp_path / "deps" / "a" / "b" / f"f{n}.js").write_text("x")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("x")
    (tmp_path / "README.md").write_text("x")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("x")
    files = delegate_folders.list_files(str(tmp_path))
    assert files[:2] == ["README.md", "src/main.py"] and len(files) == delegate_folders.MAX_FILES
    assert not any(f.startswith(".") for f in files)
