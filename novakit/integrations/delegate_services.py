"""Actions and look-ups in the services the user connected to their own programs (Notion, GitHub, Slack, Jira, mail...).

agent_action, setting agents.actions, on by default. The model names the services; which way leads there is decided here
(novakit/integrations/services.py says what there is): a place whose tools Nova calls by itself, else a run of Claude Code in
the account that has the service. When one way fails before anything was changed, the next one is tried.

- By itself: service_loop.py with the tools of the named services, and only those that read unless something is to be changed.
- Claude Code: claude -p --output-format json --allowedTools Read,Glob,Grep,WebSearch plus the tools of the services named for
  this action --disallowedTools Edit,Write,NotebookEdit,Bash plus every other service, --permission-prompts none, in its own
  scratch folder, with the user's MCP config loaded (no --strict-mcp-config).

Both run as one job: progress, stop, the saved answer and the record are the same. One that is over quickly answers in the same
turn. Only for turns that came from the user.
"""
from __future__ import annotations

import copy
import json
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable
from novakit.setup import doctor
from novakit.integrations import delegate_prompts, delegate_run, mcp_find, service_accounts as accounts_mod, services as services_mod
from novakit.integrations.delegate_run import Job
from novakit.integrations.connectors._common import ON_SCREEN
from novakit.safety import redact

PATIENCE_S = 15.0                        # an action that Nova does by itself may answer within the turn


class Ending:
    """The end of a job, told once: in the turn that still waits for it, or by itself later."""

    def __init__(self, on_done: Callable[[Job], None] | None, waiting: bool):
        self.on_done, self.waiting, self.job = on_done, waiting, None
        self.lock, self.over = threading.Lock(), threading.Event()

    def done(self, job: Job) -> None:
        with self.lock:
            self.job = job
            self.over.set()
            if self.waiting:
                return
        if self.on_done is not None:
            self.on_done(job)

    def wait(self, seconds: float, leave: Callable[[], bool]) -> Job | None:
        """The job when it ends in this time, else None, and it is told by itself."""
        end = time.monotonic() + seconds
        while time.monotonic() < end and not leave() and not self.over.wait(0.1):
            pass
        with self.lock:
            self.waiting = False
            return self.job


