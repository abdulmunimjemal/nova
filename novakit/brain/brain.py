"""The brain: the system prompt with memory and skills, sessions and the learning loop, warm-up, compaction and
the streamed model request. Tools, hands and the safety glue are mixins (brain/tools.py, hands/acting.py,
brain/safety_glue.py, hands/screen_run.py). ACK and SEARCH are the markers the stream yields for a tool call and
a web search."""

import contextlib
import queue
import re
import threading
import time
from novakit.brain.keyring import KeyRing, account_problem
from novakit.core.store import Store
from novakit.core import user as user_profile
from novakit.core.types import NO_TURN
from novakit.brain.memory.memory import Memory, learning_guidance, recall_context as recall_pack
from novakit.brain.memory.wiki import Wiki
from novakit.brain.memory.skills import Skills
from novakit.settings import Settings
from novakit.brain.providers import background_model
from novakit.brain import compact
from novakit.assistant import location as location_mod
from novakit.brain import recipes as recipes_mod
from novakit.safety import redact, remembered
from novakit.hands.screen_run import ScreenRunMixin
from novakit.voice.listen import hearing as hearing_mod
from novakit.hands import computer
from novakit.hands import fasthands
from novakit.hands import stepclock
from novakit.settings import chat as chat_settings
from novakit.safety import loaded as safety
from novakit.core.log import log
from novakit.hands.acting import BrainHandsMixin
from novakit.brain.prompts import SYSTEM
from novakit.brain.safety_glue import SafetyGlueMixin
from novakit.brain.tools import BrainToolsMixin, TOOLS
from novakit.brain import tools as tools_mod
from novakit.brain import mail_tools, parallel
from novakit.brain import providers
from novakit.brain.providers import runtime_errors
from novakit.brain.providers import wire
from novakit import model as model_port
from novakit.assistant.meeting import tool as meeting_tool
from novakit.brain.brain_learning import BrainLearning
from novakit.brain.brain_warm import BrainWarm




ACK = object()          # marker: the model is calling a tool, say "On it." right away


SEARCH = object()       # marker: the model started a web search, say "Let me see." right away


EARLY_TOOLS = {"act", "see", "open_app", "browser", "open_url", "spotlight"}


def clause_parts(buf: str, min_len: int = 18) -> list[str]:
    """Split a reply as it streams so each piece can be spoken while the rest is still being written. Cuts fall on
    sentence ends and on commas, semicolons and colons, by punctuation and length only. A clause shorter than
    `min_len` characters joins the next (the first clause of a reply is short, 18; later ones are 45, so a piece
    is long enough to sound whole), and a clause ending in a comma is spoken on its own only when at least 4 more
    words follow it (", Sam." or ", right?" stays with it: a tiny piece of its own is said with its own start and
    end and sounds broken). The last part is still arriving and is not spoken yet."""
    parts = re.split(r"(?<=[.!?])\s+|(?<=[,;:])\s+(?=[A-Za-z])|\n+", buf)
    if len(parts) > 1 and len(parts[0]) < min_len and not re.search(r"[.!?]$", parts[0]):
        parts = [parts[0] + " " + parts[1]] + parts[2:]
    if len(parts) > 1 and re.search(r"[,;:]$", parts[0]) and len(parts[1].split()) < 4:
        if len(parts) == 2:
            return [buf]                     # what follows the comma is still arriving: wait for it
        parts = [parts[0] + " " + parts[1]] + parts[2:]
    return parts


def without_strict(tool: dict) -> dict:
    """A tool as it is offered by default: its schema kept, the strict flag left off. With any strict tool the API
    builds a grammar for the reply first, which cost about 0.5 s of every first word and of every screen step (24 Dec
    2026, Haiku, alternating runs: 1.25 s with strict tools, 0.75 s without, 0.61 s with no tools at all); with mail and
    calendar connected that grammar was refused as too large. provider.strict_tools turns it back on."""
    return {k: v for k, v in tool.items() if k != "strict"} if "strict" in tool else tool


