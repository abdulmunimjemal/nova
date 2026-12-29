"""What the brain learns and keeps between conversations: late learning, sessions, the archive and the reflection that follows a conversation."""
import threading
import time
from novakit.core.types import Origin
from novakit.brain.providers import background_model
from novakit.brain.memory import consolidate, reflect
from novakit.brain import compact
from novakit.core.log import log
from novakit.brain import providers


class BrainLearning:
    """What the brain learns and keeps between conversations: late learning, sessions, the archive and the reflection that follows a conversation."""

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
        """How the conversation began (store.SOURCES), from the turn that opened it."""
        o = self.turn.origin
        return "typed" if o is Origin.TYPED else "scheduled" if o is Origin.SCHEDULED else "voice"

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
