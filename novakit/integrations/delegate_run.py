"""One coding agent job from the queue to its saved answer: Job, and how Delegator runs several at once.

Background and in parallel: every job runs in its own thread with its own id and number, folder, progress notes
and stop. Up to agents.max_parallel_jobs (1 to 8, default 4) run at once; more wait in a queue (at most 50) and
start in order as slots free up. Two jobs never share a working folder: an answer job without a named folder gets
its own scratch folder (Nova/agents/delegate/scratch/<job id>/, removed when it is left empty) and every build job
its own work folder. Jobs in the same named project folder run one after another, in the order they were asked;
jobs in different folders run side by side. The job table, the queue and the busy folders are guarded by one lock;
answer files have unique names.

Review, like a human would (build jobs only): when the build run is done, a second short run of the same agent,
read-only (the review command line in delegate_agents.py), looks at the folder against the request and answers PASS,
or PROBLEMS with a short list. On problems, one fix run (build rights, same folder) gets that list.
agents.review_rounds (0 to 3, default 1) is how many review and fix rounds may run; 0 means no review. A fix is not
reviewed again unless another round is left. Every step runs within the job's one time limit; a step that would start
with under 30 s left is skipped.

Time: agents.delegate_timeout_s (30 s to 4 hours, default 3600) is the limit of one job, from the moment it starts
running (time in the queue does not count), build steps and review included. Progress notes come after a minute, then
every two minutes.

Stop: "stop" (said, the stop key or the menu bar) cancels every running and waiting job: each process group is
ended. ask_agent action stop with job <number or id> stops only that one. Nova quitting ends them all.

The full answer (for a build job also the review and the file list) is saved under Nova/agents/delegate/<job id>.md
(0600).
"""
from __future__ import annotations

import os
import re
import signal
import subprocess
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable
from novakit.core import store
from novakit.safety import redact
from novakit.integrations import delegate_agents, delegate_folders, delegate_prompts, service_accounts

MODES = ("answer", "build")
PROGRESS_FIRST, PROGRESS_EVERY = 60.0, 120.0    # "still working" after a minute, then a quiet note every 2 min
MAX_WAITING = 50                                # jobs that may wait for a free slot
MIN_STEP = 30                                   # seconds a review or fix step needs to be worth starting


class Job:
    def __init__(self, jid: str, agent: str, question: str, folder: str, can_edit: bool,
                 servers: tuple[str, ...] = (), mode: str = "answer", num: int = 0, scratch: bool = False):
        self.id, self.agent, self.label = jid, agent, delegate_agents.LABELS.get(agent, agent)
        self.question, self.folder, self.can_edit = question, folder, can_edit
        self.account: dict | None = None  # the account of the agent it runs in (services.accounts); None: the normal one
        self.model = ""                  # the model asked for; empty: the agent's own choice
        self.allow: tuple[str, ...] | None = None  # an action that only looks: the exact tools it may use
        self.deny: tuple[str, ...] = ()
        self.servers = tuple(servers)    # an action in these MCP servers (agent_action); () for a question
        self.services: tuple[str, ...] = ()        # what people call them
        self.ways: list[list[dict]] = []           # the ways to them, the best first (service_accounts.ways)
        self.direct = False              # the way it takes now is Nova's own calls, with no agent
        self.changes = self.changed = False        # it may change something; it did
        self.who = ""                              # whose account of the services it is in
        self.mode = "action" if servers else (mode if mode in MODES else "answer")
        self.num = num                   # a small number the user can say ("stop job 2")
        self.scratch = scratch           # its folder is its own scratch folder
        self.started, self.t0 = store.now_iso(), time.monotonic()
        self.status = "running"          # running | done | failed | timeout | cancelled
        self.phase = "waiting"           # waiting | working | reviewing | fixing (while running)
        self.answer = self.spoken = self.card = self.path = self.error = ""
        self.review = ""                 # build jobs: passed | fixed | problems | skipped | unchecked | off
        self.problems = ""               # what the last review found
        self.reviews: list[tuple[str, str]] = []   # (step, text) of every review and fix run
        self.fixes = 0
        self.files: list[str] = []
        self.cmd: list[str] = []         # the main run's command line
        self.cmds: list[list[str]] = []  # every run's command line, in order
        self.tried: list[tuple[str, str]] = []     # (label, why) of agents that failed before this one
        self.err_tail = ""
        self.seconds = 0.0
        self.proc: subprocess.Popen | None = None
        self.cancel = threading.Event()
        self.cancel_why = ""
        self.fresh = False               # its folder was made new for this job
        self.next_note: float | None = None        # when the next progress note is due
        self.deadline = 0.0              # when its time limit ends (set when it starts running)
        self.ended = False               # set once, when the whole job (review included) is over

    @property
    def running(self) -> bool:
        """Still running or waiting. status may already say done while a build job's review runs."""
        return not self.ended

    @property
    def kind(self) -> str:
        """The command line kind of its main run: answer, edit (answer that may change files) or build."""
        if self.mode == "build":
            return "build"
        return "edit" if self.can_edit else "answer"

    def as_dict(self) -> dict:
        return {"id": self.id, "num": self.num, "agent": self.agent, "label": self.label, "mode": self.mode,
                "status": self.status, "phase": self.phase,
                "seconds": round(self.seconds or (time.monotonic() - self.t0), 1), "folder": self.folder,
                "can_edit": self.can_edit, "servers": list(self.servers), "spoken": self.spoken, "path": self.path,
                "review": self.review, "files": list(self.files), "error": self.error}


