"""The local decider: a small model on this Mac (MLX) that makes the router's decision, phase 1 of moving the router
off the cloud. For now it runs only in shadow (decider.mode): beside the cloud router, on the same inputs, never
changing what Nova does; both answers go to the shadow log (novakit/brain/decide/shadow.py), to measure agreement
and speed and to teach it later with the cloud router as teacher.

How it stays fast:
- Prefix cache. The prompt is ordered stable part first: the system text, then the front app, its named actions
  and the window view, and the request last. The system text is read into a KV cache once per model and reused
  every turn; the app and view part is read when the view for the turn is known (speech start: prepare()), so
  when the request arrives only a few dozen tokens remain. Caches are copied (copy.deepcopy), never trimmed.
- Scoring, not generation. One forward pass ending at "Answer:", then a softmax over the valid one-token labels
  only: the road (act, model or think) and, when the request clicks a visible control, the element: candidates
  pruned by a cheap word match to at most MAX_CANDIDATES, relabelled A, B, C... Each answer has a label, its
  probability, the gap to the second and the milliseconds it took.

The intent question (decider.intent, novakit/brain/decide/intent.py): the same model and worker answer what a short
utterance is (stop, yes, no, sleep, command, question, other) in one pass on its own cached system text, about 40
ms with the 4B model. ask() queues it ahead of everything else and returns at once; the caller waits at most a
moment (IntentAsk.wait) and carries on without it when the answer is late. Reading a window view into the cache
gives way to a waiting intent between chunks.

Threads: one worker thread owns the model; every MLX call happens there. prepare(), shadow() and ask() only queue
work and never wait, raise or block the caller. When mlx_lm or the weights are missing it reports itself unavailable
(status) and Nova carries on exactly as before. The model loads lazily, on the first job, and only from files
already on this Mac: it never downloads.
"""
from __future__ import annotations

import copy
import hashlib
import itertools
import math
import os
import queue
import re
import threading
import time
from pathlib import Path

from novakit.brain.decide import d1, direct, handover
from novakit.brain.decide import intent as intent_mod
from novakit.brain.decide import questions as questions_mod
from novakit.brain.decide import turn as turn_mod
from novakit.brain.decide import road as road_mod
from novakit.brain.decide import router as router_mod
from novakit.brain.decide import shadow as shadow_log
from novakit.settings import decider as decider_settings
try:
    from novakit.hands import axmatch     # words() and the word-match scoring that prunes candidates
except Exception:                         # no Accessibility framework (never on a Mac): plain word match below
    axmatch = None

ROADS = ("act", "model", "think")
MAX_CANDIDATES = 40
SHORT_NAME = 32               # characters of a candidate's name in the element question
LABELS = tuple("ABCDEFGHIJKLMNOPQRSTUVWXYZ") + tuple("abcdefghijklmnopqrstuvwxyz")
QUEUE_MAX = 8
RETRY_MISSING_S = 5.0         # a model that is not downloaded yet: setup may be fetching it
RETRY_LOAD_S = 300.0          # a failed load is tried again after this long, or at once for another model
ONE_PASS = 96                 # a suffix up to this many tokens is read in one forward pass
FEED_CHUNK = 48               # tokens read between checks for a waiting intent question (256 took up to 1 s on 4B)
URGENT, NORMAL = 0, 1         # queue priorities: the intent question goes first

SYSTEM = """You route one spoken request on a Mac to one of three roads.
act: the WHOLE request is done right away by at most 4 steps from the named actions below and/or clicks, keys
  or typing on controls visible in the window view (ids like e12 or w5). No reading, judging or answering needed.
model: anything else: several steps, finding or reading something, writing, answering a question, chatting,
  anything about earlier conversation ("it", "that"), sending, deleting, buying or posting, or when unsure.
think: a hard question that needs careful reasoning, planning, maths or a weighed decision.
Answer with one word: act, model or think. When a question lists candidates, answer with one candidate's letter.

Examples:
Request: archive this -> act
Request: make it bold -> act
Request: scroll down a bit -> act
Request: open the second tab -> act
Request: go to the next slide -> act
Request: send it to Sam -> model
Request: delete these files -> model
Request: post that in the channel -> model
Request: find the cheapest flight to Paris -> model
Request: fix the typo in the first paragraph -> model
Request: open my last email and summarise it -> model
Request: plan my week carefully around these three deadlines -> think
Request: work out whether renting or buying is better for me -> think"""

