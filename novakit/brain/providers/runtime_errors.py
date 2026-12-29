"""Key, credit and connection errors while Nova runs, said once in plain words with the fix.

keydoctor.py judges a key during setup. This turns the errors the brain, the decision model, the cloud voice and
Live raise at runtime into the same verdicts (keydoctor.classify on the status and the company's own words), then
into one spoken sentence with the fix:

    "My OpenRouter key was refused. Open Settings to fix it"
    "Your OpenAI account is out of credit. Add credit at platform.openai.com/settings/organization/billing"
    "I'm offline. Ask me again when the internet is back"

The sentence has no final period: nova.problem() adds it when it speaks.

TRACKER keeps two things across the surfaces, so they agree:
- a hold: after a refused key, no credit or an unserved country, that provider is not called again for
  HOLD_S (ten minutes). The hold ends early when the key changes (saved again in Settings) or on clear().
- what was said: one sentence is spoken once per HOLD_S, even when the brain and the decision both hit it.

A connection problem (offline, or the company's servers failing) ends as soon as any call to that company works:
TRACKER.succeeded(vendor, kind) tells its listeners (Nova.model_ok), which clear the problems with that cause. A
key, credit or country problem ends only on a success of the same kind of call ("brain", "decide", "voice",
"live") or a key change. While Nova shows an offline problem it also checks the connection with a plain TCP
connect to the company's host (probe_target, can_connect: no API call, no cost).

Background jobs (the proactive engine, look-ups of times, warm-up, memory reflection, the fast check) ask
TRACKER.deferred() before a paid call and skip it while it names a reason: a hold, or "no connection" that was seen
less than a back-off ago (DOWN_BASE_S, doubling to DOWN_MAX_S). The first working call anywhere ends the "no
connection" record at once. A user's own request never asks: it is always tried (only its provider's hold, kept
since before, stops it). TRACKER.status() says what is wrong and since when, for the status view.

No key is ever logged or kept: the hold remembers a short hash of the key, only to notice that it changed.
"""
from __future__ import annotations

import hashlib
import socket
import threading
import time
import weakref
from urllib.parse import urlsplit
from typing import Callable

from . import keydoctor as kd
from novakit.brain import providers
from novakit.brain.providers import keys, missing_key

HOLD_S = 600.0
DOWN_BASE_S = 30.0       # background jobs wait this long after the first "no connection", twice as long after each next one
DOWN_MAX_S = 600.0
HOLD_CODES = (kd.BAD_KEY, kd.NO_CREDIT, kd.REGION)
# Problems that last until someone acts (or the connection is back): reported on the first failure. A rate limit
# or a server error of the company's own may pass by itself.
LASTING_CODES = (kd.BAD_KEY, kd.NO_CREDIT, kd.REGION, kd.NO_ACCESS, kd.OFFLINE)
# Problems that any working call to the same company ends: no connection, or its servers failing.
CONNECTION_CODES = (kd.OFFLINE, kd.DOWN)
PROBE_TIMEOUT_S = 2.0

_CONNECTION_WORDS = ("could not reach", "connection error", "connecterror", "no connection", "name resolution",
                     "nodename nor servname", "network is unreachable", "connection refused",
                     "failed to establish", "internet connection appears to be offline")


def _name(vendor: str) -> str:
    try:
        n = providers.display_name(vendor)
    except Exception:
        n = ""
    return kd.display_name(vendor) if vendor in kd.VENDORS else (n or vendor or "the model provider")


def billing_place(vendor: str) -> str:
    """The billing page as words a voice can say: no scheme, no trailing /overview."""
    v = kd.VENDORS.get(vendor)
    url = v.billing_url if v else ""
    url = url.split("://", 1)[-1].rstrip("/")
    return url.removesuffix("/overview")


def _status(exc: BaseException) -> int | None:
    for attr in ("status_code", "status"):
        v = getattr(exc, attr, None)
        if isinstance(v, int):
            return v
    v = getattr(getattr(exc, "response", None), "status_code", None)
    return v if isinstance(v, int) else None


