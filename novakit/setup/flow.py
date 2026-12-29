"""Nova's first-run setup: the steps, their order, what may be skipped, Back, resume, and when it shows.

Pure logic, no UI and no network: novakit/ui/setup_api.py serves it to the window (novakit/ui/web/setup.*), and the menu
bar asks needs_setup() on start.

As few steps as possible, each with one thing to do. The slow part comes early and runs behind the rest, and each thing is
asked right before it is needed. Steps, in order (a step that does not apply is passed over):
  name         the mascot says hello and asks the name: one box, Enter continues (empty means "the user")
  download     the models that run on this Mac: one button, then setup goes on while they arrive
  provider     four big choices with the companies' own marks (OpenRouter, Anthropic, OpenAI, Google Gemini);
               "More providers" opens the ChatGPT plan, any other server that speaks the OpenAI API, and the Demo model
  key          paste the key, Test; a problem turns the mascot red with the reason and the fix
  model        the fastest model that does the job is already picked; another one is tried with one small request when it is
               picked (novakit/brain/providers/modelcheck.py); "Agree and continue" is the user's consent
  permissions  the missing ones on one page, each turns green by itself once it is on
  voice        optional: three short sentences, and Nova knows the user's voice from others (novakit/app/first_run.py)
  look         optional: the mascot's colour, antenna tip and cheeks, or an avatar in its place, with a live preview;
               skipping keeps it as it is
  ready        Nova checks that it hears, speaks, decides and thinks, with the download's progress until it is done; then
               it starts the first talk (novakit/assistant/first_talk.py), where the rest of the setup happens in words:
               what it found on this Mac and what to set up

Everything else (live voice, other speech engines, base URLs, the morning brief) is in Settings or a spoken request.
Hermes and OpenClaw are never asked about: Nova imports what they know, read-only.

The state lives in DATA/onboarding.json under "setup", next to the older first-run keys ("consent",
"finished", "practice_done"), which both share: consent given in one is consent in the other.
"""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from novakit import setting_specs  # noqa: F401  (every area's setting rules: this process may change settings)
from novakit.safety import redact  # noqa: F401  (gives the log its redactor: this module can start a process)
from novakit import settings as settings_mod
from novakit.brain import providers         # the default model per provider
from novakit.setup import models

STEPS = ("name", "download", "provider", "key", "model", "connections", "permissions", "voice", "look", "ready")
NAMES = {"name": "Hello", "download": "Download", "provider": "Provider", "key": "API key", "model": "Model",
         "connections": "Your services", "permissions": "Permissions", "voice": "Your voice", "look": "Your Nova",
         "ready": "Ready"}
SKIPPABLE = {"download", "key", "connections", "permissions", "voice", "look"}
GATE = "model"                       # "Agree and continue": nothing is sent before this yes
PROVIDERS = tuple(models.PROVIDERS)                  # the four big cards
MORE = tuple(models.MORE_PROVIDERS)                  # "More providers"


# ------------------------------------------------------------------------------------------- the flow
def applies(step: str, facts: dict) -> bool:
    """Whether a step is shown. facts: provider, demo (the Demo model: no key, no model to pick or to use their services with), needs_download (a model
    that runs on this Mac was missing when setup began)."""
    if step in ("key", "model", "connections"):
        return not facts.get("demo")
    if step == "download":
        return bool(facts.get("needs_download"))
    return True


def gate_open(facts: dict) -> bool:
    """Past the gate only with the user's yes, or with the Demo model (it sends nothing anywhere)."""
    return bool(facts.get("consent") or facts.get("demo"))


class Flow:
    """Where setup is. facts: consent, provider, demo, needs_download."""

    def __init__(self, step: str = STEPS[0], seen=None, finished: bool = False):
        self.step = step if step in STEPS else STEPS[0]
        self.seen = set(seen or ()) | {self.step}
        self.finished = finished

    @staticmethod
    def _i(s: str) -> int:
        return STEPS.index(s)

    def visible(self, f: dict) -> list[str]:
        return [s for s in STEPS if applies(s, f) or s == self.step]

    def position(self, f: dict) -> tuple[int, int]:
        v = self.visible(f)
        return v.index(self.step) + 1, len(v)

    def can_back(self) -> bool:
        return self.step != STEPS[0] and not self.finished

    def can_skip(self) -> bool:
        return self.step in SKIPPABLE and not self.finished

    def can_continue(self, f: dict) -> bool:
        if self.finished:
            return False
        if self.step == "provider":
            return f.get("provider") in PROVIDERS + MORE or bool(f.get("demo"))
        if self.step == "ready":
            return gate_open(f)
        return True

    def _after(self, f: dict) -> str | None:
        for s in STEPS[self._i(self.step) + 1:]:
            if applies(s, f):
                return s
        return None

    def _go(self, s: str) -> None:
        self.step = s
        self.seen.add(s)

    def _past_gate(self, target: str, f: dict) -> bool:
        return self._i(target) > self._i(GATE) and not gate_open(f)

    def next(self, f: dict) -> bool:
        """Continue. On the model step the button says "Agree and continue": the caller records consent
        before calling next (facts consent True)."""
        if not self.can_continue(f):
            return False
        if self.step == "ready":
            self.finished = True
            return True
        n = self._after(f)
        if n is None or self._past_gate(n, f):
            return False
        self._go(n)
        return True

    def skip(self, f: dict) -> bool:
        """Leave this step for later. Never passes the gate without the user's yes."""
        if not self.can_skip():
            return False
        n = self._after(f)
        if n is None or self._past_gate(n, f):
            if self.step == "key" and GATE in STEPS and applies(GATE, f):
                self._go(GATE)          # no key yet: they can still agree and pick the model
                return True
            return False
        self._go(n)
        return True

    def back(self, f: dict) -> bool:
        if not self.can_back():
            return False
        for s in reversed(STEPS[: self._i(self.step)]):
            if applies(s, f):
                self._go(s)
                return True
        return False

    def go(self, target: str, f: dict) -> bool:
        """Jump from the progress dots: back to any step, forward only to steps already seen, never past the
        gate without the user's yes."""
        if target not in STEPS or not applies(target, f) or self.finished:
            return False
        if self._i(target) > self._i(self.step) and (target not in self.seen or self._past_gate(target, f)):
            return False
        self._go(target)
        return True

    @classmethod
    def resume(cls, saved: str | None, seen, f: dict, finished: bool = False) -> "Flow":
        """Back where the user stopped. A step that no longer applies falls back to the one before it; a step past
        the gate without the user's yes falls back to the gate."""
        flow = cls(STEPS[0], (x for x in seen if x in STEPS), finished)
        if saved not in STEPS:
            return flow
        target = saved
        if cls._i(target) > cls._i(GATE) and not gate_open(f):
            target = GATE
        while target != STEPS[0] and not applies(target, f):
            target = STEPS[cls._i(target) - 1]
        flow.step = target
        flow.seen.add(target)
        return flow

    def to_dict(self, f: dict) -> dict:
        i, n = self.position(f)
        return {"step": self.step, "name": NAMES[self.step], "position": f"Step {i} of {n}", "index": i,
                "count": n, "finished": self.finished, "can_back": self.can_back(), "can_skip": self.can_skip(),
                "can_continue": self.can_continue(f), "gate": self.step == GATE,
                "steps": [{"id": s, "name": NAMES[s], "seen": s in self.seen, "on": s == self.step}
                          for s in self.visible(f)]}


