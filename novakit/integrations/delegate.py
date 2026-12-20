"""Nova hands a question or a job it cannot do well itself to the user's own coding agent: Claude Code (`claude`)
or Codex (`codex`), whichever is installed and signed in on this Mac.

Delegator is one object per Brain (get), put together from a mixin per subject:
- delegate_agents.py: which agents are here, their exact command lines, reading their answer
- delegate_run.py: Job, the queue, the runs, the review of a build, the saved answer, the stop
- delegate_memory.py: which model and account an agent runs with, and what is remembered of its last run
- delegate_services.py: actions in the services the user connected to their Claude Code
- this file: settings, starting a job, what Nova says about jobs
Beside it: delegate_tool.py (the tools the model calls), delegate_deliver.py (how a result reaches the user),
delegate_prompts.py (what the agent is told) and delegate_folders.py (where it works).

Two kinds of job (ask_agent input "mode"):
- answer (the default): a question or a job that needs no new files. Read-only unless agents.delegate_can_edit.
- build: a job that MAKES something (a deck, a document, a script, a small app, research written to files). On by
  default (agents.build_jobs, a safety setting: changed only in the user's own words). It runs in a fresh work
  folder <parent>/<yyyy-mm-dd short-slug>/, made 0700 for this job alone; the parent is agents.work_dir, or
  ~/Documents/Nova Work when that is empty (made 0700 when Nova creates it). The parent may never be the disk root,
  the home folder itself or a system folder. There the agent may create and edit files AND run commands, and may
  search the web. A build job in a folder the user named (an existing project) needs agents.delegate_can_edit too,
  as any change to an existing project does; without it Nova says so and offers the fresh work folder.
"""
from __future__ import annotations

import atexit
import json
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable
from novakit.core import paths, store
from novakit.core.log import log as nova_log
from novakit.settings import background_model
from novakit.setup import doctor, flow
from novakit.integrations import delegate_folders, service_accounts, service_links, services as services_mod     # what the user connected
from novakit.integrations.delegate_agents import CODERS, AgentsMixin, norm_agent
from novakit.integrations.delegate_memory import MODEL_RE, LastRunMixin
from novakit.integrations.delegate_run import Job, RunMixin, Started
from novakit.integrations.delegate_services import ServicesMixin
from novakit.brain.decide.decide import quiet_thinking, thinking_from_error
from novakit.brain.providers import wire

DEFAULT_TIMEOUT, MAX_TIMEOUT = 3600, 4 * 3600   # one job: an hour by default, at most four
OLD_DEFAULT_TIMEOUT = 300                       # the default before 18 Dec 2026, raised once
DEFAULT_PARALLEL, MAX_PARALLEL = 4, 8
DEFAULT_ROUNDS, MAX_ROUNDS = 1, 3


def norm_mode(mode: str) -> str:
    s = str(mode or "").strip().lower()
    return "build" if s in ("build", "make", "create", "builder", "work") else "answer"


def _clamp(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(n, hi))


