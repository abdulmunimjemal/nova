"""Keeping the model's connection warm: when to open it, hold it and compact the conversation while waiting."""
import threading
import time
from novakit.brain import compact
from novakit.core.log import log
from novakit.brain import providers
from novakit.brain.providers import runtime_errors
from novakit.brain.providers import wire


WARM_AFTER_SPEECH_S = 600              # keep_warm runs within 10 minutes of speech (or while awake)
LINE_FRESH_S = 25       # the model API closes an idle connection after 30 to 60 s (measured 21 Dec 2026): older than this,
                        # it is opened again while the user is still talking


class BrainWarm:
    """Keeping the model's connection warm: when to open it, hold it and compact the conversation while waiting."""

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
        if runtime_errors.TRACKER.deferred(str(getattr(self.keys, "vendor", "") or "anthropic")):
            return   # no connection or no credit: not asked now, tried again after the back-off (runtime_errors.py)
        try:
            t0 = time.perf_counter()
            m = self.ask_once()
            log(f"  (warmed in {time.perf_counter() - t0:.1f}s, {wire.usage_line(m.usage)})")
        except Exception as e:
            runtime_errors.note_failure(str(getattr(self.keys, "vendor", "") or "anthropic"), e)
            log(f"  (warm-up failed: {type(e).__name__})")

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

    def keep_warm(self, now: float | None = None) -> None:
        """One check (a job on the clockwork, every few seconds): re-prime the prompt cache when the system prompt
        changed or 50 minutes have passed, but only while warm_wanted()."""
        now = time.time() if now is None else now
        if not self.warm_wanted(now):
            return
        sys_now = self.system()
        last_system, next_at = getattr(self, "_warm_seen", (None, 0.0))
        if sys_now != last_system or now > next_at:
            self._warm_seen = (sys_now, now + 50 * 60)
            self.warm()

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