# -------------------------------------------------------------------------------------- saved state
class SetupStore:
    """DATA/onboarding.json, mode 600, written atomically."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> dict:
        try:
            d = json.loads(self.path.read_text())
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def save(self, d: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + f".{os.getpid()}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump(d, fh, indent=1)
        os.replace(tmp, self.path)

    def setup(self) -> dict:
        s = self.load().get("setup")
        return dict(s) if isinstance(s, dict) else {}

    def update(self, **changes) -> dict:
        d = self.load()
        s = d.get("setup") if isinstance(d.get("setup"), dict) else {}
        for k, v in changes.items():
            if k in ("consent", "finished", "practice_done"):
                d[k] = v
            else:
                s[k] = v
        d["setup"] = s
        self.save(d)
        return d


# ------------------------------------------------------------------------------------- when it shows
def _has_conversation(db: Path) -> bool:
    """True when nova.db holds at least one thing the user said. Nova creates nova.db on its first start, so the
    file alone says nothing about whether anyone used it."""
    if not db.exists():
        return False
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1.0)
        try:
            row = con.execute("SELECT 1 FROM messages WHERE role = 'user' LIMIT 1").fetchone()
        finally:
            con.close()
        return row is not None
    except sqlite3.Error:
        return False


def _has_memory(folder: Path) -> bool:
    try:
        return any(p.is_file() and p.stat().st_size > 0 for p in folder.glob("*.md"))
    except OSError:
        return False


def used_before(data_dir: Path) -> bool:
    """Evidence that someone already used Nova on this Mac: a conversation, a voiceprint, or memory.
    settings.json and an empty nova.db do not count: Nova writes both on its first start."""
    d = Path(data_dir)
    return (_has_conversation(d / "nova.db") or (d / "voice" / "anchor.npy").exists()
            or _has_memory(d / "memory"))


def needs_setup(data_dir: Path, env: dict | None = None, show_on_first_run: bool = True) -> bool:
    """Whether the menu bar opens setup on start.
    - NOVA_FORCE_SETUP=1 always shows it (demos, testing a new Mac).
    - Setup finished once: never again (it can be re-opened from Settings or the menu bar).
    - Setup started but not finished: shown again, where the user stopped.
    - No setup file: a Mac where Nova was really used before setup existed counts as set up (that state
      is recorded, so the answer never changes later); any other Mac is new and sees setup."""
    env = os.environ if env is None else env
    if str(env.get("NOVA_FORCE_SETUP", "")).strip() == "1":
        return True
    if not show_on_first_run:
        return False
    store = SetupStore(Path(data_dir) / "onboarding.json")
    if store.path.exists():
        return not bool(store.load().get("finished"))
    if used_before(Path(data_dir)):
        try:
            store.save({"finished": True, "consent": True, "step": "practice", "migrated": True})
        except OSError:
            pass
        return False
    return True


def brain_model(flag_model: str, explicit: bool, settings_path: Path | None = None) -> str:
    """The model Nova's Anthropic brain runs. A --model flag on the command line wins; otherwise the model
    picked in setup or Settings (provider.model, when the provider is Anthropic); otherwise the flag's default."""
    if explicit:
        return flag_model
    try:
        p = (settings_mod.Settings(settings_path).get().get("provider") or {})
        if str(p.get("name") or "anthropic") == "anthropic":
            # the model picked, else the provider default the status line names (was the flag's Opus: a slow,
            # costly brain while "Model: ... claude-haiku-5-5" showed)
            return str(p.get("model") or "").strip() or providers.DEFAULT_MODELS["anthropic"]
    except Exception:
        pass
    return flag_model
