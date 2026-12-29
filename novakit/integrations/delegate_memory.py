"""How an agent is to be run (account, model), and what Nova remembers about it.

The account and model come from the tool call, else from Nova's memory (section tools, the line "<agent>, last run:").
When a run fails, the background model reads the error, the models and the accounts there are, and may name another way;
it is tried once, and that line says from then on what failed and what works.
"""
from __future__ import annotations

import re
import time
from datetime import datetime
from novakit.brain.memory.writer import Provenance
from novakit.setup import doctor
from novakit.integrations import delegate_prompts, service_accounts
from novakit.integrations.delegate_agents import LABELS
from novakit.integrations.delegate_run import MIN_STEP, Job

MODEL_RE = re.compile(r"^[A-Za-z0-9][\w.:/\[\]-]{0,79}$")
CLAUDE_MODELS = ("haiku", "sonnet", "opus")     # names Claude Code keeps current itself
LAST_RUN = "{label}, last run:"                 # the line about an agent in memory, section tools
WORKS_RE = re.compile(r"last run: works with(?: model (?P<model>[^\s,;]+))?(?:,? ?account (?P<account>[^;]+?))?;")


class LastRunMixin:
    """Delegator: the way an agent runs (model, account), and the memory line about its last run."""

    def _models(self, agent: dict, account: dict | None) -> list[str]:
        if agent["id"] == "claude":
            return list(CLAUDE_MODELS)
        try:
            text = self._print(agent, ["debug", "models"], "", doctor.AGENT_TIMEOUT + 5, account) or ""
        except OSError:
            return []
        return [m for m in dict.fromkeys(re.findall(r'"slug"\s*:\s*"([^"]+)"', text)) if MODEL_RE.match(m)][:30]

    def remembered(self, agent_id: str) -> str:
        """Memory's line about this agent's last run, or empty."""
        start = LAST_RUN.format(label=LABELS[agent_id])
        try:
            return next((e for e in self.memory.entries("tools") if e.startswith(start)), "") if self.memory else ""
        except Exception:
            return ""

    def _way(self, agent_id: str) -> tuple[str, dict | None]:
        """(model, account) that worked last time when the agent's own choice did not."""
        m = WORKS_RE.search(self.remembered(agent_id))
        if not m:
            return "", None
        model = m["model"] or ""
        return (model if MODEL_RE.match(model) else ""), service_accounts.find_account(m["account"] or "", agent_id, self.home)

    def _note(self, agent_id: str, words: str) -> None:
        if self.memory is None:
            return
        start = LAST_RUN.format(label=LABELS[agent_id])
        try:
            with self.memory.by(Provenance("delegate", source="delegate")):     # how a coding agent ran, by Nova
                self.memory.keep_line("tools", start, f"{start} {words}" if words else "", source="delegate")
        except Exception as e:
            self.log(f"  (could not remember how {LABELS[agent_id]} ran: {type(e).__name__})")

    def _another_way(self, job: Job, agent: dict) -> bool:
        """After a failed run: the background model reads the error and may name another model or account. True when
        the job now has one to try."""
        if self.advise is None or job.status != "failed":
            return False
        accounts = service_accounts.accounts(agent["id"], self.home)
        now = job.account or accounts[0]
        kept = service_accounts.load()
        models = self._models(agent, job.account)
        others = [a for a in accounts if a["id"] != now["id"]]
        if not others and not [m for m in models if m != job.model]:
            return False
        try:
            got = self.advise(delegate_prompts.OTHER_WAY_PROMPT, {
                "agent": job.label, "error": job.error, "model": job.model or "its own default", "models": models,
                "account": now["name"], "accounts": [{"name": a["name"], "who": (kept.get(a["id"]) or {}).get("email", "")}
                                                     for a in others]}, delegate_prompts.OTHER_WAY_SCHEMA) or {}
        except Exception as e:
            self.log(f"  (no other way for {job.label}: {type(e).__name__})")
            return False
        model = got.get("model") if got.get("model") in models else ""
        account = next((a for a in others if a["name"] == got.get("account")), None)
        if not got.get("again") or not ((model and model != job.model) or account):
            return False
        job.model, job.account = model or ("" if account else job.model), account or job.account
        return True

    def _how(self, job: Job) -> str:
        return " ".join(x for x in (f"model {job.model}" if job.model else "",
                                    f"account {job.account['name']}" if job.account and job.account["dir"] else "") if x)

    def _run_agent(self, job: Job, agent: dict, on_progress, should_stop) -> None:
        """One agent with a question or a build: the way that worked last time, and after an error another way once.
        What happened is kept in memory, for next time."""
        told = bool(job.model or job.account)
        if not told:
            job.model, job.account = self._way(agent["id"])
        why = ""
        for go in range(2):
            left = int(job.deadline - time.monotonic())
            if go and left < MIN_STEP:
                break
            self._attempt(job, agent, max(1, left), on_progress, should_stop)
            if job.status != "failed":
                break
            failed = f"{self._how(job) or 'its own choice of model and account'} failed on {datetime.now():%-d %b %Y}: {job.error}"
            why = why or failed
            if go or not self._another_way(job, agent):
                break
            self.log(f"  [ask {job.label}] failed ({job.error}); trying again with {self._how(job) or 'its own default'}")
        if job.status == "failed":
            self._note(agent["id"], f"{why[:380]}. Try again when it is needed.")
        elif job.status == "done" and why:
            self._note(agent["id"], f"works with {self._how(job)}; {why[:380]}" if self._how(job) else "")
        elif job.status == "done" and " failed on " in self.remembered(agent["id"]) and not WORKS_RE.search(
                self.remembered(agent["id"])):
            self._note(agent["id"], "")                  # it works again
