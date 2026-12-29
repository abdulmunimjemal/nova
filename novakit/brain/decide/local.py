"""The local decider: a small model on this Mac (MLX, d1 by default) that answers Nova's quick questions without the
cloud: what a short utterance is, whether a sentence has ended, how hard a request is, and the one step a simple
request needs.

The intent question (decider.intent, novakit/brain/decide/intent.py): the same model and worker answer what a short
utterance is (stop, yes, no, sleep, command, question, other) in one pass on its own cached system text, about 40
ms with the 4B model. ask() queues it ahead of everything else and returns at once; the caller waits at most a
moment (IntentAsk.wait) and carries on without it when the answer is late. 
Threads: one worker thread owns the model; every MLX call happens there. ask() and the other ask_* calls only queue
work and never wait, raise or block the caller. When mlx_lm or the weights are missing it reports itself unavailable
(status) and Nova carries on exactly as before. The model loads lazily, on the first job, and only from files
already on this Mac: it never downloads.
"""
from __future__ import annotations

import itertools
import queue
import re
import threading
import time
from pathlib import Path

from novakit.brain.decide import direct, handover
from novakit.brain.decide import intent as intent_mod
from novakit.brain.decide import questions as questions_mod
from novakit.brain.decide import turn as turn_mod
from novakit.brain.decide import road as road_mod
from novakit.brain.decide import router as router_mod
from novakit.brain.decide import shadow as shadow_log
from novakit.core import infer
from novakit.settings import decider as decider_settings
from novakit.brain.decide.mlx_backend import open_model
try:
    from novakit.hands import axmatch     # the word-match scoring that prunes candidates
except Exception:                         # no Accessibility framework (never on a Mac): plain word match below
    axmatch = None

MAX_CANDIDATES = 40
SHORT_NAME = 32               # characters of a candidate's name in the element question
LABELS = tuple("ABCDEFGHIJKLMNOPQRSTUVWXYZ") + tuple("abcdefghijklmnopqrstuvwxyz")
QUEUE_MAX = 8
RETRY_MISSING_S = 5.0         # a model that is not downloaded yet: setup may be fetching it
RETRY_LOAD_S = 300.0          # a failed load is tried again after this long, or at once for another model
URGENT, NORMAL = 0, 1         # queue priorities: the intent question goes first

_LINE = re.compile(r"^([A-Za-z]{1,2}\d+)\s+(\S+)\s*(.*)$")


# ------------------------------------------------------------------------------------------------ prompt parts
def candidates(view: str) -> list[dict]:
    """The controls in a window view (lines like `e12 Button 'Send' value='x'`), in reading order."""
    out = []
    for line in (view or "")[:router_mod.MAX_VIEW_CHARS].splitlines():
        m = _LINE.match(line.strip())
        if not m:
            continue
        role = m.group(2)
        out.append({"id": m.group(1), "role": role if role.startswith("AX") else "AX" + role,
                    "title": m.group(3), "enabled": "disabled" not in m.group(3).split(), "line": line.strip()})
    return out


def short_line(c: dict, cap: int = SHORT_NAME) -> str:
    """A candidate as role and name only, the name cut to `cap` characters: the element question's suffix is
    read on every decision, so each line is kept to a few tokens."""
    title = c.get("title") or ""
    m = re.match(r"""^(['"])(.*?)\1""", title)
    name = m.group(2) if m else re.split(r"\s+value=", title)[0]
    name = name if len(name) <= cap else name[:cap].rsplit(" ", 1)[0] + "..."
    role = c.get("role", "")
    return f"{role[2:] if role.startswith('AX') else role} '{name}'" + (" disabled" if c.get("enabled") is False else "")


def prune(request: str, cands: list[dict], limit: int = MAX_CANDIDATES) -> list[dict]:
    """At most `limit` candidates, the best word matches for the request first chosen, then kept in reading order."""
    if len(cands) <= limit:
        return list(cands)
    if axmatch is not None:
        score = axmatch.scores(request, cands)
    else:
        toks = re.findall(r"\w+", request.casefold())
        score = [sum(w in re.findall(r"\w+", str(c.get("title") or "").casefold()) for w in toks) / max(1, len(toks))
                 for c in cands]
    ranked = sorted(range(len(cands)), key=lambda i: (-score[i], i))[:limit]
    return [cands[i] for i in sorted(ranked)]