def _offline(exc: BaseException) -> bool:
    """No answer at all. A timeout is not counted: the server may just be slow."""
    name = type(exc).__name__.lower()
    low = str(exc).lower()
    if "timeout" in name or "timed out" in low or "timeout" in low:
        return False
    if "connection" in name and "closed" not in name:
        return True
    return any(w in low for w in _CONNECTION_WORDS)


def diagnose(vendor: str, exc: BaseException) -> kd.Diagnosis | None:
    """The account or connection problem behind `exc`, or None when it is something else (a bad request of
    Nova's own, a refusal, a missing key that already names its fix)."""
    if isinstance(exc, Held):
        return exc.diagnosis
    if getattr(exc, "spoken", False):          # providers.wire.MissingKey: its own words are better
        return None
    vendor = _canon(vendor)
    status = _status(exc)
    if status is None and _offline(exc):
        return kd.explain(vendor, kd.OFFLINE)
    text = kd.scrub(str(exc))
    body = getattr(exc, "body", None)
    if body and not isinstance(body, (bytes, str)):
        text += " " + kd.scrub(str(body))
    elif isinstance(body, str):
        text += " " + kd.scrub(body)
    if status is None:
        return _from_text(vendor, text)
    if status == 400 and "credit balance" in text.lower():
        return kd.explain(vendor, kd.NO_CREDIT, status)
    code = kd.classify(status, text, vendor)
    if code == kd.DOWN or code in HOLD_CODES or code in (kd.NO_ACCESS, kd.RATE_LIMIT):
        return kd.explain(vendor, code, status)
    return None


def _from_text(vendor: str, text: str) -> kd.Diagnosis | None:
    low = text.lower()
    if any(w in low for w in kd.REGION_WORDS):
        return kd.explain(vendor, kd.REGION)
    if any(w in low for w in kd.CREDIT_WORDS):
        return kd.explain(vendor, kd.NO_CREDIT)
    if any(w in low for w in kd.BAD_KEY_WORDS):
        return kd.explain(vendor, kd.BAD_KEY)
    return None


def _canon(vendor: str) -> str:
    v = (vendor or "").strip().lower()
    return {"google": "gemini"}.get(v, v)


def vendor_key(vendor: str) -> str:
    """The one name a company goes by in problems and holds ("google" and "gemini" are the same)."""
    return _canon(vendor)


def offline(vendor: str) -> kd.Diagnosis:
    """The offline diagnosis for `vendor`: no answer, or none in time."""
    return kd.explain(_canon(vendor), kd.OFFLINE)


def probe_target(vendor: str, base_url: str = "") -> tuple[str, int] | None:
    """(host, port) to test the connection to `vendor` with: the configured base URL's host, else the company's
    API host (providers.BASE_URLS). Port 443 for https, 80 for http, unless the URL names one. None when unknown."""
    url = (base_url or "").strip() or providers.BASE_URLS.get(_canon(vendor), "")
    if not url:
        return None
    try:
        u = urlsplit(url if "://" in url else "https://" + url)
        host, port = u.hostname, u.port
    except ValueError:
        return None
    if not host:
        return None
    return host, port or (80 if u.scheme == "http" else 443)