_LINE = re.compile(r"^([A-Za-z]{1,2}\d+)\s+(\S+)\s*(.*)$")


# ------------------------------------------------------------------------------------------------ prompt parts
def view_text(app: str, view: str, actions: list[dict]) -> str:
    """The stable middle of the prompt: front app, named actions, window view (cut as the cloud router cuts it)."""
    rows = [f"- {a.get('name')}: {a.get('when')}" + (" (takes text)" if a.get("takes_text") else "")
            for a in actions or [] if isinstance(a, dict)]
    return (f"Front app: {app or 'unknown'}\n"
            + ("Named actions:\n" + "\n".join(rows) + "\n" if rows else "No named actions here.\n")
            + ("Window view:\n" + (view or "")[:router_mod.MAX_VIEW_CHARS] + "\n" if view else "No window view.\n"))


def prefix_key(model: str, app: str, view: str, actions: list[dict]) -> str:
    return hashlib.sha1((model + "\x00" + view_text(app, view, actions)).encode("utf-8", "replace")).hexdigest()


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


def _words(text: str) -> list[str]:
    if axmatch is not None:
        return axmatch.words(text)
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def prune(request: str, cands: list[dict], limit: int = MAX_CANDIDATES) -> list[dict]:
    """At most `limit` candidates, the best word matches for the request first chosen, then kept in reading order."""
    if len(cands) <= limit:
        return list(cands)
    toks = _words(request)
    roles = None
    if axmatch is not None:
        for t in toks:
            if t in axmatch.ROLE_WORDS:
                roles = (roles or set()) | axmatch.ROLE_WORDS[t]
        content = [t for t in toks if t not in axmatch.STOP and t not in axmatch.ORDINALS and t not in axmatch.ROLE_WORDS]
    else:
        content = toks

    def score(c):
        if axmatch is not None:
            return axmatch.score_candidate(content, roles, c)
        cw = set(_words(c.get("title", "")))
        return sum(1 for w in content if w in cw) / max(1, len(content))
    ranked = sorted(range(len(cands)), key=lambda i: (-score(cands[i]), i))[:limit]
    return [cands[i] for i in sorted(ranked)]


def softmax_pick(labels: list[str], logits: list[float]) -> dict:
    """{"label", "p", "gap", "probs"} from the logits of the valid labels only."""
    top = max(logits)
    ex = [math.exp(x - top) for x in logits]
    tot = sum(ex)
    probs = [e / tot for e in ex]
    order = sorted(range(len(labels)), key=lambda i: -probs[i])
    best = order[0]
    second = probs[order[1]] if len(order) > 1 else 0.0
    return {"label": labels[best], "p": round(probs[best], 4), "gap": round(probs[best] - second, 4),
            "probs": {labels[i]: round(probs[i], 4) for i in range(len(labels))}}


def cloud_click_id(steps) -> str | None:
    """The id of the first visible control the cloud router's steps click, if any."""
    for s in steps or []:
        if isinstance(s, dict) and s.get("do") in ("click", "double_click") and s.get("id"):
            return str(s["id"])
    return None


