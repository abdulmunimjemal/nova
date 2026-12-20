"""Actions and look-ups in the services the user connected to their own Claude Code (Notion, GitHub, Slack, Jira...).

agent_action, setting agents.actions, on by default: Nova has no OAuth MCP client of its own, so what the user wants in
such a service is handed to Claude Code, in the account of theirs that has it (novakit/integrations/services.py knows
them all). The run is: claude -p --output-format json --allowedTools Read,Glob,Grep,WebSearch plus the tools of the
services named for this action --disallowedTools Edit,Write,NotebookEdit,Bash plus every other service,
--permission-prompts none, in its own scratch folder, with the user's MCP config loaded (no --strict-mcp-config). An
action that only looks something up (changes false) gets the exact list of tools that only read, so it can change
nothing, and may run in every account that has the service. Only for turns that came from the user. Codex is not used
for actions: codex exec has no flag to limit a run to named MCP servers (its MCP tools are not covered by the sandbox),
so it cannot be limited safely.
"""
from __future__ import annotations

import copy
import json
import subprocess
import threading
from typing import Callable
from novakit.setup import doctor
from novakit.integrations import agent_mcp, delegate_prompts, services as services_mod
from novakit.integrations.delegate_agents import LABELS
from novakit.integrations.delegate_run import Job