def can_connect(host: str, port: int = 443, timeout: float = PROBE_TIMEOUT_S) -> bool:
    """True when a TCP connection to host:port opens within `timeout`. Sends nothing: no API call, no cost."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def sentence(d: kd.Diagnosis) -> str:
    """One sentence and the fix, said at runtime (no final period)."""
    name = _name(d.vendor)
    if d.code == kd.BAD_KEY:
        return f"My {name} key was refused. Open Settings to fix it"
    if d.code == kd.NO_CREDIT:
        place = billing_place(d.vendor)
        return f"Your {name} account is out of credit. " + (f"Add credit at {place}" if place else
                                                            "Add credit in its billing page")
    if d.code == kd.REGION:
        return f"{name} doesn't serve the country this Mac connects from. Pick another provider in Settings"
    if d.code == kd.NO_ACCESS:
        return f"My {name} key isn't allowed to use this model. Open Settings to fix it"
    if d.code == kd.RATE_LIMIT:
        return f"{name} is limiting how fast I can ask. Give me a minute"
    if d.code == kd.OFFLINE:
        return "I'm offline. Ask me again when the internet is back"
    if d.code == kd.DOWN:
        return f"{name} is having trouble right now. Try again in a few minutes"
    return d.say.rstrip(".") if d.say else f"Something is wrong with {name}"


class Held(RuntimeError):
    """Raised instead of calling a provider that is on hold (no network, no cost)."""

    def __init__(self, diagnosis: kd.Diagnosis):
        super().__init__(f"{diagnosis.vendor} on hold: {diagnosis.code}")
        self.diagnosis = diagnosis


def _key_hash(vendor: str) -> str:
    try:
        k = keys.api_key(vendor) or ""
    except Exception:
        k = ""
    return hashlib.sha256(k.encode()).hexdigest()[:12] if k else ""


class Tracker:
    def __init__(self, clock: Callable[[], float] = time.monotonic, key_hash: Callable[[str], str] = _key_hash):
        self.clock, self.key_hash = clock, key_hash
        self.lock = threading.Lock()
        self.holds: dict[str, tuple[float, kd.Diagnosis, str]] = {}
        self.said: dict[str, float] = {}
        self.listeners: list = []
        self.down: dict[str, list] = {}          # vendor -> [since (wall time), retry at (clock), failures in a row]
        self.since: dict[str, float] = {}        # vendor -> wall time its hold began
        self.in_use: Callable[[], str] | None = None   # the provider the brain uses now (Nova sets it)
        self.wall: Callable[[], float] = time.time

    def listen(self, fn: Callable[[str, str | None], None]) -> None:
        """Call fn(vendor, kind) after every success. A bound method is held weakly (a finished Nova goes away)."""
        ref = weakref.WeakMethod(fn) if hasattr(fn, "__self__") else (lambda: fn)
        with self.lock:
            self.listeners = [r for r in self.listeners if r() is not None] + [ref]

    def failed(self, vendor: str, d: kd.Diagnosis | None) -> None:
        """Record a failure: a key, credit or country problem puts `vendor` on hold."""
        if d is None:
            return
        vendor = _canon(vendor)
        if d.code == kd.OFFLINE:
            with self.lock:
                since, _, fails = self.down.get(vendor) or [self.wall(), 0.0, 0]
                self.down[vendor] = [since, self.clock() + min(DOWN_MAX_S, DOWN_BASE_S * 2 ** fails), fails + 1]
            return
        if d.code not in HOLD_CODES:
            return
        h = self.key_hash(vendor)
        with self.lock:
            self.since.setdefault(vendor, self.wall())
            self.holds[vendor] = (self.clock() + HOLD_S, d, h)

    def deferred(self, vendor: str | None = None) -> kd.Diagnosis | None:
        """Why a background job should skip its paid call now, else None: the provider is on hold (no credit, refused
        key, country), or it could not be reached less than a back-off ago. `vendor` None: the provider in use (None
        when Nova has not said which). Never for a user's own request."""
        try:
            v = _canon(vendor or (self.in_use() if self.in_use else "") or "")
        except Exception:
            v = ""
        if not v:
            return None
        d = self.blocked(v)
        if d is not None:
            return d
        with self.lock:
            row = self.down.get(v)
            wait = row is not None and self.clock() < row[1]
        return offline(v) if wait else None

    def status(self) -> list[dict]:
        """What is wrong now, for the status view: [{vendor, code, since}] (since: wall time). Nothing secret."""
        with self.lock:
            held = [(v, d.code, self.since.get(v)) for v, (_, d, _) in self.holds.items()]
            down = [(v, kd.OFFLINE, row[0]) for v, row in self.down.items()]
        return [{"vendor": v, "code": c, "since": t} for v, c, t in held + down]

    def blocked(self, vendor: str) -> kd.Diagnosis | None:
        """The diagnosis while `vendor` is on hold, else None. A changed key lifts the hold."""
        vendor = _canon(vendor)
        with self.lock:
            got = self.holds.get(vendor)
        if got is None:
            return None
        until, d, h = got
        if self.clock() >= until or self.key_hash(vendor) != h:
            self.clear(vendor)
            return None
        return d

    def clear(self, vendor: str | None = None) -> None:
        with self.lock:
            if vendor is None:
                self.holds.clear()
                self.said.clear()
                self.down.clear()
                self.since.clear()
            else:
                self.holds.pop(_canon(vendor), None)
                self.since.pop(_canon(vendor), None)

    def succeeded(self, vendor: str, kind: str | None = None) -> None:
        """A call worked: its hold ends, its sentences may be said again next time something breaks, and the
        listeners hear of it (Nova clears the connection problems for `vendor`, and the problem of this `kind` of
        call: "brain", "decide", "voice" or "live"). Never raises."""
        vendor = _canon(vendor)
        name = _name(vendor)
        with self.lock:
            self.holds.pop(vendor, None)
            self.since.pop(vendor, None)
            self.down.clear()                    # a connection that works for one works for all: retry at once
            for s in [s for s in self.said if name in s or s.startswith("I'm offline")]:
                self.said.pop(s, None)
            fns = [r() for r in self.listeners]
        for fn in fns:
            if fn is None:
                continue
            try:
                fn(vendor, kind)
            except Exception:
                pass

    def say_once(self, text: str) -> bool:
        """True the first time `text` should be spoken; False while it was said in the last HOLD_S."""
        now = self.clock()
        with self.lock:
            at = self.said.get(text)
            if at is not None and now - at < HOLD_S:
                return False
            self.said[text] = now
            return True