class Delegator(AgentsMixin, RunMixin, LastRunMixin, ServicesMixin):
    """Finds the user's coding agents and runs their jobs in the background, several at once."""

    def __init__(self, settings, *, env: dict | None = None, home: Path | None = None, data_dir: Path | None = None,
                 finder=doctor.find_cli, status=doctor.run_status, popen=subprocess.Popen,
                 clock=time.monotonic, log: Callable[[str], None] | None = None, poll: float = 0.2):
        self.settings = settings
        self.env = dict(os.environ if env is None else env)
        self.home = home or Path.home()
        self._data = data_dir
        self.finder, self.status_run, self.popen, self.clock = finder, status, popen, clock
        self.log = log or (lambda s: None)
        self.poll = poll
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._found: dict[str, dict] | None = None
        self._found_at = 0.0
        self.jobs: dict[str, Job] = {}   # every job of this session, oldest first (finished ones trimmed)
        self._waiting: list[Job] = []    # in the order they were asked
        self._busy: set[str] = set()     # working folders in use
        self._short: set = set()         # short runs that are no job (what is new in the services, the scan)
        self._active = 0
        self._seq = 0
        self.job: Job | None = None      # the last job started
        self.last: Job | None = None     # the last job finished
        self.advise: Callable[..., dict] | None = None    # (system, what, schema) -> dict: the background model
        self.memory = None               # Nova's long-term memory (get() sets it): how each agent is to be run
        self.services = services_mod.Services(settings, run=self.service_run, status=self.account_status,
                                              links=service_links.Links(home, self.codex_run, self.log), home=home, log=self.log)
        self.services.claude_here = lambda: bool(self.finder("claude", self.env, self.home))
        self._raise_old_timeout_once()
        atexit.register(self.shutdown)

    def _raise_old_timeout_once(self) -> None:
        """The time limit's default went from 300 s to an hour: a Mac still on the old default 300
        moves to 3600, once (a marker file in Nova/agents/delegate/ says it was done). Any other value is kept."""
        marker = self.dir / "timeout-raised"
        try:
            if marker.exists():
                return
            a = (self.settings.get() or {}).get("agents") or {}
            if a.get("delegate_timeout_s") == OLD_DEFAULT_TIMEOUT:
                self.settings.update({"agents.delegate_timeout_s": DEFAULT_TIMEOUT}, source="delegate")
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(store.now_iso() + "\n", encoding="utf-8")
        except Exception:
            pass

    # ---- settings -------------------------------------------------------------------------------------------
    def cfg(self) -> dict:
        try:
            a = (self.settings.get() or {}).get("agents") or {}
        except Exception:
            a = {}
        return {"on": bool(a.get("delegate", True)), "prefer": norm_agent(a.get("delegate_prefer") or "auto"),
                "timeout": _clamp(a.get("delegate_timeout_s") or DEFAULT_TIMEOUT, DEFAULT_TIMEOUT, 1, MAX_TIMEOUT),
                "can_edit": bool(a.get("delegate_can_edit")), "actions": bool(a.get("actions", True)),
                "build": bool(a.get("build_jobs", True)), "work_dir": str(a.get("work_dir") or "").strip(),
                "parallel": _clamp(a.get("max_parallel_jobs", DEFAULT_PARALLEL), DEFAULT_PARALLEL, 1, MAX_PARALLEL),
                "rounds": _clamp(a.get("review_rounds", DEFAULT_ROUNDS), DEFAULT_ROUNDS, 0, MAX_ROUNDS)}

    def _c(self, key: str, default):
        """One value of cfg(), with a default when a stand-in cfg lacks it."""
        return self.cfg().get(key, default)

    def _time_limit(self, c: dict) -> int:
        """Seconds one job may run, from these settings."""
        return max(1, min(int(c["timeout"]), MAX_TIMEOUT))

    def _rounds(self) -> int:
        return _clamp(self._c("rounds", DEFAULT_ROUNDS), DEFAULT_ROUNDS, 0, MAX_ROUNDS)

    @property
    def dir(self) -> Path:
        return (self._data or paths.DATA) / "agents" / "delegate"

    def work_parent(self) -> Path:
        w = self._c("work_dir", "")
        return Path(os.path.expanduser(w)) if w else self.home / "Documents" / "Nova Work"

    def _limit(self) -> int:
        """agents.max_parallel_jobs, read at most every two seconds (waiting jobs check it often)."""
        now = time.monotonic()
        cached = getattr(self, "_limit_cache", None)
        if cached is None or now - cached[0] > 2.0:
            cached = (now, _clamp(self._c("parallel", DEFAULT_PARALLEL), DEFAULT_PARALLEL, 1, MAX_PARALLEL))
            self._limit_cache = cached
        return cached[1]

    def ask(self, question: str, agent: str = "", folder: str = "", front: dict | None = None,
            on_done: Callable[[Job], None] | None = None, on_progress: Callable[[Job, float], None] | None = None,
            should_stop: Callable[[], bool] | None = None, wait: bool = False, mode: str = "answer", model: str = "",
            account: str = "") -> str:
        """Start one job in the background (mode answer or build). Returns one line for the model: what began (a
        Started) or why nothing did (a plain str)."""
        c = self.cfg()
        if not c["on"]:
            return ("Handing jobs to Claude Code or Codex is off in my settings (agents.delegate). Do it another way, "
                    "or turn it on if the user asks.")
        question = (question or "").strip()
        if not question:
            return "What should it do? Give the whole question in words, with every detail it needs."
        mode = norm_mode(mode)
        if mode == "build" and not c.get("build", True):
            return ("Build jobs are off in my settings (agents.build_jobs), so an agent cannot make files and run "
                    "commands for this. Ask it as a question instead (mode answer), or the user can turn build jobs "
                    "on in their own words.")
        full = self._queue_full()
        if full:
            return full
        model = str(model or "").strip()
        if model and not MODEL_RE.match(model):
            return f"Not started: '{model[:80]}' is not a model name."
        if str(account or "").strip() and not agent:     # the account says which agent
            agent = next((c for c in CODERS if service_accounts.find_account(account, c, self.home)), "")
        pick, why = self.choose(agent)
        if pick is None:
            return why
        acct = None
        if str(account or "").strip():
            acct = service_accounts.find_account(account, pick["id"], self.home)
            if acct is None:
                return (f"Not started: {pick['label']} has no one account called {account}. It has: "
                        + ", ".join(a["name"] for a in service_accounts.accounts(pick["id"], self.home)) + ".")
        jid, num = self._next_id(pick["id"])
        build = mode == "build"
        can_edit = build or c["can_edit"]
        named = os.path.expanduser(str(folder or "").strip())
        if build:
            folder, why = self._build_folder(named, question, c["can_edit"])
        else:
            folder, why = self._answer_folder(named, front, can_edit)
        if why:
            return why
        scratch = not folder                            # nothing named, nothing in front: a folder of its own
        if scratch:
            folder = str(self._scratch(jid))
        timeout = self._time_limit(c)
        job = Job(jid, pick["id"], question, folder, can_edit, mode=mode, num=num, scratch=scratch)
        job.fresh, job.model, job.account = build and not named, model, acct
        found = self.detect()
        backups = [] if agent else [found[k] for k in CODERS if k != pick["id"] and k in found
                                    and found[k]["state"] != "signed_out"]
        queued = self._start(job, [pick, *backups], timeout, on_done, on_progress, should_stop, wait=wait)
        if wait:
            return job.spoken or job.error
        before = self.remembered(pick["id"])
        return Started(self._started_words(job, timeout, queued)
                       + (f" (From memory: {before})" if before and not model and not acct else ""))

    def _build_folder(self, named: str, question: str, may_change: bool) -> tuple[str, str]:
        """(the folder of a build job, "") or ("", why it cannot start): the project the user named, else a fresh one."""
        if not named:
            folder, bad = delegate_folders.make_work_folder(question, self.work_parent(), self.home)
            return (folder, "") if folder else ("", f"Not started: {bad}.")
        if not may_change:
            return "", ("Not started: changing an existing folder needs the setting agents.delegate_can_edit, "
                        "which is off. Call ask_agent again without folder and it builds in a new work folder, "
                        "or the user can allow changes in their own words.")
        return self._named_folder(named, True)

    def _answer_folder(self, named: str, front: dict | None, can_edit: bool) -> tuple[str, str]:
        """(the folder of an answer job, "") or ("", why it cannot start): the one named, else the project in front. Both
        empty: no folder fits, so the job gets its own scratch folder."""
        if named:
            return self._named_folder(named, can_edit)
        folder = delegate_folders.front_project(front, self.home) if front else ""
        if folder and delegate_folders.folder_problem(folder, can_edit, self.home):
            folder = ""
        if not folder and can_edit:
            return "", ("Which folder should it work in? It may change files, so ask the user to name the "
                        "project folder, then call ask_agent again with folder.")
        return folder, ""

    def _named_folder(self, named: str, can_edit: bool) -> tuple[str, str]:
        bad = delegate_folders.folder_problem(named, can_edit, self.home)
        return ("", f"Not started: {bad}.") if bad else (str(Path(named).resolve()), "")

    def _started_words(self, job: Job, timeout: int, queued: bool) -> str:
        mins = f"up to {timeout // 60 or 1} min"
        if job.mode == "build":
            rounds = self._c("rounds", DEFAULT_ROUNDS)
            verb = "building it in the background"
            detail = (f"in {self.short_path(job.folder)}; it may create files and run commands there"
                      f"{', then a review pass checks the result' if rounds else ''}; {mins}")
            like = f"I'll have {job.label} make it."
        else:
            verb = "working on it in the background"
            where = "its own scratch folder" if job.scratch else Path(job.folder).name
            detail = f"{where}, {'it may change files there' if job.can_edit else 'read-only'}, {mins}"
            like = f"I'll ask {job.label}."
        if not queued:
            head = f"Started: {job.label} is {verb} ({detail}). "
        else:
            with self._lock:
                busy = job.folder in self._busy or any(
                    w.folder == job.folder for w in self._waiting if w.num < job.num)
            why = ("another job is working in that folder, so it starts right after that one" if busy else
                   f"{self._limit()} jobs are already running, the most at once (agents.max_parallel_jobs), so it "
                   "starts when one finishes")
            head = f"Queued: {job.label} will be {verb} ({detail}); {why}. "
        return (head + f"Tell the user in a few words, like \"{like}\" You will hear back when it is done, and the "
                "full result goes on screen; meanwhile keep working on anything else. The user can say stop to "
                f"cancel every job, or stop job {job.num} for only this one.")

    def short_path(self, folder: str) -> str:
        """A folder as the user would say it: ~/... inside the home folder."""
        try:
            return "~/" + str(Path(folder).resolve().relative_to(self.home.resolve()))
        except ValueError:
            return folder

    # ---- words ----------------------------------------------------------------------------------------------
    def _doing(self, j: Job) -> str:
        if j.phase == "waiting":
            with self._lock:
                busy = j.folder in self._busy
            return "waiting for its folder" if busy else "waiting for a free slot"
        return {"reviewing": "reviewing the result", "fixing": "fixing what the review found"}.get(
            j.phase, "building" if j.mode == "build" else "working")

    def _finished_words(self, j: Job) -> str:
        return (f"{j.label}, {j.status} in {j.seconds:.0f} s"
                + (f", review {j.review}" if j.review and j.review != "off" else "")
                + (f": {j.spoken}" if j.spoken else (f" ({j.error})" if j.error else ""))
                + (f" Folder: {j.folder}." if j.mode == "build" else ""))

    def status_text(self, which: str = "") -> str:
        if str(which or "").strip():
            j = self.find(which)
            if j is None:
                return f"There is no job {which}."
            if not j.running:
                return f"Job {j.num} is over: " + self._finished_words(j) + "."
            return (f"Job {j.num}: {j.label} has been {self._doing(j)} for {int(time.monotonic() - j.t0)} seconds "
                    f"on: {j.question[:160]}")
        jobs = self.running_jobs()
        if len(jobs) == 1:
            j = jobs[0]
            return (f"{j.label} has been {self._doing(j)} for {int(time.monotonic() - j.t0)} seconds on: "
                    f"{j.question[:160]}")
        if jobs:
            return (f"{len(jobs)} jobs: " + "; ".join(
                f"job {j.num}, {j.label}, {self._doing(j)} for {int((time.monotonic() - j.t0) // 60)} min: "
                f"{j.question[:100]}" for j in jobs) + ".")
        if self.last is not None:
            return "Nothing running. Last: " + self._finished_words(self.last) + "."
        return "Nothing running and nothing asked yet."

    def list_text(self) -> str:
        found = self.detect(force=False)
        if not found:
            return self.no_agent_words(found)
        words = {"ready": "signed in", "unknown": "found (sign-in state unknown)", "signed_out": "not signed in",
                 "found": "found (asked through the agents bridge, only when the user names it)"}
        c = self.cfg()
        accounts = {k: [a["name"] for a in service_accounts.accounts(k, self.home)] for k in found if k in CODERS}
        return ("Agents I can ask: " + "; ".join(
            f"{v['label']}: {words[v['state']]}" + (f", accounts {', '.join(accounts[k])}" if len(accounts.get(k, ())) > 1
                                                    else "") for k, v in found.items())
                + f". Preference: {c['prefer'] or 'auto'}. They may change files: {'yes' if c['can_edit'] else 'no'}."
                + (f" Build jobs: on, in {self.short_path(str(self.work_parent()))}." if c.get("build", True)
                   else " Build jobs: off.")
                + f" Up to {c.get('parallel', DEFAULT_PARALLEL)} jobs at once.")


