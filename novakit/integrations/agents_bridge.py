"""Nova imports what the user's other personal agents (Hermes Agent, OpenClaw) know about them, after asking.

API for the onboarding screen and the Nova window (all never raise):
    agents_bridge.detect() -> list[dict]
        Read-only. Each agent found: {"agent", "label", "path", "workspace", "mode", "counts": {"user", "people",
        "projects", "kept_there", "skills", "skills_total"}, "already_imported", "can_ask", "question", "options"}.
        question is "Hermes found on this Mac. Import what it knows about you?"; options are
        keep_updated ("Import and keep updated"), once ("Import once") and separate ("Keep separate").
    agents_bridge.pending() -> list[dict]
        The same, only agents the user has not answered for yet (mode "ask").
    agents_bridge.import_now(agent: str, mode: str) -> dict
        agent "hermes" | "openclaw"; mode "keep_updated" | "once" | "separate". Saves the answer in
        agents.<agent>.mode and imports now (nothing for separate). Returns {"agent", "mode", "ok", "imported",
        "skills", "by_section", "skipped", "message"}; message is one plain sentence to show or speak.
    Inside the running Nova these use its bridge (set by attach); elsewhere a fresh one on the same files.

Nova keeps its own memory and database. The other agents are sources:
- Nothing is imported until the user answers (agents.<agent>.mode starts at "ask"). "once" imports what exists now;
  "keep_updated" imports now and re-reads their files when they change (a cheap file-date check every
  agents.poll_seconds, and daily). "separate" never imports. Saying "import from Hermes" counts as a yes (once).
- Imported: their user profile and long-term notes (Hermes USER.md and MEMORY.md, OpenClaw USER.md and
  MEMORY.md) into Nova's memory sections, each entry tagged "[Hermes] ..." or "[OpenClaw] ...", never twice
  (a ledger in Nova/agents/state.json; an entry the user removes in Nova is never brought back), and their own
  skills (not the ones they ship with) into Nova's skill list.
- Writing into their files is opt-in only: agents.share "both" (default "import", read-only) and that agent on
  keep_updated. See novakit/integrations/agents_sync.py, where the import, the export and their rules are;
  novakit/integrations/agents_files.py knows the files of each agent and never opens their secrets.

ask(agent, task): hands a long job to Hermes (hermes chat --query-file - -Q, where risky commands are denied
because nobody can approve them) or OpenClaw (openclaw agent --message-file - --json). Only when the user asks.
The answer is saved under Nova/agents/results/ and a short version is spoken.
"""
from __future__ import annotations

import atexit
import os
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable
from novakit.core import paths
from novakit import settings as settings_mod
from novakit.brain.memory import memory as memory_mod
from novakit.brain.memory import skills as skills_mod
from novakit.core import user as user_profile
from novakit.core.store import now_iso
from novakit.settings import agents as agents_settings
from novakit.integrations import agents_files, delegate_agents, delegate_run
from novakit.integrations.agents_files import LABELS, Agent, strip_tag, tag_of
from novakit.integrations.agents_sync import SyncMixin, classify