def _bget(b, k):
    return b.get(k) if isinstance(b, dict) else getattr(b, k, None)


def paired_server_tools(history: list) -> list:
    """The history with every server tool call (web search, code execution) that has no result in the same
    reply taken out, and every server result without its call. A reply cut off mid-tool (the user spoke, a
    client tool ran early) left one behind and the API refused the next request with a 400 (18 Dec:
    "bash_code_execution tool use ... without a corresponding ... tool_result"). Unchanged messages are reused."""
    out, changed = [], False
    for m in history:
        content = m.get("content") if isinstance(m, dict) else None
        if not (isinstance(m, dict) and m.get("role") == "assistant" and isinstance(content, list)):
            out.append(m)
            continue
        uses = {_bget(b, "id") for b in content if _bget(b, "type") == "server_tool_use"}
        results = {_bget(b, "tool_use_id") for b in content
                   if _bget(b, "tool_use_id") is not None and _bget(b, "type") != "tool_result"}
        keep = [b for b in content
                if not (_bget(b, "type") == "server_tool_use" and _bget(b, "id") not in results)
                and not (_bget(b, "tool_use_id") is not None and _bget(b, "type") != "tool_result"
                         and _bget(b, "tool_use_id") not in uses)]
        if len(keep) == len(content):
            out.append(m)
            continue
        changed = True
        out.append({**m, "content": keep or [{"type": "text", "text": "(cut off)"}]})
    return out if changed else history