# ------------------------------------------------------------------------------------------------ MLX backend
class MLXBackend:
    """mlx-lm behind the few calls the decider needs. Built and used only on the decider's worker thread."""

    def __init__(self, name: str):
        import mlx.core as mx                                  # heavy and optional: loaded on the worker only
        from mlx_lm import load
        from mlx_lm.models.cache import make_prompt_cache
        self.mx, self._make_cache = mx, make_prompt_cache
        self.name = name
        self.model, self.tok = load(local_model_path(name))
        self._last = None

    def chat_parts(self, system: str) -> tuple[str, str]:
        """(text before the user's words, text after them up to where the answer starts), thinking off."""
        mark = "\x00BODY\x00"
        msgs = [{"role": "system", "content": system}, {"role": "user", "content": mark}]
        try:
            full = self.tok.apply_chat_template(msgs, add_generation_prompt=True, tokenize=False,
                                                enable_thinking=False)
        except Exception:
            full = None
        if not isinstance(full, str) or mark not in full:
            return system + "\n\n", "\n"
        head, tail = full.split(mark, 1)
        return head, tail

    def encode(self, text: str) -> list[int]:
        return list(self.tok.encode(text, add_special_tokens=False))

    def single_token(self, text: str) -> int | None:
        ids = self.encode(text)
        return ids[0] if len(ids) == 1 else None

    def new_cache(self):
        return self._make_cache(self.model)

    def copy(self, cache):
        return copy.deepcopy(cache)

    def feed(self, tokens: list[int], cache, chunk: int = 512):
        """Read tokens into the cache without computing the output layer (as mlx_lm.generate prefills)."""
        mx = self.mx
        toks = list(tokens)
        while toks:
            n = min(chunk, len(toks))
            self.model(mx.array(toks[:n])[None], cache=cache)
            mx.eval([c.state for c in cache])
            toks = toks[n:]

    def logits(self, tokens: list[int], cache, ids: list[int]) -> list[float]:
        """Read tokens; the last position's logits at `ids`, as plain floats."""
        mx = self.mx
        if len(tokens) > ONE_PASS:
            self.feed(tokens[:-1], cache)
            tokens = tokens[-1:]
        out = self.model(mx.array(tokens)[None], cache=cache)     # a short suffix in one pass (half the time)
        row = out[0, -1, :].astype(mx.float32)
        picked = row[mx.array(ids)]
        mx.eval(picked)
        return [float(x) for x in picked.tolist()]

    def end_odds(self, tokens: list[int], cache, ends) -> float:
        """Read tokens; how likely the next token is one whose text matches `ends`, 0 to 1."""
        mx = self.mx
        row = mx.softmax(self.model(mx.array(tokens)[None], cache=cache)[0, -1, :].astype(mx.float32))
        if getattr(self, "_ends", None) is None:
            n = row.shape[0]
            texts = (self.tok.decode([i]) or "" for i in range(n))
            self._ends = mx.array([bool(ends.match(t)) or t in ("<|im_end|>", "<|endoftext|>") for t in texts])
        return float(mx.sum(mx.where(self._ends, row, 0)).item())

    def close(self):
        self.model = self.tok = None
        try:
            self.mx.clear_cache()
        except Exception:
            pass


def open_model(name: str):
    """The one place that says which code runs a model: d1 answers Nova's questions itself (novakit/brain/decide/d1.py); any
    other MLX language model is asked with prompts."""
    folder = local_model_path(name)
    return d1.D1(folder) if d1.is_d1(folder) else MLXBackend(name)


def local_model_path(name: str) -> str:
    """A folder on this Mac, setup's copy, or the downloaded copy of a Hugging Face repo. Never downloads: a missing
    model raises FileNotFoundError."""
    if name == d1.REPO and d1.installed():
        return str(d1.DIR)
    p = os.path.expanduser(name)
    if name.startswith(("/", "~")):
        if os.path.isdir(p):
            return p
        raise FileNotFoundError(f"no folder {name}")
    from huggingface_hub import snapshot_download             # third-party, with mlx_lm
    try:
        return snapshot_download(name, local_files_only=True)
    except Exception as e:
        raise FileNotFoundError(f"{name} is not downloaded ({type(e).__name__})") from None


LOOK_PICKS = 3                      # the most groups of the person's words kept from look


def _ranked(probs: dict, secs: float) -> dict:
    ranked = sorted(probs.items(), key=lambda kv: -kv[1])
    return {"label": ranked[0][0], "p": round(ranked[0][1], 4), "gap": round(ranked[0][1] - ranked[1][1], 4),
            "probs": {k: round(v, 4) for k, v in probs.items()}, "ms": round(secs * 1000, 1)}


# ------------------------------------------------------------------------------------------------ the decider
class _Yield(Exception):
    """Reading a window view stopped for a waiting intent question."""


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


class StepAsk:
    """One request put to the model for a single step. wait() gives direct.pick's answer, or None: late or not loaded."""

    def __init__(self, text: str, app: str):
        self.text, self.app, self.result, self.done = text, app, None, threading.Event()

    def wait(self, timeout: float = 1.0) -> dict | None:
        return self.result if self.done.wait(timeout) else None


class Choice:
    """Questions with options put to the model. wait() gives {name: {option: probability}}, or None: late or not loaded."""

    def __init__(self):
        self.result, self.done = None, threading.Event()

    def wait(self, timeout: float = 1.0) -> dict | None:
        return self.result if self.done.wait(timeout) else None