class Bridge(SyncMixin):
    """One per running Nova (attach): finds the other agents, imports what the user said yes to, hands them jobs."""

    def __init__(self, memory, skills, settings, hearing_path: Path | None = None, data_dir: Path | None = None,
                 home: Path | None = None, env: dict | None = None, log: Callable[[str], None] | None = None,
                 runner: Callable | None = None):
        self.memory, self.skills, self.settings = memory, skills, settings
        self.data = Path(data_dir) if data_dir else paths.DATA
        self.dir = self.data / "agents"
        self.state_path = self.dir / "state.json"
        self.hearing_path = Path(hearing_path) if hearing_path else self.data / "hearing.json"
        self.home = Path(home) if home else Path.home()
        self.env = dict(os.environ if env is None else env)
        self.log = log or (lambda m: None)
        self.runner = runner or self._run_cli
        atexit.register(self.cancel)        # a job does not outlive Nova
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = None
        self._sig = None
        self._agents: dict[str, Agent] = {}
        self._detected_at = 0.0
        self.jobs: dict[str, dict] = {}
        self.sort = None                    # note -> section, by the model on this Mac (runtime.py sets it)
        self.last = {"at": "", "reason": "", "imported": 0, "exported": 0, "skills": 0, "skipped": [], "error": ""}
        self.state = self._load()

    def cfg(self) -> dict:
        try:
            return dict((self.settings.get() or {}).get("agents") or {})
        except Exception:
            return {}

    # ---- detection ---------------------------------------------------------------------------------------
    def detect(self, force: bool = False) -> dict[str, Agent]:
        cfg = self.cfg()
        if force or not self._detected_at or time.time() - self._detected_at > 86400:
            found: dict[str, Agent] = {}
            h = cfg.get("hermes") or {}
            if h.get("enabled", True):
                a = agents_files.find_hermes(self.home, self.env, str(h.get("home") or ""))
                if a:
                    found["hermes"] = a
            o = cfg.get("openclaw") or {}
            if o.get("enabled", True):
                a = agents_files.find_openclaw(self.home, self.env, str(o.get("home") or ""))
                if a:
                    found["openclaw"] = a
            self._agents, self._detected_at = found, time.time()
            for n, a in found.items():
                a.lock_dir = self.dir / "locks"
                rec = self.state["agents"].setdefault(n, {"first_seen": now_iso()})
                rec["root"], rec["workspace"], rec["seen"] = str(a.root), str(a.workspace), now_iso()
        return dict(self._agents)

    def mode(self, name: str, cfg: dict | None = None) -> str:
        """The user's answer for this agent: ask (not asked yet), keep_updated, once or separate."""
        cfg = self.cfg() if cfg is None else cfg
        return str((cfg.get(name) or {}).get("mode") or "ask")

    # ---- voice ---------------------------------------------------------------------------------------------
    def counts(self, name: str) -> dict:
        c = {"user": 0, "people": 0, "projects": 0, "gone": 0}
        for rec in self.state["imported"].values():
            if rec.get("agent") != name:
                continue
            if rec.get("state") == "active":
                c[rec.get("section") or "user"] = c.get(rec.get("section") or "user", 0) + 1
            elif rec.get("state") in ("gone", "superseded", "dismissed"):
                c["gone"] += 1
        c["shared"] = sum(1 for r in (self.state["exported"].get(name) or {}).values()
                          if r.get("state") == "active" and r.get("written"))
        c["skills"] = sum(1 for k, r in self.state["skills"].items() if k.startswith(name + ":")
                          and r.get("state") == "imported")
        return c

    def status_text(self, which: str = "") -> str:
        cfg = self.cfg()
        agents = self.detect()
        names = [n for n in ("hermes", "openclaw") if not which or n == which]
        parts = []
        for n in names:
            if n not in agents:
                on = (cfg.get(n) or {}).get("enabled", True)
                parts.append(f"I don't see {LABELS[n]} on this Mac." if on else f"{LABELS[n]} is turned off in my settings.")
                continue
            mode = self.mode(n, cfg)
            if mode == "ask":
                parts.append(f"{LABELS[n]} is on this Mac, but you haven't told me yet whether to import what it "
                             f"knows. Say \"import from {LABELS[n]}\" if you want that.")
                continue
            if mode == "separate":
                parts.append(f"You chose to keep {LABELS[n]} separate, so I haven't imported anything from it.")
                continue
            c = self.counts(n)
            about = []
            if c["user"]:
                about.append(f"{c['user']} about you")
            if c["people"]:
                about.append(f"{c['people']} about people you know")
            if c["projects"]:
                about.append(f"{c['projects']} about your projects")
            line = (f"From {LABELS[n]} I have " + (", ".join(about) if about else "no notes yet")
                    + (f", and {c['skills']} skill{'s' if c['skills'] != 1 else ''}" if c["skills"] else "") + ".")
            line += (" I keep reading what it learns." if mode == "keep_updated" else " I imported it once.")
            if str(cfg.get("share") or "import") == "both" and mode == "keep_updated":
                line += f" I've also written {c['shared']} of my notes into its memory."
            parts.append(line)
        if self.last.get("at") and self.last.get("agents"):
            parts.append(f"Last checked at {self.last['at'][11:16]}.")
        return " ".join(parts) or "No other agents are set up."

    def sync_text(self, which: str = "") -> str:
        """The user asked out loud ("sync with Hermes", "import from Hermes"): that is their yes for an agent not asked
        yet (imported once, they can pick keep updated later). An agent they keep separate stays separate."""
        cfg = self.cfg()
        agents = self.detect(force=True)
        names = [n for n in agents if not which or n == which]
        if not names:
            return f"I don't see {LABELS.get(which, 'Hermes or OpenClaw')} on this Mac."
        if str(cfg.get("share") or "import") == "off":
            return "Importing from your other agents is off in my settings."
        out = []
        for n in names:
            mode = self.mode(n, cfg)
            if mode == "separate":
                out.append(f"You chose to keep {LABELS[n]} separate. Change agents.{n}.mode if you want me to import.")
                continue
            if mode == "ask":
                self.settings.update({f"agents.{n}.mode": "once"}, source="voice")
            r = self.sync("asked", only=n, consent=True)
            bits = [f"{r['imported']} new note{'s' if r['imported'] != 1 else ''}"]
            if r["skills"]:
                bits.append(f"{r['skills']} skill{'s' if r['skills'] != 1 else ''}")
            if r["exported"]:
                bits.append(f"{r['exported']} of mine shared back")
            out.append(f"Imported from {LABELS[n]}: " + ", ".join(bits) + ".")
        return " ".join(out)

    # ---- onboarding ------------------------------------------------------------------------------------------
    OPTIONS = [
        {"id": "keep_updated", "label": "Import and keep updated",
         "detail": "Nova imports what it knows now and keeps reading what it learns later. Read-only."},
        {"id": "once", "label": "Import once", "detail": "Nova imports what it knows now, one time. Read-only."},
        {"id": "separate", "label": "Keep separate", "detail": "Nova imports nothing from it."},
    ]

    def describe(self) -> list[dict]:
        """Read-only: every agent found, what importing it would bring in (counts only), and the user's choice so far."""
        cfg = self.cfg()
        mode_notes = str(cfg.get("import_notes") or "classify")
        kinds = list(cfg.get("share_kinds") or ["user", "people", "projects"])
        out = []
        for n, a in sorted(self.detect(force=True).items()):
            counts = {"user": 0, "people": 0, "projects": 0, "kept_there": 0}
            for store in a.stores:
                for e in a.read(store) or []:
                    if tag_of(e) and tag_of(e) != n:
                        continue
                    sec = classify(store, strip_tag(e), mode_notes, self.sort)
                    counts[sec if sec in kinds else "kept_there"] += 1
            sk = a.skill_files()
            skills_mode = str(cfg.get("import_skills") or "own")
            counts["skills"] = 0 if skills_mode == "off" else sum(1 for _, _, own in sk if own or skills_mode == "all")
            counts["skills_total"] = len(sk)
            imported = sum(1 for r in self.state["imported"].values() if r.get("agent") == n and r.get("state") == "active")
            out.append({"agent": n, "label": a.label, "path": str(a.root), "workspace": str(a.workspace),
                        "mode": self.mode(n, cfg), "counts": counts, "already_imported": imported,
                        "can_ask": bool(a.cli()), **a.extra_status(),
                        "question": f"{a.label} found on this Mac. Import what it knows about you?",
                        "options": [dict(o) for o in self.OPTIONS]})
        return out

    def import_now(self, agent: str, mode: str, source: str = "onboarding") -> dict:
        """The user's answer for one agent: keep_updated or once imports now (read-only), separate imports nothing.
        The answer is saved as agents.<agent>.mode."""
        name = str(agent or "").strip().lower()
        res = {"agent": name, "mode": mode, "ok": False, "imported": 0, "skills": 0, "by_section": {},
               "skipped": [], "message": ""}
        if name not in ("hermes", "openclaw"):
            res["message"] = f"Unknown agent '{agent}'. Use hermes or openclaw."
            return res
        clean, err = agents_settings.validate(f"agents.{name}.mode", mode)
        if err or clean == "ask":
            res["message"] = err or "Pick keep_updated, once or separate."
            return res
        res["mode"] = clean
        self.settings.update({f"agents.{name}.mode": clean}, source=source)
        label = LABELS[name]
        if clean == "separate":
            res.update(ok=True, message=f"Kept separate. Nova will not import anything from {label}.")
            return res
        if name not in self.detect(force=True):
            res["message"] = f"{label} is not on this Mac."
            return res
        if str(self.cfg().get("share") or "import") == "off":
            self.settings.update({"agents.share": "import"}, source=source)   # their yes turns import back on
        r = self.sync(source, only=name, consent=True)
        res.update(ok=not r.get("error"), imported=r["imported"], skills=r["skills"],
                   by_section=dict(r.get("by_section") or {}), skipped=list(r["skipped"]))
        parts = [f"{v} about {'you' if k == 'user' else ('people you know' if k == 'people' else 'your projects')}"
                 for k, v in res["by_section"].items() if v]
        what = ", ".join(parts) if parts else "no new notes"
        sk = f" and {r['skills']} skill{'s' if r['skills'] != 1 else ''}" if r["skills"] else ""
        tail = " Nova will keep reading what it learns." if clean == "keep_updated" else ""
        res["message"] = f"Imported from {label}: {what}{sk}.{tail}"
        if r.get("error"):
            res["message"] = f"Import from {label} stopped: {r['error']}"
        return res

    # ---- hand-off ------------------------------------------------------------------------------------------
    def _run_cli(self, cmd: list[str], job: dict, input: str, timeout: float, cwd: str, env: dict, stop: Callable[[], bool]):
        """The agent's command in its own process group, ended by a stop, the time limit or Nova quitting."""
        p = job["proc"] = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                           cwd=cwd, env=env, start_new_session=True)
        out, err, why = delegate_run.talk(p, input, timeout, stop)
        if why == "timeout":
            raise subprocess.TimeoutExpired(cmd, timeout)
        return subprocess.CompletedProcess(cmd, p.returncode, out, err)

    def cancel(self, which: str = "") -> list[str]:
        """Stop every running job, or only the one with this id. The names of the agents that were stopped."""
        jobs = [j for j in list(self.jobs.values()) if j.get("running") and (not which or j["id"] == which)]
        for j in jobs:
            j["stop"].set()
            if j.get("proc") is not None:
                delegate_run.kill(j["proc"])
        return [LABELS[j["agent"]] for j in jobs]

    def ask(self, agent: str, task: str, on_done: Callable[[dict], None] | None = None, wait: bool = False,
            should_stop: Callable[[], bool] | None = None) -> str:
        cfg = self.cfg()
        ask_cfg = dict(cfg.get("ask") or {})
        if not ask_cfg.get("enabled", True):
            return "Handing jobs to other agents is off in my settings (agents.ask.enabled)."
        name = (agent or "hermes").strip().lower().replace(" ", "")
        name = {"claw": "openclaw", "openclaw": "openclaw", "hermes": "hermes", "": "hermes"}.get(name, name)
        a = self.detect().get(name)
        if not a:
            return f"I don't see {LABELS.get(name, agent)} on this Mac."
        cli = a.cli()
        if not cli:
            return f"{a.label} is here but its command line tool is not installed."
        task = (task or "").strip()
        if not task:
            return "What should it do? I need the task in words."
        running = [j for j in self.jobs.values() if j.get("running")]
        if len(running) >= 2:
            return "Two jobs are already running with your other agents. Let one finish first."
        seconds = int(float(ask_cfg.get("max_minutes") or 20) * 60)
        if name == "openclaw":
            ask_cfg["agent_id"] = (cfg.get("openclaw") or {}).get("agent_id") or "main"
        cmd = a.ask_command(cli, ask_cfg, seconds)
        jid = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + name
        job = {"id": jid, "agent": name, "task": task, "started": now_iso(), "running": True, "stop": threading.Event()}
        self.jobs[jid] = job

        def stopped() -> bool:
            if should_stop is not None and should_stop():
                job["stop"].set()
            return job["stop"].is_set()

        def run():
            try:
                p = self.runner(cmd, job=job, input=task, timeout=seconds + 60, stop=stopped,
                                cwd=str(self.home), env=delegate_agents.child_env(name, cli, self.env, self.home))
                answer, sid = a.parse_answer(p.stdout or "", p.stderr or "")
                ok = p.returncode == 0 and bool(answer)
                if job["stop"].is_set():
                    answer, ok = f"{a.label} was stopped.", False
                elif not ok and not answer:
                    answer = f"{a.label} stopped without an answer (exit code {p.returncode})."
            except subprocess.TimeoutExpired:
                answer, sid, ok = f"{a.label} ran out of time after {seconds // 60} minutes.", "", False
            except Exception as e:
                answer, sid, ok = f"Could not run {a.label}: {type(e).__name__}.", "", False
            path = self._save_result(job, answer, sid, ok)
            job.update({"running": False, "ok": ok, "answer": answer, "session": sid, "path": path,
                        "short": agents_files.first_sentences(answer, 280), "finished": now_iso()})
            if on_done and not job["stop"].is_set():        # who said stop does not need to hear it stopped
                try:
                    on_done(job)
                except Exception:
                    pass

        if wait:
            run()
            return job["short"]
        threading.Thread(target=run, name=f"ask-{name}", daemon=True).start()
        return (f"Started. {a.label} is working on it (up to {seconds // 60} minutes); I'll tell you when it's done. "
                f"Job {jid}.")

    def _save_result(self, job: dict, answer: str, sid: str, ok: bool) -> str:
        d = self.dir / "results"
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"{job['id']}.md"
        text = (f"# {LABELS[job['agent']]} job {job['id']}\n\nStarted: {job['started']}\nFinished: {now_iso()}\n"
                f"Result: {'done' if ok else 'failed'}\n" + (f"{LABELS[job['agent']]} session: {sid}\n" if sid else "")
                + f"\n## Task\n\n{job['task']}\n\n## Answer\n\n{answer}\n")
        agents_files.atomic_write(p, text, 0o600)
        return str(p)

    def results(self, n: int = 5) -> str:
        d = self.dir / "results"
        files = sorted(d.glob("*.md"))[-n:] if d.is_dir() else []
        if not files:
            return "No jobs from other agents yet."
        out = []
        for f in reversed(files):
            t = f.read_text(encoding="utf-8")
            ans = t.split("## Answer", 1)[-1].strip()
            out.append(f"- {f.stem}: {agents_files.first_sentences(ans, 300)} (full answer: {f})")
        return "Recent jobs:\n" + "\n".join(out)