class Brain(BrainWarm, BrainLearning, BrainToolsMixin, BrainHandsMixin, SafetyGlueMixin, ScreenRunMixin):
    def __init__(self, args, keys: KeyRing, overlay):
        self.args, self.keys, self.overlay = args, keys, overlay
        self.history: list = []
        self.sleep_requested = False
        self.sleep_reminders = False         # go_to_sleep: their reminders may still wake it
        self.sleep_minutes = 0.0               # for how long, when they said it
        self.fresh_requested = False        # the user changed the subject: the next request starts a new conversation
        self.nova = None            # set by Nova, for setup flows
        self.store = Store()
        self.memory = Memory(store=self.store)
        self.wiki = Wiki(self.memory.dir / "wiki")      # meetings, people and projects as linked pages
        self.skills = Skills()
        self.settings = Settings()
        self.settings.yeses = remembered.Yeses(self.settings.path.with_name(self.settings.path.stem + "-yeses.json"))
        self.session_id = None
        self._system_cache = None
        self.computer = computer.Computer(safety=self._safety)     # always gated: _safety fails closed
        self.frames = safety.frames.FrameWatch() if safety.ok else None
        if self.frames is not None:
            self.frames.watch(self.computer)    # the last look, for the stale-frame check
        self.hearing = hearing_mod.Hearing()
        self.on_problem = None             # (key, message or None): shown on the mascot
        self.recipes = recipes_mod.Recipes()
        self.rec = None                    # recorder for the current request (task replay)
        self.last_view = ""                # the view the model's ids come from
        self.guide = None
        self.ctx_tokens = 0                # size of the last request: drives compaction
        self.compactor = compact.Compactor(
            lambda: self.keys.client,
            model_fn=lambda: background_model(self.settings.get()),
            threshold_fn=lambda: int(self.settings.snapshot().get("compact_at_tokens") or 60000), log=log)
        self.fast = fasthands.FastHands(safety=self._safety)
        self.fast.pointer_lane = self._pointer_lane    # a described target nothing else finds: the grounding model
        # One spoken yes per action: novakit.safety.approvals.Approvals holds the one action waiting for it (60 s, dropped by a stop).
        self.approvals = safety.approvals.Approvals() if safety.ok else None
        self.said: list = []               # (user_turns, text, time) of the last few user utterances
        self.held: set = set()             # keys and mouse buttons computer actions hold down
        self._yes_once = False             # the next ask is the action the user just said yes to
        self._scorer = None
        self.user_turns = 0         # counts real user utterances (send-approval guard)
        self.pending_drafts: dict[str, int] = {}
        self._init_screen_run(log)        # screen-task checks, working tasks, capture, privacy (novakit/hands/screen_run.py)
    # ---- the frozen system prompt and learning that lands late (class defaults: tests build a bare Brain)
    REFLECT_WAIT_MS = 150       # default of learning.reflect_wait_ms: the most a first request waits for learning
    REFLECT_MIN_AGE_S = 1.0     # a reflection younger than this is a model call that cannot finish in time
    YOUNG_TOKENS = 6000         # late learning may still enter the prompt while the conversation is this small
    turn = NO_TURN              # the turn being handled (core/types.Turn), set where each turn enters: its origin
                                # decides what its tools may do (novakit/agent/policy.py) and how a conversation is recorded
    _system_cache = None
    _system_late = None         # the prompt rebuilt with what a late reflection learned, waiting for a turn
    _system_gen = 0             # bumped whenever the frozen prompt is dropped, so stale late work is ignored
    _late_waiting = frozenset()     # reflections the frozen prompt was built without
    _reflections = ()           # done-events of reflections still running
    learned_late = 0            # prompts built without learning that was still running (this run)
    _continue_from = None       # the session end_session closed while its history stays in memory
    _sys_lock = threading.RLock()
    def system(self):
        """Built once per conversation, lazily at its first request, so the prompt prefix stays stable (prompt
        caching). Reflection normally runs when the last conversation went idle, so it is done by now. If one is
        still running, wait for it at most learning.reflect_wait_ms, and not at all when it started under
        REFLECT_MIN_AGE_S ago. If it is slower, build without it and count a late learning; _reflected and
        _apply_late_learning decide when that learning gets in."""
        with self._sys_lock:
            if self._system_late is not None and not getattr(self, "history", None):
                self._swap_in_late("before the first turn")      # nothing was asked with the old one yet
            if self._system_cache is not None:
                return self._system_cache
            running = [ev for ev in self._reflections if not ev.is_set()]
            gen = self._system_gen
        if running:
            now = time.monotonic()
            deadline = now + self._reflect_wait_s()
            for ev in running:
                if now - getattr(ev, "started", 0.0) >= self.REFLECT_MIN_AGE_S:
                    ev.wait(max(0.0, deadline - time.monotonic()))
        text = self._build_system()
        with self._sys_lock:
            if self._system_cache is None and gen == self._system_gen:
                self._system_cache = text
                late = frozenset(ev for ev in running if not ev.is_set())
                self._late_waiting = late
                if late:
                    self._count_learned_late()
            return self._system_cache if self._system_cache is not None else text
    def _reflect_wait_s(self):
        try:
            ms = (self.settings.snapshot().get("learning") or {}).get("reflect_wait_ms", self.REFLECT_WAIT_MS)
            return min(1.0, max(0.0, float(ms) / 1000))
        except Exception:
            return self.REFLECT_WAIT_MS / 1000
    def _stable_system(self):
        """The start of the system prompt that every conversation shares (instructions, learning guidance, drawing
        rules). What changes between conversations (memory, skills, settings, about yourself) follows it."""
        parts = [user_profile.fill(SYSTEM), learning_guidance(),
                 ("Drawing in apps (act draw and drag steps, draw with in_app):\n" + safety.drawing.DRAW_PROMPT)
                 if safety.ok else ""]
        return "\n\n".join(p for p in parts if p and p.strip())
    def _who_you_are(self):
        """Nova's personality (setting chat.style) and pronouns: who Nova is in every reply, not only in small talk."""
        s = self.settings.get()
        style, w = chat_settings.personality(s), chat_settings.words(chat_settings.pronouns(s))
        return ("Who you are (this is you, in every reply; they can change it by asking, setting chat.style):\n"
                f"{style}\nYour pronouns: {w['subject']}, {w['object']} (setting persona.pronouns).") if style else ""

    def _build_system(self):
        tokens = (self.settings.snapshot().get("memory") or {}).get("active_tokens")
        parts = [self._stable_system(), self._who_you_are(),
                 self.memory.active_block(getattr(self, "session_id", None), tokens),
                 self.wiki.pointer(), self.skills.prompt_block(),
                 "Your current schedule and rules:\n" + self.settings.describe(), self._about_self()]
        return "\n\n".join(p for p in parts if p and p.strip())

    def recall_context(self, text: str, look=(), past: bool = False) -> str:
        """The recall pack for one request: what is known that bears on these words (novakit/brain/memory)."""
        first = not any(m.get("role") == "user" for m in getattr(self, "history", []) or [])
        return recall_pack(self.memory, self.store, text, look, past, getattr(self, "session_id", None), first)

    def model_in_use(self) -> str:
        """The model the brain really talks to: the provider setting's model (args.model only applies to the
        default Anthropic provider). Hands use it to read coordinates the way that model writes them."""
        vendor = str(getattr(getattr(self, "keys", None), "vendor", "") or "anthropic")
        if vendor == "anthropic":
            return str(getattr(getattr(self, "args", None), "model", "") or "")
        p = providers.settings_block({"provider": self.settings.get().get("provider") or {}})
        return str(p.get("model") or providers.DEFAULT_MODELS.get(vendor, "") or "")

    def system_blocks(self):
        """The frozen system prompt as cache blocks, an hour each: the part every conversation shares, then this
        conversation's part. When a reflection changes memory, the next conversation reads tools and the shared
        part from the cache and writes only its own part (about a quarter of the prefix) instead of all of it.
        The text the model reads is unchanged: the second block starts with the separator."""
        text = self.system()
        try:
            stable = self._stable_system()
        except Exception:
            stable = ""
        if stable and text.startswith(stable + "\n\n") and len(text) > len(stable) + 2:
            return [{"type": "text", "text": stable, "cache_control": {"type": "ephemeral", "ttl": "1h"}},
                    {"type": "text", "text": text[len(stable):], "cache_control": {"type": "ephemeral", "ttl": "1h"}}]
        return [{"type": "text", "text": text, "cache_control": {"type": "ephemeral", "ttl": "1h"}}]
    line_used_at = 0.0


    def model_refused(self, kwargs: dict, result: dict) -> bool:
        """The smart model would not take the request: the usual model does. That one is not tried again."""
        if not self.model_override or kwargs.get("model") != self.model_override or "first_token_at" in result:
            return False
        log(f"  (the smart model {self.model_override} did not take it: the usual model goes on)")
        self.refused_model, self.model_override = self.model_override, None
        return True

    def request_kwargs(self):
        kw = dict(model=self.model_override or self.args.model, max_tokens=4096,
                  messages=paired_server_tools(self.history),
                  system=self.system_blocks(),
                  tools=self.tools(), output_config={"effort": self.effort_now()},
                  thinking={"type": "adaptive"},
                  cache_control={"type": "ephemeral"},     # cache the whole prefix: much faster turns
                  betas=[])
        caps = model_port.port_for(getattr(self, "keys", None)).caps(kw["model"])   # what this model takes
        if caps.thinking_off and not self.provider_think():
            kw["thinking"] = {"type": "disabled"}  # provider.think off: no thinking before the first word (speed)
        elif caps.thinking_updates:            # progress notes between tool calls; other models reject the field
            kw["thinking"]["display"] = "updates"
            kw["betas"].append("thinking-display-updates-2026-08-18")
        if caps.fallbacks:
            kw["betas"].append("server-side-fallback-2026-07-01")
            kw["fallbacks"] = "default"
        if self.args.fast and caps.fast_mode:
            kw["speed"] = "fast"
        ws = self.web_search_tool()
        if ws:
            kw["tools"] = kw["tools"] + [ws]
        return kw
    def effort_now(self) -> str:
        """The set effort, raised for a screen task that is not moving (verify.TaskRun.effort)."""
        run = getattr(self, "run", None)
        return run.effort(self.args.effort) if run is not None and hasattr(run, "effort") else self.args.effort
    def provider_think(self) -> bool:
        """provider.think: let the model think before answering (slower first word). Off by default."""
        try:
            return bool((self.settings.snapshot().get("provider") or {}).get("think", False))
        except Exception:
            return False

    def web_search_tool(self):
        """The provider's built-in web search (web_search.enabled and web_search.providers.<name>, on by default):
        it runs on the provider's side and its results come back in the reply, so a question never opens the
        browser. Anthropic, OpenRouter, OpenAI and Gemini have one (the adapters translate this Anthropic-shaped
        tool, novakit/brain/providers); other providers get none and keep the browser."""
        vendor = str(getattr(self.keys, "vendor", "anthropic") or "anthropic")
        try:
            cfg = location_mod.apply_to_search(self.settings.snapshot(), getattr(self, "location", None))
            tool = chat_settings.web_search_tool(cfg, vendor)    # the Mac's city when shared, else the setting
        except Exception:
            return None
        loc = (tool or {}).get("user_location") or {}
        if loc.get("country") and loc["country"] in getattr(self, "web_search_bad_countries", set()):
            loc.pop("country")          # a country code the API refused before: the city still localizes
        if tool is not None and tool == getattr(self, "web_search_refused", None):
            return None                 # the API refused these settings: off until they change
        return tool
    @staticmethod
    def web_search_problem(e) -> bool:
        return getattr(e, "status_code", None) == 400 and "web_search" in str(getattr(e, "message", "") or e)

    def drop_web_search(self, e) -> bool:
        """The API refused the web search tool (a setting it does not take, like some country codes): a refused
        tool fails the whole request, so Nova asks again without it and keeps it off until the settings change."""
        tool = self.web_search_tool()
        msg = str(getattr(e, "message", "") or e)
        if tool is None or not self.web_search_problem(e):
            return False
        country = ((tool.get("user_location") or {}).get("country") or "")
        if country and re.search(r"country", msg, re.I):
            # Only the country code was refused (AE is, checked 2026-12-16): keep searching without it.
            self.web_search_bad_countries = getattr(self, "web_search_bad_countries", set()) | {country}
            log(f"  (web search: the API does not take country {country}; searching by city instead)")
            return True
        self.web_search_refused = tool
        log(f"  (web search off until its settings change: the API refused them: {msg[:160]})")
        return True
    def tools(self):
        """The tools offered this request. The pointer lane is offered only while its setting is on (off by
        default), so the model never reaches for a lane that is not there."""
        try:
            cfg = self.settings.snapshot()
        except Exception:
            cfg = {}
        off = set()
        if str(((cfg.get("pointer") or {}).get("grounder") or "off")).lower() in ("", "off", "none"):
            off.add("point")
        agents_cfg = cfg.get("agents") or {}
        if not (cfg.get("hands") or {}).get("shell", True):
            off.add("shell")      # terminal commands are off (hands.shell)
        if not (cfg.get("safety") or {}).get("go_ahead", True):
            off.add("go_ahead")   # one yes for a whole job is off (safety.go_ahead)
        if not agents_cfg.get("delegate", True):
            off.add("ask_agent")  # handing jobs to Claude Code or Codex is off (agents.delegate)
        action = None
        if agents_cfg.get("delegate", True) and agents_cfg.get("actions", True):
            try:
                d = tools_mod.delegate_tool
                action = d.action_tool(self) if d is not None else None   # None when nothing is connected
            except Exception:
                action = None
        if action is None:
            off.add("agent_action")  # off (agents.actions), or no service to act in
        # What is not connected is not offered: the model works in the app on the screen instead.
        off |= mail_tools.missing(self)
        engine = getattr(getattr(self, "nova", None), "proactive", None)
        if engine is not None and not engine.has_connector():
            off |= {"check_now", "morning_brief"}
        instead = {"agent_action": action, "meeting": meeting_tool.tool("calendar" not in off)}
        offered = [instead.get(t["name"]) or t for t in TOOLS if t["name"] not in off]
        if (cfg.get("provider") or {}).get("strict_tools", False):
            return offered
        return [without_strict(t) for t in offered]
    # -------------------------------------------------------- one model call, streamed
    def account_error(self, e, result: dict, network: bool = False) -> bool:
        """A refused key, no credit, offline...: one plain sentence with the fix goes to result["problem"] (said
        once, by the turn) instead of a vague reply; key and credit problems hold the provider for ten minutes.
        result["cause"] is (vendor, code), so the problem clears on its own (novakit/app/problems.py). With
        `network`, a connection error runtime_errors does not count as offline (a timeout) is offline too."""
        try:
            vendor = str(getattr(self.keys, "vendor", "anthropic") or "anthropic")
            d = runtime_errors.diagnose(vendor, e)
            if d is None and network:
                d = runtime_errors.offline(vendor)
            if d is None:
                return False
            runtime_errors.TRACKER.failed(vendor, d)
            result["problem"] = runtime_errors.sentence(d)
            result["cause"] = (vendor, d.code)
            return True
        except Exception:
            return False
    def _step_written(self) -> None:
        """The model's next call is written: the screen step before it is complete, and its line is logged. A step
        begun inside this same reply (an early act) is not: its results have not gone back yet."""
        c = getattr(self, "step_clock", None)
        if c is not None and c.sent_back():        # a step whose results went back: this call answers them
            c.mark("written")
            line = c.finish()
            if line:
                log(line)

    def _stream(self, out: queue.Queue, result: dict, cancel: threading.Event):
        """One reply of the model, read as ModelEvents (novakit/model): its sentences go to `out` as they come, tool
        calls that only read start while the rest streams, and the whole reply ends up in result["message"]. Keys
        rotate on account errors; a problem is said in words."""
        kwargs = self.request_kwargs()
        stepclock.mark(self, "built")
        try:
            vendor = str(getattr(self.keys, "vendor", "anthropic") or "anthropic")
            held = runtime_errors.TRACKER.blocked(vendor)
            if held is not None:
                raise runtime_errors.Held(held)      # not asked again for ten minutes: no network, no cost
            tries, web_retries, last = 0, 2, None
            while tries < len(self.keys.entries):
                if not self.stream_attempt(result):        # a retried reply must not run its steps twice
                    break
                try:
                    self._read_reply(model_port.port_for(self.keys), kwargs, out, result, cancel, vendor)
                    return
                except model_port.ModelError as e:
                    if e.status is None:
                        raise
                    cause = e.cause or e
                    if e.status in (400, 403, 404) and not self.web_search_problem(cause) \
                            and self.model_refused(kwargs, result):
                        kwargs = self.request_kwargs()
                        continue
                    if web_retries and "first_token_at" not in result and self.drop_web_search(cause):
                        web_retries -= 1                   # ask again at once, without what was refused
                        kwargs = self.request_kwargs()
                        continue
                    if not account_problem(cause) or "first_token_at" in result:
                        raise
                    log(f"  [key '{self.keys.label}' failed: {type(cause).__name__}] switching key")
                    self.keys.rotate()
                    tries, last = tries + 1, cause
            result["error"], result["exception"] = "every key failed", last
            if not self.account_error(last, result):
                out.put("None of my API keys are working right now.")
        except model_port.ModelError as e:
            cause = result["exception"] = e.cause or e
            if e.status == 429:
                result["error"] = "rate limited"
                if not self.account_error(cause, result):     # OpenAI's insufficient_quota is a 429 too
                    out.put("I'm being rate limited right now. Give me a moment.")
            elif e.status is not None:
                result["error"] = f"api {e.status}: {getattr(cause, 'message', str(e))}"
                if not self.account_error(cause, result):
                    out.put("Something went wrong on the server side.")
            else:
                result["error"] = "network"
                # No answer, or none in time: Nova is offline as far as the user can tell. Said once as the offline
                # problem, so the connection check and any later working call clear it.
                if not self.account_error(cause, result, network=True):
                    out.put("I can't reach the internet right now.")
        except Exception as e:
            result["error"], result["exception"] = repr(e), e
            # A missing key or model names its own fix (providers.wire.MissingKey): say it as is.
            if not self.account_error(e, result):
                out.put(str(e) if getattr(e, "spoken", False) else "Something went wrong on my side.")
        finally:
            out.put(None)

    def _read_reply(self, port, kwargs: dict, out: queue.Queue, result: dict, cancel: threading.Event, vendor: str):
        t_req = time.perf_counter()
        self.line_used_at = time.time()
        result.setdefault("request_at", t_req)
        result.pop("first_token_at", None)
        result.pop("first_out_at", None)
        stepclock.mark(self, "sent")
        buf = ""
        with contextlib.closing(port.stream(kwargs, cancel)) as events:
            for ev in events:
                if cancel.is_set():
                    return
                if ev.kind == "tool":
                    if ev.name in EARLY_TOOLS:
                        # Act now, while the model is still writing the rest of its reply.
                        early = result.setdefault("early", {})
                        if ev.id not in early and not (self.nova and self.nova.interrupt.is_set()):
                            log(f"  [tool, early] {ev.name} {redact.input_line(ev.name, ev.input or {})}")
                            early[ev.id] = self.early_tool(ev.block, ev.index, ev.input or {}, result, cancel)
                        if result.get("early_done") or result.get("diverged"):
                            return
                    else:
                        parallel.early(self, ev.block, result)      # a lookup starts now, beside the rest
                    self._step_written()                    # before an early tool starts the next step
                    continue
                if ev.kind == "stop":
                    if buf.strip().lower().startswith("[silent"):
                        result["silent"] = True
                    elif buf.strip() and not result.get("silent"):
                        out.put(buf)
                    result["done_at"] = time.perf_counter()
                    self._step_written()                    # a reply without a call ends the step too
                    result["message"] = ev.message
                    result["key"] = self.keys.label
                    log(f"  ({wire.usage_line(getattr(ev.message, 'usage', None))})")
                    runtime_errors.TRACKER.succeeded(vendor, "brain")
                    return
                if ev.kind == "tool_start" and ev.name == "act":
                    self.start_streamed_act(ev.index, result)   # steps run as they stream
                if ev.kind in ("start", "tool_start", "search") and "first_out_at" not in result:
                    result["first_out_at"] = time.perf_counter()     # text or a tool call
                    stepclock.mark(self, "first_out")
                if ev.kind in ("tool_start", "search"):
                    # A server tool (web search) runs on the provider's side: never here. It only gets the quick
                    # "Let me see" while it searches.
                    if buf.strip():
                        out.put(buf)
                        result["said"] = True
                    elif not result.get("said"):
                        out.put(SEARCH if ev.kind == "search" else ACK)
                        result["said"] = True
                    buf = ""
                    continue
                if ev.kind == "tool_delta":
                    if result.get("acts"):
                        self.feed_streamed_act(ev.index, ev.text, result)
                    continue
                if ev.kind not in ("text", "thinking") or not ev.text:
                    continue
                if "first_token_at" not in result:
                    result["first_token_at"] = time.perf_counter()
                    log(f"  (model: first words in {result['first_token_at'] - t_req:.2f}s)")
                piece = self.guard_text(result, ev.text)     # a retried reply is spoken once
                if result.get("diverged"):
                    return
                buf += piece
                # Start talking at the first clause; later pieces are sentences and long clauses.
                parts = clause_parts(buf, 18 if not result.get("said") else 45)
                for p in parts[:-1]:
                    if p.strip().lower().startswith("[silent"):
                        result["silent"] = True
                        continue
                    if p.strip() and not result.get("silent"):
                        out.put(p)
                        result["said"] = True
                buf = parts[-1]
