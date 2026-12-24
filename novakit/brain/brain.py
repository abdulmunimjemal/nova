"""The brain: the system prompt with memory and skills, sessions and the learning loop, warm-up, compaction and
the streamed model request. Tools, hands and the safety glue are mixins (brain/tools.py, hands/acting.py,
brain/safety_glue.py, hands/screen_run.py). ACK and SEARCH are the markers the stream yields for a tool call and
a web search."""

import queue
import re
import threading
import time
import anthropic
from novakit.brain.keyring import KeyRing, account_problem
from novakit.core.store import Store
from novakit.core import user as user_profile
from novakit.brain.memory.memory import Memory, learning_guidance, recall_context as recall_pack
from novakit.brain.memory.wiki import Wiki
from novakit.brain.memory.skills import Skills
from novakit.settings import Settings, background_model
from novakit.brain.memory import consolidate, reflect
from novakit.brain import compact
from novakit.assistant import location as location_mod
from novakit.brain import recipes as recipes_mod
from novakit.safety import redact
from novakit.hands.screen_run import ScreenRunMixin
from novakit.voice.listen import hearing as hearing_mod
from novakit.hands import computer
from novakit.hands import fasthands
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


WARM_AFTER_SPEECH_S = 600              # keep_warm runs within 10 minutes of speech (or while awake)
LINE_FRESH_S = 25       # the model API closes an idle connection after 30 to 60 s (measured 21 Dec 2026): older than this,
                        # it is opened again while the user is still talking


FALLBACK_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-fable-5-1", "claude-fable-5-2"}


# Models that take speed "fast" on a plain request (Claude API docs, 17 Dec 2026). Any other model refuses the
# request with a 400 ("does not support the speed parameter"), so --fast (on by default) applies to these only.
# Models that take thinking {"type": "disabled"} at Nova's effort (low): used when provider.think is off.
NO_THINK_MODELS = {"claude-haiku-5-5", "claude-opus-5", "claude-opus-4-8", "claude-opus-4-7", "claude-sonnet-5"}
UPDATES_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2", "claude-fable-5-1", "claude-fable-5",
                  "claude-mythos-5-2", "claude-mythos-5-1"}
FAST_MODELS = {"claude-opus-5-5", "claude-fable-5-2", "claude-mythos-5-2"}


ACK = object()          # marker: the model is calling a tool, say "On it." right away


SEARCH = object()       # marker: the model started a web search, say "Let me see." right away


EARLY_TOOLS = {"act", "see", "open_app", "browser", "open_url", "spotlight"}



def first_clause_parts(buf: str) -> list[str]:
    """Split the start of a reply so talking starts at the first clause, keeping pieces that sound whole: a
    clause shorter than 18 characters joins the next, and a clause ending in a comma is spoken on its own only
    when at least 4 more words follow it (", Sam." or ", right?" stays with it: a tiny piece of its own is
    said with its own start and end and sounds broken). The last part is still arriving and is not spoken yet."""
    parts = re.split(r"(?<=[.!?])\s+|(?<=[,;:])\s+(?=[A-Za-z])|\n+", buf)
    if len(parts) > 1 and len(parts[0]) < 18 and not re.search(r"[.!?]$", parts[0]):
        parts = [parts[0] + " " + parts[1]] + parts[2:]
    if len(parts) > 1 and re.search(r"[,;:]$", parts[0]) and len(parts[1].split()) < 4:
        if len(parts) == 2:
            return [buf]                     # what follows the comma is still arriving: wait for it
        parts = [parts[0] + " " + parts[1]] + parts[2:]
    return parts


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