# ---- the tool and the instant phrases ------------------------------------------------------------------------
AGENTS_TOOL = {
    "name": "agents",
    "description": (
        "The user's other personal agents, Hermes and OpenClaw. Entries tagged [Hermes] or [OpenClaw] in your memory "
        "were imported from them (read-only). action status: what you have from them. import: bring in what one "
        "knows, only when the user asks (mode once, keep_updated to keep reading what it learns, or separate). "
        "sync: re-read them now, only when they ask. ask: hand a long job (research, a long draft) to agent with "
        "the full task in words; it runs in the background and you get the answer later; only when the user asks "
        "for it in this turn. results: the last answers they gave."),
    "strict": False,
    "eager_input_streaming": True,
    "input_schema": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["status", "import", "sync", "ask", "results"]},
            "agent": {"type": "string", "enum": ["", "hermes", "openclaw"],
                      "description": "Which agent; empty means both for status and sync, Hermes for ask."},
            "mode": {"type": "string", "enum": ["", "once", "keep_updated", "separate"],
                     "description": "For import: their choice. Else empty."},
            "task": {"type": "string", "description": "For ask: the complete job in words. Else empty."},
        },
        "required": ["action"],
        "additionalProperties": False,
    },
}


def run_tool(brain, inp: dict) -> str:
    b = getattr(brain, "agents", None)
    if b is None:
        return "The bridge to other agents is not running."
    inp = inp or {}
    action = str(inp.get("action") or "status")
    agent = str(inp.get("agent") or "")
    if action == "status":
        return b.status_text(agent)
    if action == "results":
        return b.results()
    if action in ("import", "sync", "ask") and not getattr(brain, "turn_from_user", False):
        return f"Refused: {action} only when {user_profile.name()} asks for it in this turn."
    if action == "import":
        return b.import_now(agent or "hermes", str(inp.get("mode") or "once"), source="voice")["message"]
    if action == "sync":
        return b.sync_text(agent)
    if action == "ask":
        nova = getattr(brain, "nova", None)

        def done(job):
            spoken = f"{LABELS[job['agent']]} finished. {job['short']}"
            body = f"{job['short']} Full answer saved at {job['path']}."
            try:
                brain.archive("event", f"[{LABELS[job['agent']]} job {job['id']}] {job['answer'][:4000]}",
                              {"agent_job": job["id"], "path": job["path"]})
            except Exception:
                pass
            if nova is not None and hasattr(nova, "deliver"):
                nova.deliver({"id": f"agent-{job['id']}", "title": f"{LABELS[job['agent']]} finished",
                              "body": body, "spoken": spoken, "suggested_channel": "speak"})
        return b.ask(agent or "hermes", str(inp.get("task") or ""), on_done=done,
                     should_stop=delegate_run.should_stop_for(nova))
    return f"Unknown action '{action}'."