LOOK_PICKS = 3                      # the most groups of the person's words kept from look


def _ranked(probs: dict, secs: float | None = None) -> dict:
    """{"label", "p", "gap" to the second, "probs"} of one answer, and "ms" when its time is given."""
    ranked = sorted(probs.values(), reverse=True) + [0.0]
    best = max(probs, key=probs.get)
    out = {"label": best, "p": round(ranked[0], 4), "gap": round(ranked[0] - ranked[1], 4),
           "probs": {k: round(v, 4) for k, v in probs.items()}}
    return out if secs is None else {**out, "ms": round(secs * 1000, 1)}


# ------------------------------------------------------------------------------------------------ the decider
class IntentAsk:
    """One intent question. wait() gives the answer or None (late, busy, not loaded); done() records what Nova did
    in the end. The shadow log line is written once both are known, whichever comes last."""

    def __init__(self, decider, text: str, ctx: str, where: str, mode: str):
        self.decider, self.text, self.ctx, self.where, self.mode = decider, text, ctx, where, mode
        self.t = time.time()
        self._t0 = time.perf_counter()
        self._event = threading.Event()
        self._lock = threading.Lock()
        self.result: dict | None = None
        self.waited_ms: float | None = None
        self.answered_in_time = False
        self.outcome: str | None = None
        self.alone = False
        self._written = False

    def wait(self, timeout: float) -> dict | None:
        """The answer when it comes within `timeout` seconds and is usable, else None. Never raises."""
        try:
            got = self._event.wait(max(0.0, timeout))
            self.waited_ms = round((time.perf_counter() - self._t0) * 1000, 1)
            if got and self.result and self.result.get("status") == "ok":
                self.answered_in_time = True
                return self.result
        except Exception:
            pass
        return None

    def answer(self, result: dict):
        """From the worker (or at once when the question could not be queued)."""
        with self._lock:
            self.result = result
            self._event.set()
            ready = self.outcome is not None
        if ready:
            self._write()

    def done(self, outcome: str, alone: bool = False):
        """What happened to the utterance: "stopped", "dropped", "cloud check: for Nova"... alone: the intent
        decided it with nothing else asked."""
        with self._lock:
            if self.outcome is not None:
                return
            self.outcome, self.alone = str(outcome)[:80], bool(alone)
            ready = self._event.is_set()
        if ready:
            self._write()

    def _write(self):
        with self._lock:
            if self._written:
                return
            self._written = True
        try:
            self.decider._write_intent(self)
        except Exception:
            pass


class Choice:
    """Questions with options put to the model. wait() gives {name: {option: probability}}, or None: late or not loaded."""

    def __init__(self):
        self.result, self.done = None, threading.Event()

    def wait(self, timeout: float = 1.0) -> dict | None:
        return self.result if self.done.wait(timeout) else None


class StepAsk(Choice):
    """One request put to the model for a single step. wait() gives direct.pick's answer, or None: late or not loaded."""

    def __init__(self, text: str, app: str):
        super().__init__()
        self.text, self.app = text, app


