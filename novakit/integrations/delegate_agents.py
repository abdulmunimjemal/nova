"""Which coding agents are on this Mac (Claude Code, Codex), the exact command line of a run, its environment, and
reading what the agent printed.

Detection (cached, rechecked at most once an hour): each CLI is found with the doctor's safe finder
(novakit/setup/doctor.py find_cli: trusted folders only, never the working folder) and asked its own status
command (claude auth status, codex login status) with a trimmed environment; only the category is kept. Its
--help is read once so Nova uses only flags that this version has.

Command lines (the question always goes on stdin, never on the command line; optional flags are added only when
that version's --help lists them; never --dangerously-skip-permissions, bypassPermissions or
--dangerously-bypass-approvals-and-sandbox):
- Claude Code answer: claude -p --output-format json --allowedTools Read,Glob,Grep,WebSearch --disallowedTools
  Edit,Write,NotebookEdit,Bash [--permission-prompts none] [--strict-mcp-config]. Nobody answers permission
  prompts, so anything that would ask is refused, and the user's MCP servers are not loaded.
- Claude Code answer with agents.delegate_can_edit: --permission-mode acceptEdits --allowedTools
  Read,Glob,Grep,WebSearch,Edit,Write --disallowedTools Bash, in the folder the user named or the project the front
  app shows (VS Code and its forks, a terminal); never the home folder or a system folder.
- Claude Code build: --permission-mode acceptEdits --allowedTools Read,Glob,Grep,WebSearch,WebFetch,Edit,Write,
  NotebookEdit,Bash [--permission-prompts none] [--strict-mcp-config], in the job's work folder.
- Claude Code review: --allowedTools Read,Glob,Grep --disallowedTools Edit,Write,NotebookEdit,Bash,WebSearch,
  WebFetch [--permission-prompts none] [--strict-mcp-config], in the same folder.
- Codex answer and review: codex exec --sandbox read-only [--skip-git-repo-check] [--color never] [--cd <folder>]
  [--output-last-message <tmp file>] -. Codex answer with agents.delegate_can_edit: the same with --sandbox
  workspace-write. Codex build: workspace-write with network on (-c sandbox_workspace_write.network_access=true,
  when its exec --help lists --config) plus --search when it lists that.
- An action in the user's services: see novakit/integrations/delegate_services.py.
- The question leaves the Mac through that agent, to its own provider (Anthropic, OpenAI) under the user's own
  account. The child gets a trimmed environment: the doctor's basics plus only that agent's own variables.
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from novakit.safety import redact
from novakit.setup import doctor
from novakit.integrations import agents_files, mcp_find
from novakit.integrations import service_accounts
from novakit.integrations.service_accounts import HOME_ENV

LABELS = {"claude": "Claude Code", "codex": "Codex", "hermes": "Hermes", "openclaw": "OpenClaw"}
CODERS = ("claude", "codex")                    # run here, read-only by default; auto picks among these
BRIDGED = ("hermes", "openclaw")                # their jobs go through the agents bridge
DETECT_TTL = 3600.0                             # recheck what is installed at most once an hour
READ_TOOLS = ("Read", "Glob", "Grep", "WebSearch")
EDIT_TOOLS = ("Edit", "Write")
DENY_READ_ONLY = ("Edit", "Write", "NotebookEdit", "Bash")
BUILD_TOOLS = ("Read", "Glob", "Grep", "WebSearch", "WebFetch", "Edit", "Write", "NotebookEdit", "Bash")
REVIEW_TOOLS = ("Read", "Glob", "Grep")
DENY_REVIEW = ("Edit", "Write", "NotebookEdit", "Bash", "WebSearch", "WebFetch")
MAX_OUT = 400_000                               # characters kept from an answer
_ENV_FAMILY = {"claude": ("ANTHROPIC_", "CLAUDE_"), "codex": ("OPENAI_", "CODEX_"), "hermes": ("HERMES_",), "openclaw": ("OPENCLAW_",)}


def child_env(agent_id: str, exe: str, env: dict, home: Path) -> dict:
    """The environment of another agent's run: the doctor's trimmed one, the user's PATH after it (their tools), and only this
    agent's own variables (ANTHROPIC_*/CLAUDE_* for Claude Code, OPENAI_*/CODEX_* for Codex), less the one that names an account's
    folder: a Nova started in a terminal of another account would ask that one (service_accounts.env_for sets it). Nothing else
    leaks."""
    out = doctor.child_env(exe, env, home)
    extra = [d for d in env.get("PATH", "").split(os.pathsep) if d and os.path.isabs(d)]
    out["PATH"] = os.pathsep.join(dict.fromkeys(out["PATH"].split(os.pathsep) + extra))
    out.update({k: v for k, v in env.items() if k.startswith(_ENV_FAMILY.get(agent_id, ())) and k not in HOME_ENV.values()})
    out.update(NO_COLOR="1", TERM="dumb")
    return out


def norm_agent(name: str) -> str:
    """An agent id from a tool call or the settings (claude, codex, hermes, openclaw), or "" for auto."""
    s = str(name or "").strip().lower()
    return "" if s == "auto" else s


def _claude_command(agent: dict, kind: str, servers: tuple[str, ...] = (), others: tuple[str, ...] = (),
                    allow: tuple[str, ...] | None = None, deny: tuple[str, ...] = ()) -> list[str]:
    """Claude Code for a kind of run, or with servers for an action: the tools of those MCP servers (with allow: only the
    tools in it) besides reading, the other listed servers and deny denied, and the user's MCP config loaded."""
    flags = agent.get("flags") or set()
    cmd = [agent["exe"], "-p", "--output-format", "json"]
    if servers:
        allowed = list(READ_TOOLS) + (list(allow) if allow is not None else [mcp_find.tool_prefix(s) + "*" for s in servers])
        denied = list(DENY_READ_ONLY) + list(deny) + [x for o in others if o not in servers
                                                       for x in (mcp_find.tool_prefix(o)[:-2], mcp_find.tool_prefix(o) + "*")]
        cmd += ["--allowedTools", ",".join(allowed), "--disallowedTools", ",".join(denied)]
    elif kind == "build":
        cmd += ["--permission-mode", "acceptEdits", "--allowedTools", ",".join(BUILD_TOOLS)]
    elif kind == "edit":
        cmd += ["--permission-mode", "acceptEdits", "--allowedTools", ",".join(READ_TOOLS + EDIT_TOOLS),
                "--disallowedTools", "Bash"]
    elif kind == "review":
        cmd += ["--allowedTools", ",".join(REVIEW_TOOLS), "--disallowedTools", ",".join(DENY_REVIEW)]
    else:
        cmd += ["--allowedTools", ",".join(READ_TOOLS), "--disallowedTools", ",".join(DENY_READ_ONLY)]
    if "--permission-prompts" in flags:
        cmd += ["--permission-prompts", "none"]       # anything that would ask is refused
    if "--strict-mcp-config" in flags and not servers:
        cmd += ["--strict-mcp-config"]                # none of the user's MCP servers (they can send)
    return cmd