# ---- the API for the onboarding screen and the Nova window ------------------------------------------------------
_ACTIVE: Bridge | None = None          # the running Nova's bridge (set by attach); else a fresh one per call


def _bridge(bridge: Bridge | None = None) -> Bridge:
    if bridge is not None:
        return bridge
    if _ACTIVE is not None:
        return _ACTIVE
    return Bridge(memory_mod.Memory(), skills_mod.Skills(), settings_mod.Settings())


def detect(bridge: Bridge | None = None) -> list[dict]:
    """Read-only. One dict per agent found on this Mac:
    {"agent": "hermes" | "openclaw", "label": "Hermes", "path": str, "workspace": str,
     "mode": "ask" | "keep_updated" | "once" | "separate",
     "counts": {"user": int, "people": int, "projects": int, "kept_there": int, "skills": int, "skills_total": int},
     "already_imported": int, "can_ask": bool, "sessions": int (Hermes only, when known),
     "question": "Hermes found on this Mac. Import what it knows about you?",
     "options": [{"id": "keep_updated", "label": "Import and keep updated", "detail": str},
                 {"id": "once", "label": "Import once", "detail": str},
                 {"id": "separate", "label": "Keep separate", "detail": str}]}
    Never raises: [] when nothing is found or something fails."""
    try:
        return _bridge(bridge).describe()
    except Exception:
        return []