TRACKER = Tracker()


def note_failure(vendor: str, exc: BaseException) -> None:
    """A model call of a background job failed: remember a hold or "no connection" (TRACKER.deferred reads it). Says
    nothing aloud. Never raises."""
    try:
        TRACKER.failed(vendor or (TRACKER.in_use() if TRACKER.in_use else ""), diagnose(vendor, exc))
    except Exception:
        pass


def report(nova, key: str, vendor: str, exc: BaseException | None = None,
           d: kd.Diagnosis | None = None, suffix: str = "", codes=None) -> str | None:
    """Diagnose `exc` (or use `d`), hold the provider when needed, and set Nova's problem `key` (the mascot)
    with the sentence, spoken once. Returns the sentence, or None when it is not an account or connection
    problem (or not one of `codes`, when given). Never raises."""
    try:
        d = d or (diagnose(vendor, exc) if exc is not None else None)
        if d is None or (codes is not None and d.code not in codes):
            return None
        TRACKER.failed(vendor, d)
        text = sentence(d) + suffix
        speak = TRACKER.say_once(text)
        try:
            nova.problem(key, text, speak=speak, cause=(_canon(vendor), d.code))
        except TypeError:                    # a stand-in Nova without causes
            try:
                nova.problem(key, text, speak=speak)
            except TypeError:
                nova.problem(key, text)
        return text
    except Exception:
        return None


def recheck(vendor: str, client, *, diagnose_key=None) -> str | None:
    """Check the brain's provider again now (the Retry button): None when it works, else the sentence to show.
    Free where possible: Anthropic lists its models; a company keydoctor knows gets its free key check (it also
    sees an OpenRouter balance at zero); anything else (local servers, the ChatGPT plan) gets a 1-token request.
    Updates the hold either way. Never raises."""
    vendor = _canon(vendor or "anthropic")
    TRACKER.clear(vendor)
    try:
        if vendor == "demo":
            return None
        if vendor == "anthropic":
            client.with_options(timeout=8.0, max_retries=0).models.list()
            TRACKER.succeeded(vendor, "brain")
            return None
        gone = missing_key(vendor)
        if gone is not None:
            return str(gone).rstrip(".")
        if vendor in kd.VENDORS:
            d = (diagnose_key or kd.diagnose)(vendor, keys.api_key(vendor) or "")
            if d.code == kd.OK:
                TRACKER.succeeded(vendor, "brain")
                return None
            TRACKER.failed(vendor, d)
            return sentence(d)
        client.messages.create(model="", max_tokens=1, messages=[{"role": "user", "content": "hi"}])
        TRACKER.succeeded(vendor, "brain")
        return None
    except Exception as exc:
        d = diagnose(vendor, exc)
        if d is not None:
            TRACKER.failed(vendor, d)
            return sentence(d)
        name = type(exc).__name__
        return ("My model key was refused" if "Authentication" in name or "Permission" in name else
                "I can't reach the model")