def _codex_command(agent: dict, kind: str, folder: str, out_file: str, model: str) -> list[str]:
    flags = agent.get("flags") or set()
    write = kind in ("edit", "build")
    cmd = [agent["exe"], "exec", "--sandbox", "workspace-write" if write else "read-only"]
    if kind == "build" and "--search" in flags:
        cmd += ["--search"]                           # live web search, when this version has it
    if kind == "build" and "--config" in flags:
        # A build installs and runs what it needs (it may run the code it writes), as Claude Code
        # builds can: network inside the sandbox, still only writing in its own work folder.
        cmd += ["-c", "sandbox_workspace_write.network_access=true"]
    if "--skip-git-repo-check" in flags:
        cmd += ["--skip-git-repo-check"]
    if "--color" in flags:
        cmd += ["--color", "never"]
    if "--cd" in flags:
        cmd += ["--cd", folder]
    if out_file and "--output-last-message" in flags:
        cmd += ["--output-last-message", out_file]
    if model:
        cmd += ["--model", model]
    return cmd + ["-"]                                # the question comes on stdin


def read_answer(agent_id: str, out: str, err: str, code, out_file: str) -> tuple[str, str]:
    """(answer, error words: "it ..." so they read after "Codex could not finish:")."""
    text = ""
    if agent_id == "claude":
        whole, data = (out or "").strip(), None
        for chunk in (whole, (whole.splitlines() or [""])[-1]):     # all of it, or only its last line
            try:
                data = json.loads(chunk)
                break
            except ValueError:
                continue
        if isinstance(data, dict):
            text = str(data.get("result") or "").strip()
            if data.get("is_error") or data.get("subtype", "success") != "success":
                return text, f"it stopped: {text[:200] or data.get('subtype') or 'an error'}"
            return text, "" if text else "it gave no answer"
    elif out_file:
        try:
            text = Path(out_file).read_text(encoding="utf-8", errors="replace").strip()[:MAX_OUT]
        except OSError:
            text = ""
    text = text or (out or "").strip()
    if code == 0 and text:
        return text, ""
    return text, _why_it_failed(code, err)