def pending(bridge: Bridge | None = None) -> list[dict]:
    """detect(), only the agents the user has not answered for yet (mode "ask"): what onboarding should ask."""
    return [d for d in detect(bridge) if d.get("mode") == "ask"]


def import_now(agent: str, mode: str, bridge: Bridge | None = None) -> dict:
    """The user's answer for one agent. mode: "keep_updated" | "once" | "separate". Saves agents.<agent>.mode, and for
    keep_updated and once imports right away (read-only for the agent's files). Returns
    {"agent": str, "mode": str, "ok": bool, "imported": int, "skills": int,
     "by_section": {"user": int, "people": int, "projects": int}, "skipped": [str], "message": str}
    where message is one plain sentence to show or speak. Never raises."""
    try:
        return _bridge(bridge).import_now(agent, mode)
    except Exception as e:
        return {"agent": agent, "mode": mode, "ok": False, "imported": 0, "skills": 0, "by_section": {},
                "skipped": [], "message": f"Import failed: {type(e).__name__}."}


def attach(nova, log: Callable[[str], None] | None = None) -> Bridge | None:
    """Starts the bridge for a running Nova. Never raises: Nova works without it."""
    global _ACTIVE
    try:
        brain = nova.brain
        b = Bridge(brain.memory, brain.skills, brain.settings, log=log)
        brain.agents = b
        _ACTIVE = b
        b.start()
        return b
    except Exception as e:
        if log:
            log(f"(agents bridge unavailable: {type(e).__name__})")
        return None