def get(brain) -> Delegator:
    d = getattr(brain, "delegator", None)
    if d is None:
        d = Delegator(brain.settings, log=nova_log)
        d.memory = getattr(brain, "memory", None)
        d.services.state = getattr(brain, "store", None)
        d.services.agreed = lambda: bool(flow.SetupStore(paths.data_dir() / "onboarding.json").load().get("consent"))
        d.services.ask = _asker(brain)
        d.advise = d.services.advise = _adviser(d.services.ask)
        brain.delegator = d
    return d


def _asker(brain) -> Callable:
    """One request to the background model, on whatever provider Nova uses. quiet: with the least thinking it takes."""
    def ask(quiet: bool = False, **kw):
        model = background_model(brain.settings.get())
        how = quiet_thinking(model) if quiet else {"thinking": {"type": "adaptive"}}

        def send(how: dict):
            return brain.keys.client.beta.messages.create(model=model, betas=["server-side-fallback-2026-07-01"], fallbacks="default", **{
                **kw, **how, "output_config": {"effort": "low", **how.get("output_config", {}), **kw.get("output_config", {})}})
        try:
            return send(how)
        except Exception as e:
            other = thinking_from_error(model, e, how)
            if other is None:
                raise
            return send(other)
    return ask


def _adviser(ask: Callable) -> Callable[..., dict]:
    """One small question to the background model, answered as the schema says."""
    def advise(system: str, what: dict, schema: dict) -> dict:
        resp = ask(max_tokens=8000, system=system, messages=[{"role": "user", "content": json.dumps(what, ensure_ascii=False)}],
                   output_config={"format": {"type": "json_schema", "schema": schema}})
        text = next((b.text for b in resp.content if getattr(b, "type", "") == "text"), "")
        return wire.loads_json(text) if text else {}
    return advise