class Brain(BrainToolsMixin, BrainHandsMixin, SafetyGlueMixin, ScreenRunMixin):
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
            threshold_fn=lambda: int(self.settings.get().get("compact_at_tokens") or 60000), log=log)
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
        self.turn_from_user = False       # True while handling a turn that started with the user speaking
        self._init_screen_run(log)        # screen-task checks, working tasks, capture, privacy (novakit/hands/screen_run.py)
    # ---- the frozen system prompt and learning that lands late (class defaults: tests build a bare Brain)
    REFLECT_WAIT_MS = 150       # default of learning.reflect_wait_ms: the most a first request waits for learning
    REFLECT_MIN_AGE_S = 1.0     # a reflection younger than this is a model call that cannot finish in time
    YOUNG_TOKENS = 6000         # late learning may still enter the prompt while the conversation is this small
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
            ms = (self.settings.get().get("learning") or {}).get("reflect_wait_ms", self.REFLECT_WAIT_MS)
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
    def _build_system(self):
        tokens = (self.settings.get().get("memory") or {}).get("active_tokens")
        parts = [self._stable_system(), self.memory.active_block(getattr(self, "session_id", None), tokens),
                 self.wiki.pointer(), self.skills.prompt_block(),
                 "Your current schedule and rules:\n" + self.settings.describe(), self._about_self()]
        return "\n\n".join(p for p in parts if p and p.strip())
    def consolidate_if_due(self):
        """Memory's daily pass, at most once a day, after a reflection (and in the bench at a change of day)."""
        try:
            r = consolidate.consolidate_if_due(self.memory, lambda: self.keys.client,
                                               background_model(self.settings.get()))
            if r:
                log(f"  (memory's daily pass: {', '.join(f'{k} {v}' for k, v in r.items() if k != 'day')})")
            return r
        except Exception as e:
            log(f"  (memory's daily pass failed: {type(e).__name__})")
            return None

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
    def _about_self(self) -> str:
        """What Nova runs on, so "which model are you?" gets the truth instead of a guess (it once said GPT-4o
        while running Gemini through OpenRouter)."""
        try:
            vendor = str(getattr(self.keys, "vendor", "") or "anthropic")
            model = self.model_in_use()
            line = f"About yourself: your thinking runs on the model {model} through {providers.display_name(vendor)}."
            nova = getattr(self, "nova", None)
            if nova is not None:
                line += (f" You hear with {nova.ears.name} speech recognition on this Mac and speak with the "
                         f"{nova.voice_name()} voice.")
            return line + " When asked what you run on, say exactly this; never name another model."
        except Exception:
            return ""
    def _count_learned_late(self):
        self.learned_late += 1
        total = self.learned_late
        try:
            total = int(self.store.get_state("learning.learned_late", 0) or 0) + 1
            self.store.set_state("learning.learned_late", total)
        except Exception:
            pass
        log(f"  (learned late: the prompt was built while the last reflection was still running, "
            f"{self.learned_late} this run, {total} in all)")
    def _swap_in_late(self, when):
        """Caller holds _sys_lock. One prompt change in a conversation: costs one prompt-cache write."""
        self._system_cache, self._system_late = self._system_late, None
        log(f"  (late learning is in the prompt {when})")
    def _reflected(self, done):
        """A reflection finished. If the frozen prompt was built without it and it changed what the prompt
        says, keep the rebuilt prompt for _apply_late_learning (or the next conversation)."""
        with self._sys_lock:
            self._reflections = tuple(ev for ev in self._reflections if ev is not done)
            if done not in self._late_waiting:
                return
            self._late_waiting = self._late_waiting - {done}
            gen = self._system_gen
        try:
            text = self._build_system()
        except Exception:
            return
        with self._sys_lock:
            if gen == self._system_gen and self._system_cache is not None and text != self._system_cache:
                self._system_late = text
    def _apply_late_learning(self):
        """Between turns. Late learning enters the running conversation once, and only while it is young:
        the changed prompt is one cache write of tools, system and the history so far, so that history must
        be small. Later on it waits for the next conversation, which builds its prompt fresh."""
        with self._sys_lock:
            if self._system_late is None:
                return
            if compact.estimate(getattr(self, "history", None) or []) <= self.YOUNG_TOKENS:
                self._swap_in_late("from this turn on")
            else:
                self._system_late = None
                log("  (late learning waits for the next conversation: this one is too far along)")
    def ask_once(self):
        """The whole prompt with nothing asked: proves that the model answers, and leaves the prompt in its cache."""
        kw = self.request_kwargs()
        kw["messages"] = [{"role": "user", "content": "(cache warm-up, reply with just: ok)"}]
        kw["max_tokens"] = 64
        with self.keys.client.beta.messages.stream(**kw) as st:
            m = st.get_final_message()
        runtime_errors.TRACKER.succeeded(str(getattr(self.keys, "vendor", "") or "anthropic"), "brain")
        return m
    def warm(self):
        """Prime the prompt cache (tools plus system) so the next real turn starts fast."""
        if not providers.cache_warmable(getattr(self.keys, "vendor", "anthropic"), self.keys.client):
            return   # no prompt cache worth priming here (providers.cache_warmable): a warm-up would only cost money
        try:
            t0 = time.perf_counter()
            m = self.ask_once()
            log(f"  (warmed in {time.perf_counter() - t0:.1f}s, {wire.usage_line(m.usage)})")
        except Exception as e:
            log(f"  (warm-up failed: {type(e).__name__})")
    line_used_at = 0.0

    def open_line(self, now: float | None = None) -> bool:
        """Speech began: have the connection to the model open by the time the request goes. Reopening it (TCP and
        TLS) cost about 0.25 s of the first word, and the server closes an idle one within a minute. A free call (the
        model list) opens it when nothing went over it for LINE_FRESH_S. True when it was opened."""
        now = time.time() if now is None else now
        listing = getattr(getattr(getattr(self.keys, "client", None), "models", None), "list", None)
        if listing is None or now - self.line_used_at < LINE_FRESH_S:
            return False
        self.line_used_at = now

        def go():
            try:
                listing(limit=1)
            except Exception:
                pass
        threading.Thread(target=go, daemon=True).start()
        return True

    def warm_wanted(self, now: float | None = None) -> bool:
        """Keep the cache warm only while Nova is awake or busy, or within WARM_AFTER_SPEECH_S of speech: never
        all night, and never on a Mac nobody is talking to."""
        nova = getattr(self, "nova", None)
        if nova is None:
            return False
        now = time.time() if now is None else now
        if (getattr(nova, "awake_until", 0) or 0) > now or getattr(nova, "busy", False):
            return True
        return now - float(getattr(nova, "last_speech_at", 0) or 0) < WARM_AFTER_SPEECH_S
    def keep_warm(self, sleep=time.sleep, clock=time.time, rounds=None):
        """Re-prime the prompt cache when the system prompt changes or every 50 minutes, but only while
        warm_wanted(). rounds (tests): stop after that many checks."""
        last_system, next_at = None, 0.0
        while rounds is None or rounds > 0:
            if self.warm_wanted(clock()):
                sys_now = self.system()
                if sys_now != last_system or clock() > next_at:
                    last_system = sys_now
                    self.warm()
                    next_at = clock() + 50 * 60
            if rounds is not None:
                rounds -= 1
            sleep(5)
    # ---------------------------------------------------- conversation archive
    def compact_now_if_ready(self):
        """Between turns: swap in the compacted history, and close the store session so the finished part is
        reflected on (memory and skills) right away instead of hours later."""
        self._apply_late_learning()
        new = self.compactor.apply(self.history)
        if new is None:
            return
        before = compact.estimate(self.history)
        self.history[:] = new
        log(f"  (compacted the conversation: about {before // 1000}k -> {compact.estimate(new) // 1000}k tokens)")
        try:
            sid = self.session_id or self._continue_from      # an idle close may have ended it already
            self.end_session()
            self.session_id = self.store.start_session(parent_id=sid)   # one chain: read and searched as one
            self._continue_from = None
            self.archive("event", "[compacted] earlier part of this conversation summarized", {"from_session": sid})
        except Exception:
            pass
    def begin_session(self):
        self.end_session()
        self._continue_from = None  # a fresh conversation: no parent
        self.fresh_requested = False
        self.history = []
        with self._sys_lock:        # the next request builds a fresh prompt, after the reflection if it is quick
            self._system_cache = self._system_late = None
            self._late_waiting = frozenset()
            self._system_gen += 1
        self.session_id = self.store.start_session(source=self._source())
    def _source(self):
        """How the conversation began (store.SOURCES): set per turn by the loop, voice by default."""
        s = getattr(self, "turn_source", "voice")
        return s if s in ("voice", "typed", "scheduled", "agent-check") else "voice"
    def end_session(self):
        """Close the store session and reflect on it in the background. The history stays in memory: if the
        conversation carries on, archive starts a child session of this one, so it reads back as one."""
        sid, self.session_id = self.session_id, None
        if not sid:
            return
        self._continue_from = sid
        self.store.end_session(sid)
        if self.settings.get().get("learning", {}).get("reflect_after_sessions", True):
            done = threading.Event()
            done.started = time.monotonic()
            with self._sys_lock:
                self._reflections = self._reflections + (done,)
            threading.Thread(target=self._reflect, args=(sid, done), daemon=True).start()
    def _reflect(self, sid, done=None):
        try:
            r = reflect.reflect(self.store, self.memory, self.skills, lambda: self.keys.client, sid,
                                settings=self.settings)
            changes = [m for m in r.get("memory", []) if m.get("applied")]
            self.consolidate_if_due()
            log(f"  (reflected on conversation {sid}: {r.get('title')!r}, {len(changes)} memory changes"
                + (f", skill {r['skill'].get('action')} {r['skill'].get('name')}" if r.get("skill") and r["skill"].get("applied") else "")
                + (f", {r['usage']}" if r.get("usage") else "") + ")")
            if self.on_problem:
                self.on_problem("learning", None)
        except Exception as e:
            log(f"  (reflection failed: {type(e).__name__})")
            if self.on_problem:
                self.on_problem("learning", "Learning from our last talk failed")
        finally:
            if done is not None:
                done.set()
                self._reflected(done)
    def archive(self, role, text, meta=None):
        try:
            if not self.session_id:     # carrying on after end_session: the same conversation, a new part
                self.session_id = self.store.start_session(
                    parent_id=self._continue_from,
                    source=None if self._continue_from else self._source())   # a child keeps its parent's source
                self._continue_from = None
            if text:
                self.store.add_message(self.session_id, role, text, meta)
        except Exception as e:
            log(f"  (archive error: {type(e).__name__})")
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
        if kw["model"] in NO_THINK_MODELS and not self.provider_think():
            kw["thinking"] = {"type": "disabled"}  # provider.think off: no thinking before the first word (speed)
        elif kw["model"] in UPDATES_MODELS:    # progress notes between tool calls; other models reject the field
            kw["thinking"]["display"] = "updates"
            kw["betas"].append("thinking-display-updates-2026-08-18")
        if kw["model"] in FALLBACK_MODELS:
            kw["betas"].append("server-side-fallback-2026-07-01")
            kw["fallbacks"] = "default"
        if self.args.fast and kw["model"] in FAST_MODELS:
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
            return bool((self.settings.get().get("provider") or {}).get("think", False))
        except Exception:
            return False

    def web_search_tool(self):
        """The provider's built-in web search (web_search.enabled and web_search.providers.<name>, on by default):
        it runs on the provider's side and its results come back in the reply, so a question never opens the
        browser. Anthropic, OpenRouter, OpenAI and Gemini have one (the adapters translate this Anthropic-shaped
        tool, novakit/brain/providers); other providers get none and keep the browser."""
        vendor = str(getattr(self.keys, "vendor", "anthropic") or "anthropic")
        try:
            cfg = location_mod.apply_to_search(self.settings.get(), getattr(self, "location", None))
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
            cfg = self.settings.get()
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
        instead = {"agent_action": action, "meeting": tools_mod.meeting_mod.tool("calendar" not in off)}
        return [instead.get(t["name"]) or t for t in TOOLS if t["name"] not in off]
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
    def _stream(self, out: queue.Queue, result: dict, cancel: threading.Event):
        kwargs = self.request_kwargs()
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
                    t_req = time.perf_counter()
                    self.line_used_at = time.time()
                    result.setdefault("request_at", t_req)
                    result.pop("first_token_at", None)
                    with self.keys.client.beta.messages.stream(**kwargs) as stream:
                        buf = ""
                        for ev in stream:
                            if cancel.is_set():
                                return
                            if ev.type == "content_block_stop" and getattr(ev, "content_block", None) is not None \
                                    and ev.content_block.type == "tool_use" and ev.content_block.name in EARLY_TOOLS:
                                # Act now, while the model is still writing the rest of its reply.
                                b = ev.content_block
                                early = result.setdefault("early", {})
                                if b.id not in early and not (self.nova and self.nova.interrupt.is_set()):
                                    inp = b.input if isinstance(b.input, dict) else {}
                                    log(f"  [tool, early] {b.name} {redact.input_line(b.name, inp)}")
                                    early[b.id] = self.early_tool(b, getattr(ev, "index", None), inp, result, cancel)
                                if result.get("early_done") or result.get("diverged"):
                                    return
                            elif ev.type == "content_block_stop" and getattr(ev, "content_block", None) is not None \
                                    and ev.content_block.type == "tool_use":
                                parallel.early(self, ev.content_block, result)      # a lookup starts now, beside the rest
                            if ev.type == "content_block_start" and ev.content_block.type == "tool_use" \
                                    and ev.content_block.name == "act":
                                self.start_streamed_act(getattr(ev, "index", None), result)   # steps run as they stream
                            if ev.type == "content_block_start" and ev.content_block.type in (
                                    "tool_use", "server_tool_use"):
                                # A server tool (web search) runs on the provider's side: never here. It only
                                # gets the quick "Let me see" while it searches.
                                if buf.strip():
                                    out.put(buf)
                                    result["said"] = True
                                elif not result.get("said"):
                                    out.put(SEARCH if ev.content_block.type == "server_tool_use" else ACK)
                                    result["said"] = True
                                buf = ""
                            if ev.type != "content_block_delta":
                                continue
                            d = ev.delta
                            if d.type == "input_json_delta" and result.get("acts"):
                                self.feed_streamed_act(getattr(ev, "index", None), d.partial_json, result)
                            if d.type in ("text_delta", "thinking_delta"):
                                piece = d.text if d.type == "text_delta" else d.thinking
                                if not piece:
                                    continue
                                if "first_token_at" not in result:
                                    result["first_token_at"] = time.perf_counter()
                                    log(f"  (model: first words in {result['first_token_at'] - t_req:.2f}s)")
                                piece = self.guard_text(result, piece)     # a retried reply is spoken once
                                if result.get("diverged"):
                                    return
                                buf += piece
                                if not result.get("said"):
                                    # Start talking at the first clause; later chunks are whole sentences.
                                    parts = first_clause_parts(buf)
                                else:
                                    parts = re.split(r"(?<=[.!?])\s+|\n+", buf)
                                for p in parts[:-1]:
                                    if p.strip().lower().startswith("[silent"):
                                        result["silent"] = True
                                        continue
                                    if p.strip() and not result.get("silent"):
                                        out.put(p)
                                        result["said"] = True
                                buf = parts[-1]
                        if buf.strip().lower().startswith("[silent"):
                            result["silent"] = True
                        elif buf.strip() and not result.get("silent"):
                            out.put(buf)
                        result["message"] = stream.get_final_message()
                        result["key"] = self.keys.label
                        log(f"  ({wire.usage_line(getattr(result['message'], 'usage', None))})")
                        runtime_errors.TRACKER.succeeded(vendor, "brain")
                        return
                except anthropic.APIStatusError as e:
                    if e.status_code in (400, 403, 404) and not self.web_search_problem(e) \
                            and self.model_refused(kwargs, result):
                        kwargs = self.request_kwargs()
                        continue
                    if web_retries and "first_token_at" not in result and self.drop_web_search(e):
                        web_retries -= 1                   # ask again at once, without what was refused
                        kwargs = self.request_kwargs()
                        continue
                    if not account_problem(e) or "first_token_at" in result:
                        raise
                    log(f"  [key '{self.keys.label}' failed: {type(e).__name__}] switching key")
                    self.keys.rotate()
                    tries, last = tries + 1, e
            result["error"] = "every key failed"
            if not self.account_error(last, result):
                out.put("None of my API keys are working right now.")
        except anthropic.RateLimitError as e:
            result["error"] = "rate limited"
            if not self.account_error(e, result):         # OpenAI's insufficient_quota is a 429 too
                out.put("I'm being rate limited right now. Give me a moment.")
        except anthropic.APIStatusError as e:
            result["error"] = f"api {e.status_code}: {e.message}"
            if not self.account_error(e, result):
                out.put("Something went wrong on the server side.")
        except anthropic.APIConnectionError as e:
            result["error"] = "network"
            # No answer, or none in time: Nova is offline as far as the user can tell. Said once as the offline
            # problem, so the connection check and any later working call clear it.
            if not self.account_error(e, result, network=True):
                out.put("I can't reach the internet right now.")
        except Exception as e:
            result["error"] = repr(e)
            # A missing key or model names its own fix (providers.wire.MissingKey): say it as is.
            if not self.account_error(e, result):
                out.put(str(e) if getattr(e, "spoken", False) else "Something went wrong on my side.")
        finally:
            out.put(None)