class Started(str):
    """The line ask() returns when the job really began."""


def should_stop_for(nova) -> Callable[[], bool]:
    """True once the user said stop (or pressed the stop key or the menu bar's Stop): every stop path sets
    stop_note "stop" and then the interrupt (novakit/app/loop.py, conversation.py, transcribe.py, runtime.py)."""
    def check() -> bool:
        return bool(nova is not None and getattr(nova, "interrupt", None) is not None and nova.interrupt.is_set()
                    and getattr(nova, "stop_note", None) == "stop")
    return check


def kill(p) -> None:
    """End a run and everything it started (its process group)."""
    for sig, wait in ((signal.SIGTERM, 2.0), (signal.SIGKILL, 1.0)):
        try:
            os.killpg(p.pid, sig)
        except (OSError, AttributeError):
            try:
                p.kill()
            except Exception:
                pass
        try:
            p.wait(timeout=wait)
            return
        except Exception:
            continue


def talk(p, prompt: str, timeout: float, stop, poll: float = 0.25, tick=None) -> tuple[str, str, str]:
    """(stdout, stderr, why) of a run that was just started: why is "" when it ended by itself, else timeout or cancelled."""
    deadline = time.monotonic() + timeout
    first = True
    while True:
        try:
            out, err = p.communicate(input=prompt if first else None, timeout=poll)
            return out or "", err or "", ""
        except subprocess.TimeoutExpired:
            first = False
        stopped = stop()
        if stopped or time.monotonic() > deadline:
            kill(p)
            try:
                p.communicate(timeout=3)
            except Exception:
                pass
            return "", "", "cancelled" if stopped else "timeout"
        if tick is not None:
            tick()


def _short_command(cmd: list[str]) -> str:
    """The command line for the log: the program's name, and long arguments cut."""
    return " ".join([Path(cmd[0]).name] + [x if len(x) < 160 else x[:120] + f"... ({len(x)} characters)"
                                           for x in cmd[1:]])