def _why_it_failed(code, err: str) -> str:
    """Words for a run without an answer: the agent's own error message when it printed one (Codex:
    'ERROR: {"error": {"message": ...}}'), else its last line of error output."""
    lines = [ln.strip() for ln in (err or "").splitlines() if ln.strip()]
    for line in reversed(lines):
        m = re.match(r"(?i)^error\s*:\s*(.+)$", line)
        if not m:
            continue
        msg = m.group(1).strip()
        try:
            data = json.loads(msg)
            msg = str(((data.get("error") or {}) if isinstance(data.get("error"), dict) else data).get("message")
                      or msg)
        except (ValueError, AttributeError):
            pass
        return "it stopped: " + redact.redact_provider_text(msg)[:220].rstrip(".")
    last = f": {redact.redact_provider_text(lines[-1])[:220].rstrip('.')}" if lines else ""
    return f"it stopped without an answer (exit code {code}){last}"


class AgentsMixin:
    """Delegator: the coding agents on this Mac and how each is run."""

    def detect(self, force: bool = False) -> dict[str, dict]:
        """{id: {"id", "label", "exe", "state" (ready | signed_out | unknown; found for Hermes and OpenClaw),
        "flags", "account"}} for claude and codex found here, plus hermes and openclaw when the agents bridge sees them.
        A program with several accounts (service_accounts.accounts: CLAUDE_CONFIG_DIR, CODEX_HOME) is ready when any of
        them is signed in, and "account" is the first one that is: its jobs run there. Cached for an hour."""
        with self._lock:
            if self._found is not None and not force and self.clock() - self._found_at < DETECT_TTL:
                return self._found
        rows = {c[0]: c for c in doctor.AGENT_CLIS if c[0] in CODERS}
        found: dict[str, dict] = {}

        def check(cid):
            _id, binary, args, _acct, _route, classify = rows[cid]
            exe = self.finder(binary, self.env, self.home)
            if not exe:
                return
            env = doctor.child_env(exe, self.env, self.home)
            accts = service_accounts.accounts(cid, self.home)
            states: list[str] = ["unknown"] * len(accts)         # no answer in time is not signed out

            def status(i):
                r = self.status_run([exe, *args], service_accounts.env_for(accts[i], env), str(self.home), doctor.AGENT_TIMEOUT)
                cat = doctor.TIMED_OUT if r is None else classify(*r)
                states[i] = {doctor.SIGNED_IN: "ready", doctor.API_KEY_ONLY: "ready",
                             doctor.SIGNED_OUT: "signed_out"}.get(cat, "unknown")
            each = [threading.Thread(target=status, args=(i,), daemon=True) for i in range(len(accts))]
            for t in each:
                t.start()
            for t in each:
                t.join(doctor.AGENT_TIMEOUT + 2)
            best = next((i for st in ("ready", "unknown") for i, s in enumerate(states) if s == st), None)
            state = states[best] if best is not None else "signed_out"
            h = self.status_run([exe, *(("exec", "--help") if cid == "codex" else ("--help",))], env,
                                str(self.home), doctor.AGENT_TIMEOUT)
            found[cid] = {"id": cid, "label": LABELS[cid], "exe": exe, "state": state,
                          "account": accts[best] if best is not None and accts[best]["dir"] else None,
                          "accounts": {a["name"]: st for a, st in zip(accts, states)},
                          "flags": set(re.findall(r"(?<![\w-])(--[a-z][a-z0-9-]+)", h[1] or "")) if h else set()}
        threads = [threading.Thread(target=check, args=(c,), daemon=True) for c in rows]
        for t in threads:
            t.start()
        for t in threads:
            t.join(2 * doctor.AGENT_TIMEOUT + 3)
        found.update(self._bridged())
        found = {k: found[k] for k in (*CODERS, *BRIDGED) if k in found}
        with self._lock:
            self._found, self._found_at = found, self.clock()
        self.log("  (agents to ask: " + (", ".join(f"{v['label']} {v['state']}" + (f" ({', '.join(f'{n} {st}' for n, st in v['accounts'].items())})" if len(v.get("accounts") or {}) > 1 else "")
                                         for v in found.values()) or "none")
                 + ")")
        return found

    def _bridged(self) -> dict[str, dict]:
        """Hermes and OpenClaw when they are here with their command line tool (their jobs go through the agents bridge)."""
        agents = agents_files.find_all(self.home, self.env, (self.settings.get() or {}).get("agents") or {})
        return {n: {"id": n, "label": LABELS[n], "exe": exe, "state": "found", "flags": set()}
                for n, a in agents.items() if (exe := a.cli())}

    def choose(self, want: str = "") -> tuple[dict | None, str]:
        """(the agent to ask, "") or (None, why not, in words for the model)."""
        found = self.detect()
        want = norm_agent(want)
        usable = {k: v for k, v in found.items() if v["state"] != "signed_out"}
        if want:
            if want not in LABELS:
                return None, f"I don't know an agent called {want}. I can ask Claude Code or Codex."
            if want not in found:
                return None, f"{LABELS[want]} is not installed on this Mac. " + self.installed_words(found)
            if want not in usable:
                return None, (f"{LABELS[want]} is installed but not signed in. The user can sign in by running "
                              f"{'claude' if want == 'claude' else 'codex login'} in a terminal.")
            return found[want], ""
        prefer = self.cfg()["prefer"]
        order = ([prefer] if prefer in CODERS else []) + [c for c in CODERS if c != prefer]
        for state in ("ready", "unknown"):
            for c in order:
                if c in usable and usable[c]["state"] == state:
                    return usable[c], ""
        return None, self.no_agent_words(found)

    def installed_words(self, found: dict | None = None) -> str:
        found = self.detect() if found is None else found
        if not found:
            return "No coding agent (Claude Code or Codex) is installed here."
        return "Installed here: " + ", ".join(
            f"{v['label']}" + (" (not signed in)" if v["state"] == "signed_out" else "") for v in found.values()) + "."

    def no_agent_words(self, found: dict) -> str:
        coders = [v for k, v in found.items() if k in CODERS]
        if coders:
            why = (f"{' and '.join(v['label'] for v in coders)} {'is' if len(coders) == 1 else 'are'} installed but "
                   "not signed in, so I cannot hand this over.")
        else:
            why = "Neither Claude Code nor Codex is installed on this Mac, so there is no coding agent to ask."
        other = [v["label"] for k, v in found.items() if k in BRIDGED]
        tail = (f" {' and '.join(other)} {'is' if len(other) == 1 else 'are'} here: ask with agent "
                f"{'hermes' if 'Hermes' in other else 'openclaw'} only if the user wants that.") if other else ""
        return (why + tail + " Tell the user in one short sentence, then do it another way: web search for a "
                "question, or do it on screen with your own tools.")

    # ---- the command line -----------------------------------------------------------------------------------
    def command(self, agent: dict, folder: str, can_edit: bool = False, out_file: str = "",
                servers: tuple[str, ...] = (), others: tuple[str, ...] = (), kind: str = "", model: str = "",
                allow: tuple[str, ...] | None = None, deny: tuple[str, ...] = ()) -> list[str]:
        """The exact argv. The question goes on stdin, never on the command line (other users can read argv).
        kind: answer (read-only), edit (an answer that may change files), build (make files and run commands) or
        review (read-only, no web); empty means edit or answer from can_edit. With servers (an action, Claude Code
        only): the user's MCP config is loaded, only those servers' tools are allowed besides reading (with allow: only
        the tools in it), and the other listed servers (and deny) are denied."""
        kind = kind or ("edit" if can_edit else "answer")
        if servers:
            if agent["id"] != "claude":
                raise ValueError("actions in MCP services run only through Claude Code")
            cmd = _claude_command(agent, kind, servers, others, allow, deny)
        elif agent["id"] == "claude":
            cmd = _claude_command(agent, kind)
        elif agent["id"] == "codex":
            return _codex_command(agent, kind, folder, out_file, model)
        else:
            raise ValueError(f"{agent['id']} runs through the agents bridge")
        return cmd + (["--model", model] if model else [])

    def child_env(self, agent: dict) -> dict:
        return child_env(agent["id"], agent["exe"], self.env, self.home)