class LocalDecider:
    """Queue-backed local decisions. prepare() and shadow() never block or raise; decide() waits (bench, tests)."""

    def __init__(self, settings=None, log=None, backend_factory=None, log_path=None, clock=time.perf_counter):
        self.settings, self.log = settings, log
        self._factory = backend_factory or open_model
        self._log_path = log_path
        self.handover = handover.Handover(Path(log_path).parent / "handover.json" if log_path else None)
        self._clock = clock
        self._q: queue.PriorityQueue = queue.PriorityQueue(maxsize=QUEUE_MAX)
        self._seq = itertools.count()
        self._urgent = 0              # intent questions queued and not yet started
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._pending_prepare = None
        self.backend = None
        self.model_name = ""
        self.status = "idle"          # idle | loading | ready | unavailable: why
        self._failed: dict[str, float] = {}
        self._missing: set[str] = set()       # not downloaded yet
        self._sys = None              # (system cache, token count) for the loaded model
        self._parts = ("", "")
        self._labels: dict = {}
        self.questions = None         # the loaded model behind its questions (novakit/brain/decide/questions.py)
        self._prefix = None           # (key, cache, tokens, ms) for the latest app and view
        self.load_ms = None

    # -- settings ----------------------------------------------------------------------------------------
    def config(self) -> dict:
        return decider_settings.config(self.settings)

    def enabled(self) -> bool:
        try:
            return self.config()["mode"] != "off"
        except Exception:
            return False

    def intent_mode(self) -> str:
        try:
            return self.config()["intent"]
        except Exception:
            return "off"

    def _road_model_ok(self, cfg: dict) -> bool:
        """The router comparison runs only on the loaded model: when the intent uses another one, it waits."""
        return cfg["mode"] != "off" and cfg["load_model"] == cfg["model"]

    # -- public, non-blocking -----------------------------------------------------------------------------
    def prepare(self, app: str, view: str, actions: list[dict]) -> bool:
        """Read the stable prefix (app, named actions, window view) into a cache in the background, so the
        decision on the coming request is quick. Coalesced: only the latest view is read. Never raises."""
        try:
            cfg = self.config()
            if cfg["mode"] == "off":
                self._unload_if_loaded()
                return False
            if not cfg["early_prefill"] or not view or not self._road_model_ok(cfg):
                return False
            if cfg["intent"] == "live" and cfg["mode"] == "shadow":
                return False       # speech start is when the intent question comes; a shadow road need not be ready
            with self._lock:
                queued = self._pending_prepare is not None
                self._pending_prepare = (app or "", view or "", list(actions or []))
            if not queued:
                return self._put(("prepare", None))
            return True
        except Exception:
            return False

    def shadow(self, text: str, app: str, view: str, actions: list[dict], cloud: dict) -> bool:
        """Make the same decision as the cloud router in the background and log both. Never raises."""
        try:
            cfg = self.config()
            if cfg["mode"] != "shadow":
                self._unload_if_loaded()
                return False
            if not self._road_model_ok(cfg):
                return False
            job = {"text": text or "", "app": app or "", "view": view or "", "actions": list(actions or []),
                   "cloud": dict(cloud or {}), "t": time.time()}
            if self._put(("shadow", job)):
                return True
            self._write(job, None, "busy: the local model still had work queued", cfg)
            return False
        except Exception:
            return False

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
            with self._lock:
                self._urgent += 1
            if not self._put(("intent", a), prio=URGENT):
                with self._lock:
                    self._urgent -= 1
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
    def decide(self, text: str, app: str, view: str, actions: list[dict], click_id: str | None = None,
               timeout: float = 120.0) -> dict | None:
        """The local decision on the worker thread: {"road", "element", "status", ...}, or None on timeout."""
        box: dict = {}
        done = threading.Event()
        if not self._put(("decide", (text, app, view, list(actions or []), click_id, box, done)), block=True):
            return None
        return box.get("out") if done.wait(timeout) else None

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
        while True:
            _prio, _n, (kind, arg) = self._q.get()
            try:
                if kind == "intent":
                    with self._lock:
                        self._urgent -= 1
                    self._run_intent(arg)
                elif kind == "warm":
                    if self._ready() and self.config()["intent"] != "off":
                        for ctx in intent_mod.COMMON_STATES:     # every question once, so the first real one is quick
                            self._ask("intent", "Open Safari", ctx)
                        self._ask("ended", "Open Safari")
                        self._ask("road", "Open Safari")
                elif kind == "turn":
                    text, box, done = arg
                    try:
                        box["p"] = self._ask("ended", text)["probs"]["yes"] if self._ready() else None
                    finally:
                        done.set()
                elif kind == "road":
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
                elif kind == "step":
                    a, view, commands, learned, said = arg
                    try:
                        if self._ready() and hasattr(self.backend, "choose"):      # only a model that picks from a list
                            t0 = self._clock()
                            seen = candidates(view)
                            opts = direct.options(a.text, a.app, seen, direct.apps(), prune, short_line, commands, learned)
                            p = self.backend.choose(direct.situation(a.text, a.app, said), direct.questions(opts))
                            learn = self.config()["learn"]
                            got = direct.pick(p, opts, lean=(lambda what: self.handover.lean(a.app, what, len(seen))) if learn else None)
                            a.result = {**got, "app": a.app, "controls": len(seen), "near": direct.near(p["do"], opts, commands),
                                        "keys": next((c["keys"] for c in commands if got["best"] == ("menu", c["path"])), ""),
                                        "ms": round((self._clock() - t0) * 1000)}
                    finally:
                        a.done.set()
                elif kind == "choose":
                    a, state, questions = arg
                    try:
                        if self._ready() and hasattr(self.backend, "choose"):
                            a.result = self.backend.choose(state, questions)
                    finally:
                        a.done.set()
                elif kind == "unload":
                    if not self.config()["load_model"]:
                        self._unload()
                elif kind == "prepare":
                    with self._lock:
                        pending, self._pending_prepare = self._pending_prepare, None
                    if pending and self._road_model_ok(self.config()) and self._ready() and self._sys[0] is not None:
                        try:
                            self._prefix_for(*pending, yield_to_intent=True)
                        except _Yield:
                            pass                   # read again by the shadow decision, after the intent
                elif kind == "shadow":
                    try:
                        self._run_shadow(arg)
                    except _Yield:
                        if not self._put(("shadow", arg)):
                            self._write(arg, None, "busy: the local model still had work queued", self.config())
                elif kind == "decide":
                    text, app, view, actions, click_id, box, done = arg
                    try:
                        box["out"] = self._decide(text, app, view, actions, click_id) if self._ready() else \
                            {"status": self.status}
                    finally:
                        done.set()
            except Exception as e:                 # never let a bad turn stop the worker
                self._say(f"  (local decider: {type(e).__name__} in {kind})")
            finally:
                self._q.task_done()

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
        t0 = self._clock()
        try:
            be = self._factory(want)
            head = tail = ""
            labels, letters, sys_ids, cache = {}, [], [], None
            if not hasattr(be, "answer"):           # a plain language model: its questions are prompts
                head, tail = be.chat_parts(SYSTEM)
                labels = {r: be.single_token(" " + r) for r in ROADS}
                letters = [(c, be.single_token(" " + c)) for c in LABELS]
                if any(v is None for v in labels.values()) or len(set(labels.values())) != len(ROADS):
                    raise ValueError("the road words are not single tokens for this model")
                sys_ids = be.encode(head)
                cache = be.new_cache()
                be.feed(sys_ids, cache)
        except ImportError as e:
            return self._fail(want, f"unavailable: MLX is not installed ({e.name or 'mlx_lm'})")
        except FileNotFoundError as e:
            told, self._failed[want] = want in self._missing, time.time()
            self._missing.add(want)
            return False if told else self._fail(want, f"unavailable: {e}")
        except Exception as e:
            return self._fail(want, f"unavailable: {type(e).__name__}: {str(e)[:120]}")
        self.backend, self.model_name = be, want
        self._parts = (head, tail)
        self._labels = {"roads": labels, "letters": [(c, i) for c, i in letters if i is not None]}
        self._sys = (cache, len(sys_ids))
        self.questions = questions_mod.model_for(be, dict(self._labels["letters"]))
        self._prefix = None
        self._failed.pop(want, None)
        self._missing.discard(want)
        self.load_ms = (self._clock() - t0) * 1000
        self.status = "ready"
        self._say(f"  (local decider: {want} ready in {self.load_ms:.0f} ms)")
        return True

    def _fail(self, want: str, why: str) -> bool:
        self._failed[want] = time.time()
        self.status = why
        self._say(f"  (local decider {why}; Nova carries on without it)")
        return False

    def _unload(self):
        be, self.backend = self.backend, None
        self._sys = self._prefix = self.questions = None
        self.model_name = ""
        self.status = "idle"
        if be is not None:
            try:
                be.close()
            except Exception:
                pass

    def _prefix_for(self, app: str, view: str, actions: list[dict], yield_to_intent: bool = False) -> tuple:
        """(cache, tokens, ms, was_ready) for this app and view: the kept one when it matches, else built now.
        A long view is read in chunks; between them a waiting intent question goes first (raises _Yield)."""
        key = prefix_key(self.model_name, app, view, actions)
        if self._prefix is not None and self._prefix[0] == key:
            return self._prefix[1], self._prefix[2], self._prefix[3], True
        be = self.backend
        t0 = self._clock()
        cache = be.copy(self._sys[0])
        ids = be.encode(view_text(app, view, actions))
        for i in range(0, len(ids), FEED_CHUNK):
            if yield_to_intent and self._urgent > 0:
                raise _Yield()
            be.feed(ids[i:i + FEED_CHUNK], cache)
        ms = (self._clock() - t0) * 1000
        self._prefix = (key, cache, self._sys[1] + len(ids), ms)
        return cache, self._prefix[2], ms, False

    def _decide(self, text: str, app: str, view: str, actions: list[dict], click_id: str | None,
                yield_to_intent: bool = False) -> dict:
        be = self.backend
        if self._sys[0] is None:
            return {"status": "this model is not compared with the cloud router"}
        _head, tail = self._parts
        pcache, ptoks, pms, was_ready = self._prefix_for(app, view, actions, yield_to_intent)
        t0 = self._clock()
        req = be.copy(pcache)
        req_ids = be.encode(f"Request: {text}\n")
        be.feed(req_ids, req)
        road_ids = be.encode("Which road: act, model or think?" + tail + "Answer:")
        roads = self._labels["roads"]
        pick = softmax_pick(list(ROADS), be.logits(road_ids, be.copy(req), [roads[r] for r in ROADS]))
        road_ms = (self._clock() - t0) * 1000
        out = {"status": "ok", "model": self.model_name, "road": pick["label"], "p": pick["p"], "gap": pick["gap"],
               "probs": pick["probs"], "ms": round(road_ms, 1), "prefix_ready": was_ready,
               "prefix_ms": round(pms, 1), "prefix_tokens": ptoks,
               "suffix_tokens": len(req_ids) + len(road_ids)}
        if click_id:
            out["element"] = self._element(text, view, click_id, req)
        return out

    def _element(self, text: str, view: str, click_id: str, req_cache) -> dict:
        be = self.backend
        _head, tail = self._parts
        t0 = self._clock()
        letters = self._labels["letters"]
        cands = prune(text, candidates(view), min(MAX_CANDIDATES, len(letters)))
        if not cands:
            return {"cloud_id": click_id, "id": None, "candidates": 0, "in_candidates": False}
        lines = [f"{letters[i][0]}: {short_line(c)}" for i, c in enumerate(cands)]
        ids = be.encode("Candidates for the control the request clicks:\n" + "\n".join(lines)
                        + "\nWhich candidate does the request click? Answer with its letter." + tail + "Answer:")
        labs = [letters[i][0] for i in range(len(cands))]
        pick = softmax_pick(labs, be.logits(ids, req_cache, [letters[i][1] for i in range(len(cands))]))
        chosen = cands[labs.index(pick["label"])]["id"]
        return {"cloud_id": click_id, "id": chosen, "p": pick["p"], "gap": pick["gap"],
                "ms": round((self._clock() - t0) * 1000, 1), "candidates": len(cands),
                "in_candidates": any(c["id"] == click_id for c in cands), "suffix_tokens": len(ids)}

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

    def _run_shadow(self, job: dict):
        cfg = self.config()
        if cfg["mode"] != "shadow" or not self._road_model_ok(cfg):
            return
        local = None
        if self._ready():
            click = cloud_click_id(job["cloud"].get("steps")) if job["cloud"].get("route") == "act" else None
            try:
                local = self._decide(job["text"], job["app"], job["view"], job["actions"], click,
                                     yield_to_intent=True)
            except _Yield:
                raise                                  # queued again, after the intent question
            except Exception as e:
                local = {"status": f"error: {type(e).__name__}"}
        self._write(job, local, None if local is not None else self.status, cfg)

    def _write(self, job: dict, local: dict | None, status: str | None, cfg: dict):
        try:
            shadow_log.append(shadow_log.record(job, local, status, cfg["model"]), cfg["log_bytes"],
                              self._log_path)
        except Exception as e:
            self._say(f"  (local decider: the shadow log could not be written: {type(e).__name__})")
