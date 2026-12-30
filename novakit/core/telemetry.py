"""Anonymous reports of what breaks, sent to PostHog. Off unless telemetry.enabled is on and a project key exists:
without both nothing is queued and nothing touches the network.

    emit("nova_turn", outcome="done", path="model")      # no-op until start() was called
    error("speech", exc)                                  # only the exception's class name is kept

Every event and field is declared in EVENTS with a type: a choice from a fixed list, a number, a flag or an exception
(sent as its class name). An unknown event, an unknown field or a value of the wrong type is dropped, so free text
(words, titles, paths, keys) cannot be sent. The list is also in docs/anonymous-reports.md, and a test compares them.

Sending is one plain HTTPS POST to PostHog's /batch/ endpoint on a background thread, from a small queue in memory
(oldest dropped first), with a short timeout and a growing wait while it fails. Nothing here ever raises into Nova."""
from __future__ import annotations

import math
import os
import platform
import re
import threading
import uuid
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from novakit.core import paths

BUILT_IN_KEY = "phc_yPQE36dJwEkFfR559pjWtHLuUoMeAvwVRjpKrSSKzUz5"   # Nova's PostHog project: a public key that can only send
DEFAULT_HOST = "https://us.i.posthog.com"                          # the project lives in PostHog's US region
ENV_KEY, ENV_HOST = "NOVA_POSTHOG_KEY", "NOVA_POSTHOG_HOST"
QUEUE_MAX = 200
BATCH_MAX = 50
INTERVAL_S = 30.0
BACKOFF_MAX_S = 3600.0
TIMEOUT_S = 5.0

# ------------------------------------------------------------------ the allow-list
NUMBER, FLAG, EXCEPTION = "number", "flag", "exception"
_CLASS_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_VERSION = re.compile(r"\d{1,4}(\.\d{1,4}){0,3}")
_INSTALL_ID = re.compile(r"[0-9a-f]{32}")

EVENTS: dict[str, dict[str, object]] = {     # event -> field -> NUMBER, FLAG, EXCEPTION or the tuple of choices
    "nova_started": {},
    "nova_turn": {"outcome": ("done", "failed", "handed", "shown", "refused", "asked", "stopped"),
                  "path": ("local_step", "light_chat", "model", "guide")},
    "nova_first_sound": {"first_sound_ms": NUMBER, "model_ms": NUMBER, "voice_ms": NUMBER},
    "nova_error": {"where": ("speech", "model"), "error_type": EXCEPTION},
    "nova_crash": {"where": ("main", "thread"), "error_type": EXCEPTION},
    "nova_memory_guard": {"action": ("freed", "restart"), "memory_mb": NUMBER, "limit_mb": NUMBER},
    "nova_audio_restart": {"reason": ("stopped", "silent"), "echo_cancel": FLAG},
}


def _clean(kind, value):
    """The value as it may be sent, or None (dropped)."""
    if kind == NUMBER:
        ok = type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1e9
        return int(round(value)) if ok else None
    if kind == FLAG:
        return value if type(value) is bool else None
    if kind == EXCEPTION:                    # an exception or its class, never a string
        cls = value if isinstance(value, type) else type(value)
        name = cls.__name__ if issubclass(cls, BaseException) else ""
        return name if _CLASS_NAME.fullmatch(name) else None
    return value if type(value) is str and value in kind else None


def clean(event: str, fields: dict) -> dict | None:
    """The fields of an event that are on the allow-list and of the right type; None for an unknown event."""
    spec = EVENTS.get(event)
    if spec is None:
        return None
    out = {k: _clean(spec[k], v) for k, v in fields.items() if k in spec}
    return {k: v for k, v in out.items() if v is not None}


def destination(settings, env=None) -> tuple[str, str] | None:
    """(key, host) when reports may be sent, else None. Settings win over the environment, then the built-in key."""
    env = os.environ if env is None else env
    cfg = settings.get("telemetry") or {}
    if cfg.get("enabled") is not True:
        return None
    key = str(cfg.get("posthog_key") or env.get(ENV_KEY) or BUILT_IN_KEY).strip()
    host = str(cfg.get("host") or env.get(ENV_HOST) or DEFAULT_HOST).strip().rstrip("/")
    return (key, host) if key and host.startswith("https://") else None


def _post(url: str, body: dict) -> int:
    import requests                          # loaded only when something is really sent
    return requests.post(url, json=body, timeout=TIMEOUT_S, allow_redirects=False,
                         headers={"User-Agent": f"Nova/{paths.version()}"}).status_code