class LocalDecider:
    """Queue-backed local decisions: the ask_* calls never block or raise."""

    def __init__(self, settings=None, log=None, backend_factory=None, log_path=None, clock=time.perf_counter,
                 now=time.monotonic, measure=infer.footprint):
        self.settings, self.log = settings, log
        self._now, self._measure = now, measure
        self.last_used = now()        # when a job last finished: the idle release counts from here
        self._factory = backend_factory or open_model
        self._log_path = log_path
        self.handover = handover.Handover(Path(log_path).parent / "handover.json" if log_path else None)
        self._clock = clock
        self._q: queue.PriorityQueue = queue.PriorityQueue(maxsize=QUEUE_MAX)
        self._seq = itertools.count()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self.backend = None
        self.model_name = ""
        self.status = "idle"          # idle | loading | ready | unavailable: why
        self._failed: dict[str, float] = {}
        self._missing: set[str] = set()       # not downloaded yet
        self.questions = None         # the loaded model behind its questions (novakit/brain/decide/questions.py)
        self.load_ms = None

    # -- settings ----------------------------------------------------------------------------------------
    def config(self) -> dict:
        return decider_settings.config(self.settings)

    def enabled(self) -> bool:
        try:
            return bool(self.config()["load_model"])
        except Exception:
            return False

    def intent_mode(self) -> str:
        try:
            return self.config()["intent"]
        except Exception:
            return "off"

    def ask(self, text: str, ctx: str = "", where: str = "heard") -> IntentAsk | None:
        """Queue the intent question ahead of other work; returns at once. None when decider.intent is off or the
        utterance is not short. Never raises."""
        try:
            cfg = self.config()
            if cfg["intent"] == "off" or not intent_mod.worth_asking(text):
                if cfg["intent"] == "off":
                    self._unload_if_loaded()
                return None
            a = IntentAsk(self, text or "", ctx or "", where, cfg["intent"])
            if not self._put(("intent", a), prio=URGENT):
                a.answer({"status": "busy: the local model still had work queued"})
            return a
        except Exception:
            return None

    def turn(self, text: str, timeout: float = turn_mod.WAIT_S) -> float | None:
        """How likely the sentence ends here (novakit/brain/decide/turn.py). None: late, busy, off or not loaded."""
        box, done = {}, threading.Event()
        try:
            if not turn_mod.sentence(text) or self.config()["intent"] == "off" or \
                    not self._put(("turn", (text, box, done)), prio=URGENT):
                return None
            return box.get("p") if done.wait(timeout) else None
        except Exception:
            return None

    def ask_road(self, text: str, app: str = "") -> road_mod.Ask | None:
        """How hard this request is (novakit/brain/decide/road.py); returns at once. None: off or no words."""
        try:
            if not (text or "").strip() or self.config()["intent"] == "off":
                return None
            a = road_mod.Ask(text)
            if not self._put(("road", (a, text, app)), prio=URGENT):
                return None
            return a
        except Exception:
            return None

    def ask_step(self, text: str, app: str, view: str, commands=(), learned=(), said: str = "") -> StepAsk | None:
        """Which one step does all of this request (novakit/brain/decide/direct.py); returns at once. None: switched off."""
        try:
            cfg = self.config()
            if not (text or "").strip() or cfg["steps"] != "live" or not cfg["load_model"]:
                return None
            a = StepAsk(text, app)
            return a if self._put(("step", (a, view, commands, learned, said)), prio=URGENT) else None
        except Exception:
            return None

    def ask_choice(self, state: str, questions: dict, prio: int = URGENT) -> Choice | None:
        """{name: (the question, its options)} about a situation in words; returns at once. None: no model is wanted.
        prio NORMAL: after everything Nova's own turns ask."""
        try:
            if not self.config()["load_model"]:
                return None
            a = Choice()
            return a if self._put(("choose", (a, state, questions)), prio=prio) else None
        except Exception:
            return None

    def warm(self) -> bool:
        """Load the model and read the intent's system text now (startup), so the first question is quick."""
        try:
            if self.config()["load_model"]:
                return self._put(("warm", None))
        except Exception:
            pass
        return False

    # -- public, blocking (benchmarks and tests) -------------------------------------------------------------
    def intent(self, text: str, ctx: str = "", timeout: float = 120.0) -> dict | None:
        """The intent answer, waiting (benchmarks and tests): {"label", "p", "gap", "probs", "ms", ...}."""
        a = self.ask(text, ctx, where="bench")
        if a is None:
            return None
        a._written = True                        # a bench question is not a turn: nothing to log
        a._event.wait(timeout)
        return a.result

    def wait_idle(self, timeout: float = 60.0) -> bool:
        """Until the queue is empty and the last job finished (tests, benchmarks)."""
        t_end = time.time() + timeout
        while time.time() < t_end:
            if self._q.unfinished_tasks == 0:
                return True
            time.sleep(0.01)
        return False

    # -- worker ---------------------------------------------------------------------------------------------
    def _put(self, job, block=False, prio=NORMAL) -> bool:
        self._ensure_thread()
        try:
            self._q.put((prio, next(self._seq), job), block=block, timeout=5 if block else None)
            return True
        except queue.Full:
            return False

    def _ensure_thread(self):
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._work, name="nova-decider", daemon=True)
                self._thread.start()

    def _unload_if_loaded(self):
        if self.backend is not None:
            self._put(("unload", None))

    def _work(self):
        """The one local worker: jobs by priority, each one's model run through the shared gate (novakit/core/infer.py) at
        its own rank, so live speech decoding is never behind a decision or background job that has not started."""
        while True:
            prio, _n, (kind, arg) = self._q.get()
            try:
                if kind not in ("unload", "release"):
                    self._ready()                  # loading is not a run: it must not hold up hearing
                with infer.run(infer.DECISION if prio == URGENT else infer.BACKGROUND):
                    getattr(self, "_job_" + kind)(arg)
            except Exception as e:                 # never let a bad turn stop the worker
                self._say(f"  (local decider: {type(e).__name__} in {kind})")
            finally:
                self.last_used = self._now()
                self._q.task_done()

    # -- the jobs, one per kind, all on the worker thread ------------------------------------------------------
    def _job_intent(self, a):
        self._run_intent(a)

    def _job_warm(self, _):
        if self._ready() and self.config()["intent"] != "off":
            for ctx in intent_mod.COMMON_STATES:     # every question once, so the first real one is quick
                self._ask("intent", "Open Safari", ctx)
            self._ask("ended", "Open Safari")
            self._ask("road", "Open Safari")

    def _job_turn(self, arg):
        text, box, done = arg
        try:
            box["p"] = self._ask("ended", text)["probs"]["yes"] if self._ready() else None
        finally:
            done.set()

    def _job_road(self, arg):
        a, text, app = arg
        try:
            if self._ready():
                got = self._ask_many(("road", "past", "look", "see"), text, app)
                look = (got.get("look") or {}).get("probs", {})
                a.answer({**got["road"], "road": got["road"]["label"],
                          "past": (got.get("past") or {}).get("probs", {}).get("yes"),
                          "see": (got.get("see") or {}).get("probs", {}).get("yes"),
                          "look": sorted(look, key=lambda g: -look[g])[:LOOK_PICKS]})
        finally:
            a.answer(None)

    def _job_step(self, arg):
        a, view, commands, learned, said = arg
        try:
            if self._ready() and hasattr(self.backend, "choose"):      # only a model that picks from a list
                t0 = self._clock()
                seen = candidates(view)
                opts = direct.options(a.text, a.app, seen, direct.apps(), prune, short_line, commands, learned)
                p = self.backend.choose(direct.situation(a.text, a.app, said), direct.questions(opts))
                lean = (lambda what: self.handover.lean(a.app, what, len(seen))) if self.config()["learn"] else None
                got = direct.pick(p, opts, lean=lean)
                a.result = {**got, "app": a.app, "controls": len(seen), "near": direct.near(p["do"], opts, commands),
                            "keys": next((c["keys"] for c in commands if got["best"] == ("menu", c["path"])), ""),
                            "ms": round((self._clock() - t0) * 1000)}
        finally:
            a.done.set()

    def _job_choose(self, arg):
        a, state, questions = arg
        try:
            if self._ready() and hasattr(self.backend, "choose"):
                a.result = self.backend.choose(state, questions)
        finally:
            a.done.set()

    def _job_unload(self, _):
        if not self.config()["load_model"]:
            self._unload()

    def release_if_idle(self, idle_s: float, busy=lambda: False) -> bool:
        """Queue the release of the loaded model when nothing used it for idle_s seconds (0: never) and busy() is false.
        It is decided again on the worker, after everything queued before it. Returns at once; never raises."""
        try:
            if self.backend is None or not infer.idle_long_enough(self.last_used, self._now(), idle_s) or busy():
                return False
            return self._put(("release", (idle_s, busy)))
        except Exception:
            return False

    def _job_release(self, arg):
        idle_s, busy = arg
        if self.backend is None or self._q.unfinished_tasks > 1 or busy() \
                or not infer.idle_long_enough(self.last_used, self._now(), idle_s):
            return
        infer.unload(f"local decider {self.model_name}", self._unload, self._measure, self._say,
                     why=f"idle {self._now() - self.last_used:.0f} s", clock=self._clock)

    def _say(self, msg: str):
        if self.log:
            try:
                self.log(msg)
            except Exception:
                pass

    def _ready(self) -> bool:
        """Load the configured model if it is not loaded (on this thread). False when it is unavailable."""
        want = self.config()["load_model"]
        if not want:
            self.status = "off"
            return False
        if self.backend is not None and self.model_name == want:
            return True
        if self.backend is not None:
            self._unload()
        failed_at = self._failed.get(want)
        if failed_at is not None and time.time() - failed_at < (RETRY_MISSING_S if want in self._missing else RETRY_LOAD_S):
            return False
        self.status = "loading"
        t0, held = self._clock(), self._measure()
        try:
            be = self._factory(want)
            letters = []
            if not hasattr(be, "answer"):           # a plain language model: its questions are prompts
                letters = [(c, be.single_token(" " + c)) for c in LABELS]
        except ImportError as e:
            return self._fail(want, f"unavailable: MLX is not installed ({e.name or 'mlx_lm'})")
        except FileNotFoundError as e:
            told, self._failed[want] = want in self._missing, time.time()
            self._missing.add(want)
            return False if told else self._fail(want, f"unavailable: {e}")
        except Exception as e:
            return self._fail(want, f"unavailable: {type(e).__name__}: {str(e)[:120]}")
        self.backend, self.model_name = be, want
        self.questions = questions_mod.model_for(be, {c: i for c, i in letters if i is not None})
        self._failed.pop(want, None)
        self._missing.discard(want)
        self.load_ms = (self._clock() - t0) * 1000
        self.status = "ready"
        self._say(f"  (local decider: {want} ready in {self.load_ms:.0f} ms, took {infer.describe(max(0, self._measure() - held))})")
        return True

    def _fail(self, want: str, why: str) -> bool:
        self._failed[want] = time.time()
        self.status = why
        self._say(f"  (local decider {why}; Nova carries on without it)")
        return False

    def _unload(self):
        be, self.backend = self.backend, None
        self.questions = None
        self.model_name = ""
        self.status = "idle"
        if be is not None:
            try:
                be.close()
            except Exception:
                pass

    # -- the questions ----------------------------------------------------------------------------------------
    def _ask(self, question: str, text: str, context: str = "") -> dict:
        """{"label", "p", "gap", "probs", "ms"} for one question of novakit/brain/decide/questions.py."""
        t0 = self._clock()
        return _ranked(self.questions.answer(question, text, context), self._clock() - t0)

    def _ask_many(self, questions, text: str, context: str = "") -> dict:
        """_ask for several questions about the same words, in one pass where the model can (the first is always answered)."""
        t0 = self._clock()
        many = getattr(self.questions, "answer_many", None)
        got = many(questions, text, context) if many else {questions[0]: self.questions.answer(questions[0], text, context)}
        return {q: _ranked(p, self._clock() - t0) for q, p in got.items()}

    def _run_intent(self, a: IntentAsk):
        if self.config()["intent"] == "off":
            a.answer({"status": "off"})
            return
        try:
            out = {"status": "ok", "model": self.model_name, **self._ask("intent", a.text, a.ctx)} if self._ready() \
                else {"status": self.status}
        except Exception as e:
            out = {"status": f"error: {type(e).__name__}"}
        a.answer(out)

    def _write_intent(self, a: IntentAsk):
        cfg = self.config()
        try:
            shadow_log.append(shadow_log.intent_record(a, cfg["intent_model"]), cfg["log_bytes"], self._log_path)
        except Exception as e:
            self._say(f"  (local decider: the shadow log could not be written: {type(e).__name__})")