class ServicesMixin:
    """Delegator: short runs for services.Services, and actions in the user's services."""

    def _print(self, agent: dict, args: list[str], prompt: str, timeout: float, account: dict | None = None) -> str | None:
        """What one short run of an agent's program printed, or None. Stopped with Nova (shutdown)."""
        p = self.popen([agent["exe"], *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                       cwd=str(self._scratch()), env=services_mod.env_for(account, self.child_env(agent)),
                       start_new_session=True, text=True)
        with self._lock:
            self._short.add(p)
        try:
            return p.communicate(input=prompt, timeout=timeout)[0]
        except subprocess.TimeoutExpired:
            self._kill(p)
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
        r = self.status_run([agent["exe"], "auth", "status"], services_mod.env_for(account, self.child_env(agent)),
                            str(self.home), doctor.AGENT_TIMEOUT) if agent else None
        try:
            got = json.loads(r[1][r[1].index("{"):])
            return got if isinstance(got, dict) else {}
        except (TypeError, ValueError, IndexError):
            return {}

    def service_rows(self) -> list[dict]:
        """services.known(), and for an account that was not looked at yet the names its configuration file lists."""
        rows, kept = services_mod.known(self.home), services_mod.load()
        normal = services_mod.accounts("claude", self.home)[0]
        if normal["id"] not in kept:
            rows = [{"name": n, "label": n, "read": [], "tools": [], "watch": False, "look_for": "", "account": normal,
                     "who": normal["name"]} for n in agent_mcp.names("claude", self.home)] + rows
        return rows

    # ---- actions --------------------------------------------------------------------------------------------
    def do(self, instruction: str, services, on_done: Callable[[Job], None] | None = None,
           on_progress: Callable[[Job, float], None] | None = None, should_stop: Callable[[], bool] | None = None,
           wait: bool = False, changes: bool = True, account: str = "") -> str:
        """Start one action in the user's services (those of their Claude Code accounts) in the background. One that only
        looks something up (changes False) runs in every account that has the service, with look-up tools only.
        Returns one line for the model: what started, or why not. The caller checks the turn came from the user."""
        c = self.cfg()
        if not c["on"] or not c["actions"]:
            return ("Actions through Claude Code are off in my settings (agents.actions). Tell the user in a few "
                    "words; turn it on only if they ask.")
        instruction = (instruction or "").strip()
        if not instruction:
            return "What should it do? Give the whole action in words, with every detail it needs."
        rows = self.service_rows()
        if not rows:
            self._look_again()
            return ("Claude Code has no MCP servers set up, so there is no service to act in. Tell the user in one "
                    "short sentence; they can add one with claude mcp add.")
        only = None
        if str(account or "").strip():
            only = services_mod.find_account(account, "claude", self.home)
            if only is None:
                return (f"Not started: there is no one account called {account}. "
                        + services_mod.summary(rows) + " Call again with one of these names.")
        fits, missing = self._accounts_with(services, rows, only)
        if not fits:
            self._look_again()
            return self._not_connected(missing, rows, only)
        if changes and len(fits) > 1:
            return ("Not started: " + " and ".join(f"{a['name']} ({p[0]['who']})" for a, p in fits) + " both have it. Call "
                    "again with account: the one the request, your memory or the conversation points to; if nothing does, "
                    "ask the user which one, and remember it (memory, section tools).")
        if not changes and any(not s["read"] for _, p in fits for s in p):
            exact = [(a, p) for a, p in fits if all(s["read"] for s in p)]
            fits = exact or fits[:1]              # not sorted yet: as an action, in one account
        full = self._queue_full()
        if full:
            return full
        pick, why = self.choose("claude")
        if pick is None:
            return why
        timeout = self._time_limit(c)
        jobs, queued = [], False
        if len(fits) > 1 and on_done is not None:
            on_done = self._all_together(len(fits), on_done)
        for a, picked in fits:
            job = self._action_job(instruction, a, picked, changes, several=len(fits) > 1)
            others = tuple(x["name"] for x in rows if x["account"]["id"] == a["id"] and x["name"] not in job.servers)
            queued = self._start(job, [pick], timeout, on_done, on_progress, should_stop, others=others, wait=wait) or queued
            jobs.append(job)
        if wait:
            j = self._one_of(jobs)
            return j.spoken or j.error
        return self._action_started_words(jobs, fits, timeout, queued)

    def _accounts_with(self, services, rows: list[dict], only: dict | None) -> tuple[list[tuple[dict, list[dict]]], list[str]]:
        """([(account, its rows of these services)] for every account that has them all, the names no account knew)."""
        fits, missing = [], []
        for a in services_mod.accounts("claude", self.home):
            if only is not None and a["id"] != only["id"]:
                continue
            picked, unknown = services_mod.pick(services, [x for x in rows if x["account"]["id"] == a["id"]])
            if picked and not unknown:
                fits.append((a, picked))
            else:
                missing += [u for u in unknown if u not in missing]
        return fits, missing

    def _not_connected(self, missing: list[str], rows: list[dict], only: dict | None) -> str:
        have = {x["name"] for x in rows}
        codex = [n for n in agent_mcp.names("codex", self.home) if n not in have]
        here = [x for x in rows if only is None or x["account"]["id"] == only["id"]]
        return (f"Not started: Claude Code has no MCP server for {', '.join(missing) or 'no service named'}. It has: "
                + (services_mod.summary(here) if here else "nothing there.")
                + (f" Codex has {', '.join(codex)}, but actions run only through Claude Code." if codex else "")
                + " Say so in one short sentence, or call again with the right service. (Their connections are being "
                "looked at again now: one they just added is there in a minute.)")

    def _action_job(self, instruction: str, account: dict, picked: list[dict], changes: bool, several: bool) -> Job:
        """The job for one account, limited to the picked services; one that only looks gets only the tools that read."""
        jid, num = self._next_id("claude", "-action")
        names = tuple(s["name"] for s in picked)
        job = Job(jid, "claude", instruction, str(self._scratch(jid)), False, names, num=num, scratch=True)
        job.account = account if account["dir"] else None
        if several or account["dir"]:
            job.label = f"Claude Code ({account['name']})"
        if not changes and all(s["read"] for s in picked):
            job.allow = tuple(agent_mcp.tool_prefix(s["name"]) + t for s in picked for t in s["read"])
            job.deny = tuple(agent_mcp.tool_prefix(s["name"]) + t for s in picked for t in s["tools"]
                             if t not in s["read"])
        return job

    def _action_started_words(self, jobs: list[Job], fits: list[tuple[dict, list[dict]]], timeout: int, queued: bool) -> str:
        what = " and ".join(dict.fromkeys(s["label"] for _, p in fits for s in p))
        where = f", in {len(fits)} of their accounts at once" if len(fits) > 1 else ""
        return ((f"Queued (job {jobs[0].num}): {self._limit()} jobs are already running, the most at once; it starts when "
                 "one finishes. " if queued else "Started: ")
                + f"Claude Code is doing it in the background with {what}{where} (up to "
                f"{timeout // 60 or 1} min). Tell the user in a few words, like \"I'll have Claude Code do it in "
                f"{what}.\" You will hear back when it is done; then say what it did. The user can say stop to "
                f"cancel it (this is job {' and '.join(str(j.num) for j in jobs)}).")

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
            job.label = LABELS[job.agent]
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

    def _look_again(self) -> None:
        """A service that is not known was asked for: look at every account again, in the background."""
        threading.Thread(target=lambda: self.services.scan(force=True), name="nova-services-scan", daemon=True).start()