class Telemetry:
    def __init__(self, settings: Callable, folder: Path | None = None, post: Callable = _post, env=None):
        self.settings, self.folder, self.post, self.env = settings, folder, post, env
        self.queue: deque = deque(maxlen=QUEUE_MAX)
        self.failures = 0
        self._id = ""
        self._lock = threading.Lock()        # the queue
        self._sending = threading.Lock()     # one send at a time
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    def _destination(self) -> tuple[str, str] | None:
        return destination(self.settings(), self.env)

    def emit(self, event: str, **fields) -> None:
        try:
            props = clean(event, fields)
            if props is None or self._destination() is None:
                return
            with self._lock:
                self.queue.append({"event": event, "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                   "properties": props})
                if self._thread is None:
                    self._thread = threading.Thread(target=self._run, name="telemetry", daemon=True)
                    self._thread.start()
            if len(self.queue) >= BATCH_MAX and not self.failures:
                self._wake.set()
        except Exception:
            pass

    def delay(self) -> float:
        return min(INTERVAL_S * 2 ** self.failures, BACKOFF_MAX_S)

    def _run(self) -> None:
        while True:
            self._wake.wait(self.delay())
            self._wake.clear()
            self.send()

    def install_id(self) -> str:
        """A random id kept in Nova's data folder: nothing about the Mac goes into it."""
        if not self._id:
            path = Path(self.folder or paths.DATA) / "telemetry_id"
            try:
                saved = path.read_text().strip()
            except OSError:
                saved = ""
            if not _INSTALL_ID.fullmatch(saved):
                saved = uuid.uuid4().hex
                try:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.touch(mode=0o600)
                    path.write_text(saved)
                except OSError:
                    pass                     # a new id next start
            self._id = saved
        return self._id

    def _common(self) -> dict:
        versions = {"nova_version": paths.version(), "macos_version": platform.mac_ver()[0]}
        return {"distinct_id": self.install_id(), "$process_person_profile": False, "$geoip_disable": True,
                **{k: v for k, v in versions.items() if _VERSION.fullmatch(v)}}

    def send(self) -> None:
        """One batch. A failure puts it back at the front (the oldest are dropped when the queue is full)."""
        with self._sending:
            batch: list = []
            try:
                to = self._destination()
                with self._lock:
                    if to is None:           # turned off since: what waited is thrown away
                        self.queue.clear()
                        return
                    batch = [self.queue.popleft() for _ in range(min(BATCH_MAX, len(self.queue)))]
                if not batch:
                    return
                common = self._common()
                status = self.post(f"{to[1]}/batch/", {
                    "api_key": to[0], "batch": [{**e, "properties": {**e["properties"], **common}} for e in batch]})
                if status == 429 or status >= 500:
                    raise OSError(status)    # any other refusal would be refused again: the batch is let go
                self.failures = 0
            except Exception:
                self.failures = min(self.failures + 1, 10)
                with self._lock:
                    room = QUEUE_MAX - len(self.queue)
                    self.queue.extendleft(reversed(batch[-room:] if room else []))

    def flush(self, timeout: float) -> None:
        """Send what waits, giving up after timeout seconds: before Nova exits."""
        try:
            t = threading.Thread(target=self.send, name="telemetry-flush", daemon=True)
            t.start()
            t.join(timeout)
        except Exception:
            pass


# ------------------------------------------------------------------ the one Nova uses
_current: Telemetry | None = None


def start(settings: Callable) -> None:
    """Called once by Nova's process: settings() gives the settings as they are now."""
    global _current
    _current = Telemetry(settings)


def emit(event: str, **fields) -> None:
    if _current is not None:
        _current.emit(event, **fields)


def error(where: str, exc) -> None:
    emit("nova_error", where=where, error_type=exc)


def flush(timeout: float = 2.0) -> None:
    if _current is not None:
        _current.flush(timeout)


def crash(where: str, exc) -> None:
    """A crash: noted and sent at once, since the process is about to end."""
    emit("nova_crash", where=where, error_type=exc)
    flush()


def watch_threads() -> None:
    """Note an error that ends a thread, then handle it as before."""
    before = threading.excepthook

    def hook(args):
        if args.exc_type is not SystemExit:
            emit("nova_crash", where="thread", error_type=args.exc_type)
        before(args)
    threading.excepthook = hook