class RunMixin:
    """Delegator: the queue, the runs of each job, the review, the saved answer and the stop."""

    # ---- the queue ------------------------------------------------------------------------------------------
    def running(self) -> Job | None:
        """The newest job still running or waiting, or None."""
        r = self.running_jobs()
        return r[-1] if r else None

    def running_jobs(self) -> list[Job]:
        """Every job still running or waiting, oldest first."""
        with self._lock:
            return [j for j in self.jobs.values() if j.running]

    def find(self, which) -> Job | None:
        """A job by its number ("2", "job 2") or its id (or the end of it)."""
        s = re.sub(r"^\s*(job|number|no\.?|#)\s*", "", str(which or "").strip().lower())
        if not s:
            return None
        with self._lock:
            jobs = list(self.jobs.values())
        if s.isdigit():
            return next((j for j in jobs if j.num == int(s)), None)
        return next((j for j in jobs if j.id == s or j.id.endswith(s)), None)

    def _next_id(self, agent_id: str, suffix: str = "") -> tuple[str, int]:
        with self._lock:
            self._seq += 1
            n = self._seq
        return f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{n}-{agent_id}{suffix}", n

    def _queue_full(self) -> str:
        with self._lock:
            waiting = len(self._waiting)
        if waiting >= MAX_WAITING:
            return (f"Not started: {waiting} jobs are already waiting for a free slot. Wait for some to finish, or "
                    "the user can say stop.")
        return ""

    def _next_ready(self) -> Job | None:
        """The waiting job that may start now: a slot is free, its folder is free, and no job asked earlier waits
        for the same folder. Called with the lock held."""
        if self._active >= self._limit():
            return None
        seen: set[str] = set()
        for w in self._waiting:
            if w.folder in self._busy or w.folder in seen:
                seen.add(w.folder)
                continue
            return w
        return None

    def _scratch(self, jid: str = "") -> Path:
        """Its own scratch folder for one job (never shared), or the parent of them all without jid."""
        d = self.dir / "scratch"
        if jid:
            d = d / jid
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _start(self, job: Job, agents: list[dict], timeout: int, on_done, on_progress, should_stop,
               wait: bool = False) -> bool:
        """Put the job in the table and the queue and start its thread. True when it has to wait for a slot or
        for its folder."""
        with self._cond:
            self.jobs[job.id] = job
            self._trim()
            self.job = job
            self._waiting.append(job)
            queued = self._next_ready() is not job
        t = threading.Thread(target=self._run, args=(job, agents, timeout, on_done, on_progress, should_stop),
                             name=f"ask-{job.num}-{job.agent}", daemon=True)
        t.start()
        if wait:
            t.join()
        return queued

    def _trim(self) -> None:
        """Keep the last 50 finished jobs in the table. Called with the lock held."""
        done = [k for k, j in self.jobs.items() if not j.running]
        for k in done[:max(0, len(done) - 50)]:
            del self.jobs[k]

    def _stop_asked(self, job: Job, should_stop) -> bool:
        if job.cancel.is_set():
            return True
        if should_stop is None:
            return False
        try:
            stop = bool(should_stop())
        except Exception:
            stop = False
        if stop:
            job.cancel_why = job.cancel_why or "stop"
        return stop

    def _acquire(self, job: Job, should_stop) -> bool:
        """Wait for a free slot and a free folder. False when the job was stopped while it waited."""
        with self._cond:
            while True:
                if self._stop_asked(job, should_stop):
                    if job in self._waiting:
                        self._waiting.remove(job)
                    self._cond.notify_all()
                    return False
                if self._next_ready() is job:
                    self._waiting.remove(job)
                    self._active += 1
                    self._busy.add(job.folder)
                    job.phase = "working"
                    job.t0 = time.monotonic()          # the time limit counts from here, not from the queue
                    job.next_note = job.t0 + PROGRESS_FIRST
                    return True
                self._cond.wait(max(self.poll, 0.05))

    def _release(self, job: Job) -> None:
        with self._cond:
            self._active = max(0, self._active - 1)
            self._busy.discard(job.folder)
            self._cond.notify_all()

    def _run(self, job: Job, agents: list[dict], timeout: int, on_done, on_progress, should_stop) -> None:
        if self._acquire(job, should_stop):
            try:
                self._work(job, agents, timeout, on_progress, should_stop)
            except Exception as e:
                job.status, job.error = "failed", f"it broke ({type(e).__name__})"
            finally:
                self._release(job)
        else:
            job.status = "cancelled"
        self._finish(job, timeout, on_done)

    # ---- the runs -------------------------------------------------------------------------------------------
    def _work(self, job: Job, agents: list[dict], timeout: int, on_progress, should_stop) -> None:
        """Ask the first agent; when it fails (not a stop, not the time limit) and the user did not name it, ask
        the next one installed, within what is left of the time limit. A build job that is done gets its review."""
        job.deadline = job.t0 + timeout
        if job.ways:
            return self.work_ways(job, agents, on_progress, should_stop)
        used = agents[0] if agents else None
        for n, agent in enumerate(agents):
            left = int(job.deadline - time.monotonic())
            if n:
                if left < MIN_STEP:
                    break
                job.tried.append((job.label, job.error))
                self.log(f"  [ask {job.label}] failed ({job.error}); asking {agent['label']} instead")
                job.agent, job.label = agent["id"], agent["label"]
                job.status, job.answer, job.error = "running", "", ""
                job.model, job.account = "", None
            used = agent
            self._run_agent(job, agent, on_progress, should_stop)
            if job.status != "failed":
                break
        if job.mode == "build" and job.status == "done" and used is not None:
            self._review_and_fix(job, used, on_progress, should_stop)

    def _attempt(self, job: Job, agent: dict, timeout: int, on_progress, should_stop,
                 others: tuple[str, ...] = ()) -> None:
        state, answer, error = self._exec(job, agent, job.kind, delegate_prompts.main_prompt(job), timeout, on_progress,
                                          should_stop, others, main=True)
        job.status, job.answer, job.error = state, answer, error

    def _review_and_fix(self, job: Job, agent: dict, on_progress, should_stop) -> None:
        """Review the folder read-only; on problems, one fix run with build rights; up to agents.review_rounds
        rounds, all within the job's time limit."""
        rounds = self._rounds()
        if rounds <= 0:
            job.review = "off"
            return
        report = job.answer
        for _ in range(rounds):
            left = int(job.deadline - time.monotonic())
            if left < MIN_STEP:
                job.review = job.review or "skipped"
                return
            job.phase = "reviewing"
            prompt = delegate_prompts.review_prompt(job, report)
            state, text, err = self._exec(job, agent, "review", prompt, left, on_progress, should_stop)
            job.reviews.append(("review", text or err or state))
            if state == "cancelled":
                job.status = "cancelled"
                return
            if state != "done":
                job.review = "fixed" if job.fixes else "unchecked"
                return
            ok, problems = delegate_prompts.parse_review(text)
            if ok:
                job.review, job.problems = "passed", ""
                return
            job.review, job.problems = "problems", problems
            left = int(job.deadline - time.monotonic())
            if left < MIN_STEP:
                return
            job.phase = "fixing"
            prompt = delegate_prompts.fix_prompt(job, problems)
            state, text, err = self._exec(job, agent, "build", prompt, left, on_progress, should_stop)
            job.reviews.append(("fix", text or err or state))
            if state == "cancelled":
                job.status = "cancelled"
                return
            if state != "done":
                return                                  # the problems stay listed
            if not job.fixes:
                job.reviews.insert(0, ("first report", job.answer))
            job.fixes += 1
            job.review, job.answer, report = "fixed", text, text

    def _exec(self, job: Job, agent: dict, kind: str, prompt: str, timeout: int, on_progress, should_stop,
              others: tuple[str, ...] = (), main: bool = False) -> tuple[str, str, str]:
        """One run of the agent: (done | failed | timeout | cancelled, its answer, the problem in words)."""
        out_file = ""
        try:
            if agent["id"] == "codex":
                fd, out_file = tempfile.mkstemp(prefix="nova-codex-", suffix=".txt")
                os.close(fd)
            cmd = self.command(agent, job.folder, job.can_edit, out_file, job.servers, others, kind=kind,
                               model=job.model, allow=job.allow, deny=job.deny)
            if main:
                job.cmd = cmd
            job.cmds.append(cmd)
            self.log(f"  [ask {job.label} {kind}] {_short_command(cmd)} (in {job.folder})")
            out, err, code, stopped = self._communicate(job, cmd, agent["id"], prompt, timeout, on_progress,
                                                        should_stop)
            if err:
                job.err_tail = redact.redact_provider_text(err[-1500:])
            if stopped:
                return stopped, "", ""
            answer, error = delegate_agents.read_answer(agent["id"], out, err, code, out_file)
            return ("done" if answer and not error else "failed"), answer, error
        except Exception as e:
            return "failed", "", f"it could not start ({type(e).__name__})"
        finally:
            if out_file:
                try:
                    os.unlink(out_file)
                except OSError:
                    pass

    def _communicate(self, job: Job, cmd: list[str], agent_id: str, prompt: str, timeout: int, on_progress,
                     should_stop):
        """(stdout, stderr, exit code, "" or timeout or cancelled)."""
        p = self.popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       cwd=job.folder, env=service_accounts.env_for(
                           job.account, self.child_env({"id": agent_id, "exe": cmd[0]})),
                       start_new_session=True, text=True)
        job.proc = p
        out, err, why = talk(p, prompt, timeout, lambda: self._stop_asked(job, should_stop), self.poll, lambda: self._still(job, on_progress))
        return out[:delegate_agents.MAX_OUT], err[-4000:], p.returncode, why

    @staticmethod
    def _still(job: Job, on_progress) -> None:
        """Says that it is still working, when that is due."""
        job.next_note = job.next_note or time.monotonic() + PROGRESS_FIRST
        if on_progress is not None and time.monotonic() >= job.next_note:
            try:
                on_progress(job, time.monotonic() - job.t0)
            except Exception:
                pass
            job.next_note = time.monotonic() + PROGRESS_EVERY

    # ---- the end --------------------------------------------------------------------------------------------
    def _finish(self, job: Job, timeout: int, on_done) -> None:
        job.seconds = round(time.monotonic() - job.t0, 1)
        if job.status == "done":
            body, job.spoken = delegate_prompts.split_summary(job.answer)
            job.card = body
        elif job.status == "timeout":
            job.error = job.error or f"it ran out of time after {timeout // 60 or 1} minutes"
        elif job.status == "cancelled":
            job.error = job.error or "stopped"
        if job.mode == "build" and job.folder:
            try:
                job.files = delegate_folders.list_files(job.folder)
            except OSError:
                job.files = []
        try:
            job.path = self._save(job)
        except Exception:
            job.path = ""
        if job.scratch:
            try:
                os.rmdir(job.folder)                    # only when the job left it empty
            except OSError:
                pass
        with self._cond:
            job.ended = True
            job.phase = ""
            self.last = job
            self._cond.notify_all()
        self.log(f"  [ask {job.label}] {job.status} in {job.seconds:.0f} s"
                 + (f", review {job.review}" if job.review else ""))
        if on_done:
            try:
                on_done(job)
            except Exception as e:
                self.log(f"  (ask {job.label}: delivering the answer failed: {type(e).__name__})")

    _kill = staticmethod(kill)

    def _save(self, job: Job) -> str:
        d = self.dir
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"{job.id}.md"                         # ids are unique, so parallel jobs never share a file
        steps = "".join(f"\n### {step}\n\n{text}\n" for step, text in job.reviews)
        text = (f"# {job.label} job {job.id}\n\nStarted: {job.started}\nFinished: {store.now_iso()}\nResult: {job.status}\n"
                f"Kind: {job.mode}\nFolder: {job.folder}\nMay change files: {'yes' if job.can_edit else 'no'}\n"
                + (f"Action in: {', '.join(job.servers)}\n" if job.servers else "")
                + (f"Review: {job.review}\n" if job.review else "")
                + f"Seconds: {job.seconds}\n" + (f"Problem: {job.error}\n" if job.error else "")
                + "".join(f"Tried first: {lab} ({why})\n" for lab, why in job.tried)
                + f"\n## {'Action' if job.servers else 'Question'}\n\n{job.question}\n\n## Answer\n\n{job.answer}\n"
                + ("\n## Files\n\n" + "".join(f"- {f}\n" for f in job.files) if job.files else "")
                + (f"\n## Problems the review found\n\n{job.problems}\n" if job.problems else "")
                + (f"\n## Review and fix runs\n{steps}" if steps else "")
                + (f"\n## The agent's error output (end)\n\n{job.err_tail}\n" if job.err_tail and job.status != "done"
                   else ""))
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        return str(p)

    def cancel(self, why: str = "asked", which: str = "") -> str:
        """Stop every running and waiting job, or only the one named by number or id."""
        jobs = self.running_jobs()
        if str(which or "").strip():
            j = self.find(which)
            if j is None or not j.running:
                return f"No running job {which}. " + self.status_text()
            jobs = [j]
        if not jobs:
            return "No agent job is running."
        for j in jobs:
            j.cancel_why = why
            j.cancel.set()
        with self._cond:
            self._cond.notify_all()                    # waiting jobs see it at once
        if len(jobs) == 1:
            many = len(self.running_jobs()) > 1
            return f"Stopping {jobs[0].label}" + (f" (job {jobs[0].num})." if many else ".")
        return f"Stopping {len(jobs)} jobs: " + ", ".join(f"{j.label} (job {j.num})" for j in jobs) + "."

    def shutdown(self) -> None:
        with self._lock:
            short = list(self._short)
        for p in short:
            self._kill(p)
        for j in self.running_jobs():
            j.cancel.set()
            if j.proc is not None:
                self._kill(j.proc)
        self.services.links.close()