class ServicesMixin:
    """Delegator: short runs for services.Services, and actions in the user's services."""

    def _print(self, agent: dict, args: list[str], prompt: str, timeout: float, account: dict | None = None) -> str | None:
        """What one short run of an agent's program printed, or None. Stopped with Nova (shutdown)."""
        p = self.popen([agent["exe"], *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                       cwd=str(self._scratch()), env=accounts_mod.env_for(account, self.child_env(agent)),
                       start_new_session=True, text=True)
        with self._lock:
            self._short.add(p)
        try:
            return p.communicate(input=prompt, timeout=timeout)[0]
        except subprocess.TimeoutExpired:
            delegate_run.kill(p)
            return None
        finally:
            with self._lock:
                self._short.discard(p)

    def _claude(self) -> dict | None:
        c = self.cfg()
        agent = self.detect().get("claude") if c["on"] and c["actions"] else None
        return agent if agent and agent["state"] != "signed_out" else None

    def service_run(self, account: dict, args: list[str], prompt: str, timeout: float) -> str | None:
        """A run for services.Services: the quick model, nothing kept in the user's session list, anything that was not
        allowed is refused."""
        agent = self._claude()
        if agent is None:
            return None
        flags = agent.get("flags") or set()
        more = [x for f, v in (("--permission-prompts", "none"), ("--no-session-persistence", None),
                               ("--max-budget-usd", services_mod.MAX_USD)) if f in flags for x in (f, v) if x]
        return self._print(agent, ["-p", "--model", services_mod.MODEL, *more, *args], prompt, timeout, account)

    def account_status(self, account: dict) -> dict:
        """What the agent says about who is signed in there: {"loggedIn", "email", "orgName"...}."""
        agent = self._claude()
        r = self.status_run([agent["exe"], "auth", "status"], accounts_mod.env_for(account, self.child_env(agent)),
                            str(self.home), doctor.AGENT_TIMEOUT) if agent else None
        try:
            got = json.loads(r[1][r[1].index("{"):])
            return got if isinstance(got, dict) else {}
        except (TypeError, ValueError, IndexError):
            return {}

    def codex_run(self, account: dict) -> dict | None:
        """How the program of this Codex account is started, None when there is none."""
        c = self.cfg()
        folder = Path(account["dir"]) if account["dir"] else Path(self.services.home or mcp_find.HOME or self.home) / accounts_mod.NORMAL["codex"]
        exe = self.finder("codex", self.env, self.home) if c["on"] and c["actions"] and folder.is_dir() else None
        return {"exe": exe, "env": accounts_mod.env_for(account, self.child_env({"id": "codex", "exe": exe}))} if exe else None

    def service_rows(self) -> list[dict]:
        """What can be used, and for a Claude Code that was not looked at yet the names its settings file lists."""
        rows, kept, home = self.services.usable(), accounts_mod.load(), Path(self.services.home or mcp_find.HOME or self.home)
        normal = accounts_mod.accounts("claude", self.services.home)[0]
        if normal["id"] not in kept:
            rows = [{"name": e.name, "label": e.name, "read": [], "tools": [], "watch": False, "look_for": "", "holds": [], "account": normal,
                     "who": normal["name"]} for e in mcp_find.in_file(home / ".claude.json")] + rows
        return rows

    # ---- actions --------------------------------------------------------------------------------------------
    def do(self, instruction: str, services, on_done: Callable[[Job], None] | None = None,
           on_progress: Callable[[Job, float], None] | None = None, should_stop: Callable[[], bool] | None = None,
           wait: bool = False, changes: bool = True, account: str = "", patience: float = 0.0,
           leave: Callable[[], bool] = lambda: False, on_quick: Callable[[Job], None] | None = None) -> str:
        """Start one action in the user's services. One that only looks something up (changes False) asks every account that has
        the service, with look-up tools only. patience: how long the turn may wait for the end; leave() ends the waiting.
        Returns one line for the model: the answer, what started, or why not. The caller checks the turn came from the user."""
        c = self.cfg()
        if not c["on"] or not c["actions"]:
            return ("Actions in their services are off in my settings (agents.actions). Tell the user in a few words; turn it on "
                    "only if they ask.")
        instruction = (instruction or "").strip()
        if not instruction:
            return "What should be done? Give the whole action in words, with every detail it needs."
        rows = self.service_rows()
        if not rows:
            self.services.look_again()
            return f"No service is connected that you could use. {ON_SCREEN}"
        only = None
        if str(account or "").strip():
            only = accounts_mod.find_account(account, home=self.services.home)
            if only is None:
                return (f"Not started: there is no one account called {account}. "
                        + accounts_mod.summary(rows) + " Call again with one of these names.")
        fits, missing = self._places_with(services, rows, only)
        if not fits:
            self.services.look_again()
            return self._not_connected(missing, rows, only)
        if not changes:                            # what is not sorted yet runs as an action, in one account
            fits = [p for p in fits if all(s["read"] for s in p)] or [p for p in fits if not accounts_mod.direct(p[0])][:1]
            if not fits:
                return "Not started: nothing in it is known to only look things up. Call again with changes true if that is what they want."
        chains = [[r["rows"] for r in chain] for chain in accounts_mod.ways([{**p[0], "rows": p} for p in fits], act=changes)]
        if changes and len(chains) > 1:
            return ("Not started: " + " and ".join(f"{ch[0][0]['account']['name']} ({ch[0][0]['who']})" for ch in chains) + " each have it, for "
                    "different accounts. Call again with account: the one the request, your memory or the conversation points to; if nothing "
                    "does, ask the user which one, and remember it (memory, section tools).")
        agents = []
        if any(not accounts_mod.direct(p[0]) for chain in chains for p in chain):
            pick, why = self.choose("claude")
            if pick is not None:
                agents = [pick]
            chains = [left for chain in chains if (left := [p for p in chain if pick or accounts_mod.direct(p[0])])]
            if not chains:
                return why
        full = self._queue_full()
        if full:
            return full
        quick = patience > 0 and all(accounts_mod.direct(chain[0][0]) for chain in chains)
        end = Ending(on_done, quick)
        each = None if on_done is None and not quick else end.done if len(chains) == 1 else self._all_together(len(chains), end.done)
        timeout, jobs, queued = c["timeout"], [], False
        for chain in chains:
            job = self._service_job(instruction, chain, changes)
            queued = self._start(job, agents, timeout, each, on_progress, should_stop, wait=wait) or queued
            jobs.append(job)
        if wait:
            j = self._one_of(jobs)
            return j.spoken or j.error
        over = end.wait(patience, leave) if quick else None
        if over is None:
            return self._action_started_words(jobs, timeout, queued)
        if on_quick is not None:
            on_quick(over)
        return self._over_words(over)

    def _places_with(self, services, rows: list[dict], only: dict | None) -> tuple[list[list[dict]], list[str]]:
        """([the rows of these services] for every place that has them all, the names no place knew). When no single place has
        them all, the ones that Nova reaches by itself are put together."""
        fits, missing, by = [], None, {}
        for r in rows:
            if only is None or only["id"] in (r["account"]["id"], r["account"].get("of")):
                by.setdefault(r["account"]["id"], []).append(r)
        for some in by.values():
            picked, unknown = accounts_mod.pick(services, some)
            if picked and not unknown:
                fits.append(picked)
            missing = unknown if missing is None else [m for m in missing if m in unknown]
        if not fits and not missing and by:
            names = [services] if isinstance(services, str) else list(services or [])
            mixed = [next((p for some in by.values() if accounts_mod.direct(some[0]) and (p := accounts_mod.pick([n], some)[0])), None) for n in names]
            if mixed and all(mixed):
                fits = [[r for p in mixed for r in p]]
        return fits, missing or ([] if fits else [str(x) for x in ([services] if isinstance(services, str) else services or [])])

    def _not_connected(self, missing: list[str], rows: list[dict], only: dict | None) -> str:
        here = [x for x in rows if only is None or only["id"] in (x["account"]["id"], x["account"].get("of"))]
        if len(missing) > 1 and all(any(accounts_mod.pick([m], [x])[0] for x in here) for m in missing):
            return f"Not started: {' and '.join(missing)} are connected, but not in one place. Call again for one of them at a time."
        wants = [f"{s['label']} is set up in {accounts_mod.via(s['account'])} but needs a sign-in there" for s in accounts_mod.rows(self.services.home)
                 if s.get("state") == "sign-in" and any(accounts_mod.pick([m], [s])[0] for m in missing)]
        return (f"Not started: nothing they connected has {', '.join(missing) or 'the service (none was named)'}. Connected: "
                + (accounts_mod.summary(here) if here else "nothing there.") + (f" {'; '.join(dict.fromkeys(wants))}." if wants else "")
                + f" {ON_SCREEN} Or call again with the right service. (What they connected is being looked at again now: one they "
                "just added is there in a minute.)")

    def _service_job(self, instruction: str, chain: list[list[dict]], changes: bool) -> Job:
        jid, num = self._next_id(chain[0][0]["account"]["agent"], "-action")
        job = Job(jid, "claude", instruction, str(self._scratch(jid)), False, tuple(s["name"] for s in chain[0]), num=num, scratch=True)
        job.ways, job.changes = chain, changes
        self._take_way(job, chain[0])
        return job

    def _take_way(self, job: Job, picked: list[dict]) -> None:
        """Set the job to this way. A run of Claude Code is limited to the picked services, one that only looks to their tools that read."""
        a = picked[0]["account"]
        job.direct, job.label, job.who = accounts_mod.direct(picked[0]), accounts_mod.via(a), picked[0]["who"]
        job.servers, job.services = tuple(s["name"] for s in picked), tuple(dict.fromkeys(s["label"] for s in picked))
        job.account, job.allow, job.deny = a if a["agent"] == "claude" and a["dir"] else None, None, ()
        if not job.direct and not job.changes and all(s["read"] for s in picked):
            pre = mcp_find.tool_prefix
            job.allow = tuple(pre(s["name"]) + t for s in picked for t in s["read"])
            job.deny = tuple(pre(s["name"]) + t for s in picked for t in s["tools"] if t not in s["read"])

    def work_ways(self, job: Job, agents: list[dict], on_progress, should_stop) -> None:
        """The job over its first way that works. One that changed something before it failed is not tried again."""
        for n, picked in enumerate(job.ways):
            if n:
                job.tried.append((job.label, job.error))
                self.log(f"  [{', '.join(job.services)} over {job.label}] failed ({job.error}); trying {accounts_mod.via(picked[0]['account'])}")
                job.status, job.answer, job.error = "running", "", ""
                self._take_way(job, picked)
            left = max(1, int(job.deadline - time.monotonic()))
            if job.direct:
                self._go(job, picked, left, on_progress, should_stop)
            else:
                here = picked[0]["account"]["id"]
                others = tuple(x["name"] for x in self.service_rows() if x["account"]["id"] == here and x["name"] not in job.servers)
                self._attempt(job, agents[0], left, on_progress, should_stop, others)
            why = delegate_prompts.not_reached(job.answer) if job.status == "done" else ""
            if why:
                job.status, job.error = "failed", f"{', '.join(job.services)} in {job.label}: {why}"
            if job.status == "done" and n:
                accounts_mod.mark_missed([r for p in job.ways[:n] for r in p])
            elif job.status == "failed" and job.changes and not job.direct and not why:
                job.changed = True                 # an agent that broke off cannot say what it already did
                job.error += ". Part of it may be done already"
            if job.status != "failed" or job.changed:
                return

    def _go(self, job: Job, picked: list[dict], left: int, on_progress, should_stop) -> None:
        def stop() -> bool:
            self._still(job, on_progress)
            return self._stop_asked(job, should_stop)
        try:
            done = self.services.go(picked, job.question, changes=job.changes, stop=stop, timeout=left)
            job.status, job.answer, job.changed = "done", done.text, done.changed
        except services_mod.Failed as e:
            job.status, job.changed = e.stopped or "failed", e.changed
            job.error = str(e) + (", and part of it may be done already" if e.changed else "")

    def _action_started_words(self, jobs: list[Job], timeout: int, queued: bool) -> str:
        what = " and ".join(dict.fromkeys(x for j in jobs for x in j.services))
        where = f", in {len(jobs)} of their accounts at once" if len(jobs) > 1 else ""
        who = "Claude Code is doing it" if not all(j.direct for j in jobs) else "You are doing it"
        return ((f"Queued (job {jobs[0].num}): {self._limit()} jobs are already running, the most at once; it starts when "
                 "one finishes. " if queued else "Started: ")
                + f"{who} in the background with {what}{where} (up to {timeout // 60 or 1} min). Tell the user in a few words, like "
                f"\"I'm on it in {what}.\" You will hear back when it is done; then say what was done. The user can say stop to "
                f"cancel it (this is job {' and '.join(str(j.num) for j in jobs)}).")

    @staticmethod
    def _over_words(job: Job) -> str:
        what = " and ".join(job.services)
        if job.status != "done":
            tried = "; ".join(dict.fromkeys([*(why for _, why in job.tried), job.error]))
            return (f"It could not be done in {what}, in any way there is. Say so in a few words, or do it another way.\n"
                    + redact.fence("WHY", tried, 2_000))
        here = job.who
        more = list(dict.fromkeys(f"{p[0]['account']['name']} ({p[0]['who']})" for p in job.ways if p[0]["who"] != here))
        return (f"Done already, in {what}. Tell the user what they wanted to know or what was done, in your own words."
                + (f" Only the account {here} was asked; when that is not enough, call again with account: {' or '.join(more)}." if more else "") + "\n"
                + redact.fence("ANSWER", f"{job.card}\n{job.spoken}", 12_000))

    def _all_together(self, n: int, on_done: Callable[[Job], None]) -> Callable[[Job], None]:
        """The same question in n accounts: told once, when the last of them is over."""
        over: list[Job] = []

        def each(job: Job) -> None:
            with self._lock:
                over.append(job)
                last = len(over) == n
            if last:
                on_done(self._one_of(over))
        return each

    def _one_of(self, jobs: list[Job]) -> Job:
        """One job to tell for several that asked the same: what they found, made one by the background model."""
        good = [j for j in jobs if j.status == "done"]
        job = copy.copy((good or jobs)[0])
        if len(good) > 1:
            job.label = " and ".join(dict.fromkeys(j.label.split(" (")[0] for j in good))
            job.card = "\n\n".join(f"**{j.label}**\n\n{j.card}" for j in good)
            job.spoken = " ".join(dict.fromkeys(j.spoken for j in good if j.spoken))
            job.answer = job.card
            answers = [{"account": j.label, "answer": j.card[:20000], "spoken": j.spoken} for j in good]
            try:
                got = self.advise(delegate_prompts.TOGETHER_PROMPT, {"question": job.question, "answers": answers},
                                  delegate_prompts.TOGETHER_SCHEMA) if self.advise else {}
                if got.get("answer") and got.get("spoken"):
                    job.answer = job.card = got["answer"]
                    job.spoken = got["spoken"]
            except Exception as e:
                self.log(f"  (the answers are told as they came: {type(e).__name__})")
        return job
