"""The first-run setup's API for the Nova window (/api/setup/...). The flow itself is novakit/setup/flow.py.

Sample mode never changes the Mac: keys are judged by keydoctor.sample (a key with the word credit,
region, limit, bad or access in it shows that problem), downloads only move a progress bar, nothing is
recorded, saved to the Keychain or imported, and settings go to a throwaway copy.

Routes (all need the window token, see server.py):
  GET  setup                         the whole view for the current step
  POST setup  {action, ...}           next {name?} | back | skip | go {step} | agree | demo | reset
                                      | finish {talk?} (talk: Nova starts the first talk)
                                      | choose {provider?, model?, name?}
  POST setup/key   {vendor, key}      test the key (one free request), save it in the Keychain when it works;
                                      a problem turns the mascot red (window and overlay) and says the fix
  POST setup/signin                   is the ChatGPT plan signed in (the Codex app's own status command)
  POST setup/server {base_url, key?}  ask another server for its models; its address (and key, in the Keychain) is kept
                                      when it answers
  POST setup/models {vendor?}         the models to pick from, the recommended one first: OpenRouter's public list of models
                                      that take tools and images, else what the key, the plan or the server lists. Without
                                      a vendor: the provider in use
  POST setup/model-check {model, vendor?, save?}  one small real request with that model (novakit/brain/providers/modelcheck.py);
                                      save "settings" also makes it Nova's model when it works
  POST setup/voice {do}               start | status | stop | forget: learning the user's voice, on the running Nova
  POST setup/connections {do}         status | look: what they connected in other programs (novakit/ui/connections.py)
  POST setup/download {do}            start | stop; GET setup/download: progress
  POST setup/ready {ask?}             the last page: does Nova hear, speak, decide and think? ask: try the model again
  POST setup/permission {name}        open that pane in System Settings
"""
from __future__ import annotations

import platform
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode, urlsplit

from novakit.setup import flow as setup_flow
from novakit.setup import models as models_mod
from novakit.core import user as user_profile
from novakit import settings as settings_mod
from novakit.brain.providers import catalog
from novakit.brain.providers import keydoctor
from novakit.brain.providers import keys
from novakit.brain.providers import modelcheck
from novakit.setup import doctor
from novakit.ui import connections
from novakit.ui import control
from novakit.ui import window_edits
from novakit.voice.listen import downloads as md
from novakit.voice.listen import hotkeys
from novakit.voice.listen import voiceid

REPORTS = "https://github.com/abdulmunimjemal/nova/issues/new"

# No Input Monitoring: Nova's shortcuts, push to talk, Esc twice and "you took over the mouse" read macOS's
# own key state and idle counters (CGEventSourceKeyState, CGEventSourceSecondsSinceLastEventType), which
# need no permission; Input Monitoring only gates event taps and IOHIDManager, which Nova does not use.
PERMISSIONS = [   # (name in doctor.permissions, title, friendly why)
    ("Microphone", "Microphone", "So I can hear you when you talk to me."),
    ("Accessibility", "Accessibility", "So I can click and type for you, only when you ask."),
    ("Screen Recording", "Screen Recording", "So I can see what you see when you ask for help with it."),
]


def report_url(title: str, facts: dict) -> str:
    """A filled-in problem report for Nova's makers, as a page the user opens, reads and sends themselves. Nova sends nothing."""
    rows = {"Nova": doctor.version(), "macOS": platform.mac_ver()[0], "Mac": platform.machine(), **facts}
    body = "\n".join(f"- {k}: {v}" for k, v in rows.items()) + "\n\nAnything else that may matter (microphone, room):\n"
    return f"{REPORTS}?{urlencode({'title': title, 'body': body})}"


MAKERS = {"openai": ("OpenAI", "openai"), "anthropic": ("Anthropic", "anthropic"), "google": ("Google", "gemini"),
          "meta-llama": ("Meta", ""), "mistralai": ("Mistral", ""), "x-ai": ("xAI", ""), "qwen": ("Qwen", ""),
          "deepseek": ("DeepSeek", ""), "amazon": ("Amazon", ""), "microsoft": ("Microsoft", ""),
          "moonshotai": ("Moonshot", ""), "z-ai": ("Z.ai", ""), "cohere": ("Cohere", "")}


def _sample_catalog():
    """Sample mode's OpenRouter list: no network. Shapes match novakit/brain/providers/catalog.py."""
    rows = [("google/gemini-3.1-flash-lite", "Google: Gemini 3.1 Flash Lite", 0.1, 0.4),
            ("google/gemini-3.1-pro", "Google: Gemini 3.1 Pro", 2.0, 12.0),
            ("anthropic/claude-haiku-5-5", "Anthropic: Haiku 5.5", 1.0, 5.0),
            ("anthropic/claude-sonnet-5-5", "Anthropic: Sonnet 5.5", 3.0, 15.0),
            ("openai/gpt-6-luna", "OpenAI: GPT-6 Luna", 0.25, 2.0),
            ("openai/gpt-6", "OpenAI: GPT-6", 2.5, 15.0),
            ("qwen/qwen-4-vl-72b", "Qwen: Qwen 4 VL 72B", 0.12, 0.4),
            ("mistralai/mistral-medium-4", "Mistral: Medium 4", 0.4, 2.0),
            ("meta-llama/llama-5-scout", "Meta: Llama 5 Scout", 0.08, 0.3),
            ("x-ai/grok-5", "xAI: Grok 5", 3.0, 15.0)]
    models = [catalog.Model(i, n, True, True, 200000, False, a, b) for i, n, a, b in rows]
    return catalog.Catalog("openrouter", models, time.time(), "sample")


class BadRequest(ValueError):
    pass


class Setup:
    """Setup for one window server. `backend` is ui.backend.Backend (fake or real)."""

    def __init__(self, backend, *, sender=None, keystore=None, problem=None, nova=None, items=None, catalog=None,
                 checker=None):
        self.b = backend
        self.fake = bool(backend.fake)
        self._lock = threading.RLock()
        self.job = None
        self.sender = sender            # keydoctor get (tests)
        self.keystore = keystore        # (save, has) for tests
        self.problem = problem or self._problem
        self.nova = nova or (lambda cmd: control.send(cmd, timeout=4))      # one command to the running Nova
        self._items = items
        self._catalog = catalog         # vendor -> providers.catalog.Catalog (tests)
        self._checker = checker         # (vendor, model, base_url) -> modelcheck result (tests)
        self.mascot = {"mood": "hello", "say": "", "title": ""}

    # -- state ----------------------------------------------------------------------------------------------
    def store(self) -> setup_flow.SetupStore:
        if self.fake:
            d = Path(self.b.__dict__.setdefault("_fake_dir", __import__("tempfile").mkdtemp(prefix="nova-ui-")))
        else:
            d = Path(self.b.data_dir or self.b_data_dir())
        return setup_flow.SetupStore(d / "onboarding.json")

    @staticmethod
    def b_data_dir():
        return control.data_dir()

    def choices(self) -> dict:
        c = dict(self.store().setup().get("choices") or {})
        c.setdefault("provider", "")
        c.setdefault("model", models_mod.default_model(c["provider"]) if c["provider"] else "")
        return c

    def plan(self):
        """What runs on this Mac and is downloaded once."""
        return self._items if self._items is not None else md.plan()

    def need(self) -> int:
        try:
            if self.fake:
                return 0 if self.job is not None and self.job.state == "done" else sum(it.size for it in self.plan())
            return sum(max(0, it.size - it.have_bytes()) for it in self.plan() if not it.installed())
        except Exception:
            return 0

    # -- the ChatGPT plan, and any other server --------------------------------------------------------------------
    def signin_status(self) -> dict:
        if self.fake:
            return {"signed_in": True}
        try:
            return {"signed_in": doctor.agent_accounts().get("codex") == doctor.SIGNED_IN}
        except Exception:
            return {"signed_in": False}

    def connect_server(self, base_url: str, key: str = "") -> dict:
        """Ask the server for its models. Its address and key are kept only when it answers."""
        vendor = "openai-compatible"
        url, err = settings_mod._validate("provider.base_url", str(base_url or "").strip())
        if err or not url:
            raise BadRequest(err or "Type the server's address, like http://localhost:8000/v1.")
        key = str(key or "").strip()
        if self.fake:
            say = {"offline": (None, ""), "bad": (401, "")}.get(key.split("-")[0], (200, '{"data":[{"id":"sample-large"},{"id":"sample-small"}]}'))
            url, d = keydoctor.server(url, key, lambda u, h: say)
        else:
            same = url == (self.choices().get("base_url") or self._provider().get("base_url"))
            saved = key or (self._saved_key(vendor) if same else "")           # a key is never sent to another address
            url, d = keydoctor.server(url, saved, **({"get": self.sender} if self.sender else {}))
        if d.ok:
            d.saved = bool(key) and (self.fake or self._save_key(vendor, key))
            if not (key or self.fake or same or self.keystore):
                keys.keychain_delete(keys.account(vendor))                     # it was for the old address
                keys.forget_cache()
            with self._lock:
                self.store().update(choices={**self.choices(), "base_url": url})
        return {**self._judged(vendor, d), "base_url": url}

    def _provider(self) -> dict:
        return self._prefs().get("provider") or {}

    @staticmethod
    def _saved_key(vendor: str) -> str:
        try:
            return keys.api_key(vendor) or ""
        except Exception:
            return ""

    def facts(self, c: dict | None = None) -> dict:
        c = c if c is not None else self.choices()
        st = self.store().load()
        seen = (st.get("setup") or {}).get("seen") or []
        return {"consent": bool(st.get("consent")), "provider": c.get("provider") or "", "demo": bool(c.get("demo")),
                "needs_download": self.need() > 0 or "download" in seen}      # shown once: it stays

    def flow(self) -> setup_flow.Flow:
        """Finished setup opened again starts over, with everything chosen before still there."""
        s = self.store().setup()
        return setup_flow.Flow.resume(s.get("step"), s.get("seen") or [], self.facts())

    def _save_flow(self, flow: setup_flow.Flow) -> None:
        changes = {"step": flow.step, "seen": sorted(flow.seen, key=setup_flow.STEPS.index)}
        if flow.finished:
            changes.update(finished=True, step=setup_flow.STEPS[0], seen=[])
        self.store().update(**changes)

    # -- the view -------------------------------------------------------------------------------------------
    def view(self) -> dict:
        c = self.choices()
        f = self.facts(c)
        flow = self.flow()
        out = flow.to_dict(f)
        s = self.store().setup()
        keys = dict(s.get("keys") or {})
        out.update({"sample": self.fake, "choices": c, "consent": f["consent"], "mascot": dict(self.mascot),
                    "sound": s.get("sound", True)})
        step = flow.step
        if step == "provider":
            out["providers"] = [{"id": k, "name": models_mod.PROVIDERS[k]["name"], "line": models_mod.PROVIDERS[k]["line"]}
                                for k in setup_flow.PROVIDERS]
            out["more"] = [{"id": k, "name": models_mod.MORE_PROVIDERS[k]["name"], "line": models_mod.MORE_PROVIDERS[k]["line"]}
                           for k in setup_flow.MORE]
        if step == "key":
            v = c.get("provider")
            kind = models_mod.provider_kind(v)
            name = models_mod.ALL_PROVIDERS.get(v, {}).get("name") or keydoctor.display_name(v)
            url = keydoctor.VENDORS[v].keys_url if v in keydoctor.VENDORS else ""
            out["key"] = {"vendor": v, "name": name, "kind": kind, "get_url": url, "state": keys.get(v) or {},
                          "have": self._have_key(v)}
            if kind == "signin":
                out["key"].update(self.signin_status())
            if kind == "server":
                out["key"]["base_url"] = c.get("base_url") or self._provider().get("base_url") or ""
            if self.fake:
                out["key"]["hint"] = ("Sample mode: any key works. Include the word credit, region, limit or bad "
                                      "to preview a problem.")
        if step == "model":
            p, mid = c.get("provider"), c.get("model") or ""
            out["model"] = next((m for m in models_mod.model_choices(p, [mid] if mid else []) if m["id"] == mid), None)
            out["sends_to"] = (urlsplit(c.get("base_url") or "").netloc if models_mod.provider_kind(p) == "server" else
                               "OpenAI" if p == "chatgpt" else models_mod.ALL_PROVIDERS.get(p, {}).get("name", "your provider"))
            out["on_this_mac"] = (urlsplit(c.get("base_url") or "").hostname or "") in ("localhost", "127.0.0.1", "::1")
            out["check"] = (s.get("model_check") or {}).get(f"{p}:{mid}") or {}
        if step == "download":
            out["download"] = self.download_progress()
        if step == "connections":
            out["connections"] = connections.view(self.b, self.nova)
        if step == "permissions":
            out["permissions"] = self.permission_cards()
        if step == "voice":
            out["voice"] = self.voice("status")
        if step in ("name", "ready"):
            out["name"] = {"value": user_profile.saved_name(self._prefs())}
        if step == "ready":
            out["ready"] = self.ready()
            out["talk_key"] = self.talk_key()
        return out

    def _have_key(self, vendor: str) -> bool:
        """A key of this company is in the Keychain already."""
        if self.fake:
            return False
        try:
            return bool(self.keystore[1](vendor) if self.keystore else keys.api_key(vendor))
        except Exception:
            return False

    # -- actions --------------------------------------------------------------------------------------------
    def act(self, body: dict) -> dict:
        action = str(body.get("action") or "")
        with self._lock:
            if action == "choose":
                return self._choose(body)
            if action == "sound":
                self.store().update(sound=bool(body.get("on")))
                return self.view()
            if action == "reset":
                st = self.store().load()
                self.store().save({"consent": st.get("consent", False), "setup": {}})
                self.mascot = {"mood": "hello", "say": "", "title": ""}
                return self.view()
            if action == "demo":
                self.store().update(choices={**self.choices(), "demo": True, "provider": ""})
                self._apply({"provider.name": "demo"})
                flow = self.flow()
                flow._go("permissions")
                self._save_flow(flow)
                return self.view()
            if action not in ("next", "back", "skip", "go", "agree", "finish"):
                raise BadRequest("Unknown setup action.")
            if action == "agree":
                self.store().update(consent=True)
                c = self.choices()
                if c.get("provider") and not c.get("demo"):
                    self._apply(models_mod.settings_patch(c, self._provider()))
                if not self.fake:           # what they connected elsewhere gets its names now, behind the rest of setup
                    threading.Thread(target=self.nova, args=({"cmd": "connections", "do": "due"},), daemon=True).start()
                action = "next"
            flow = self.flow()
            f, step = self.facts(), flow.step
            if action == "next" and flow.step == "name" and "name" in body:
                self._save_name(body.get("name"))
            ok = {"next": lambda: flow.next(f), "back": lambda: flow.back(f), "skip": lambda: flow.skip(f),
                  "go": lambda: flow.go(str(body.get("step") or ""), f),
                  "finish": lambda: flow.next(f) if flow.step == "ready" else False}[action]()
            if action in ("next", "skip") and ok:
                self.mascot = {"mood": "nod", "say": "", "title": ""}
            if ok and step == "voice":
                self.voice("stop")
            self._save_flow(flow)
            out = self.view()
            out.update(moved=ok, finished=flow.finished)
            if flow.finished and body.get("talk") and not self.fake:
                self.nova({"cmd": "first_talk"})
            return out

    def talk_key(self) -> dict:
        """The talk key as the last step shows it ("Right ⌥"): Right Option on a new Mac, or the key the user picked."""
        try:
            hk = self._prefs().get("hotkeys") or {}
            sc = hotkeys.Shortcut.parse(str(hk.get("talk") or "")) or hotkeys.DEFAULT_TALK
        except Exception:
            sc = hotkeys.DEFAULT_TALK
        return {"hotkey": sc.display, "hotkey_words": sc.words, "hotkey_solo": sc.is_solo}

    def _prefs(self) -> dict:
        try:
            return self.b._prefs_store().get()
        except Exception:
            return {}

    def _save_name(self, value) -> None:
        name, err = user_profile.clean_name(value)
        if err:
            raise BadRequest("That doesn't look like a name. Try just your first name.")
        self._apply({"user.name": name})

    def _choose(self, body: dict) -> dict:
        if "name" in body:
            self._save_name(body["name"])
        c = self.choices()
        if "provider" in body:
            p = str(body["provider"])
            if p not in models_mod.ALL_PROVIDERS:
                raise BadRequest("Pick one of the providers listed.")
            if p != c.get("provider"):
                c.update(provider=p, model=models_mod.default_model(p), demo=False)
        if "model" in body:
            m = str(body["model"]).strip()
            if not m or len(m) > 120:
                raise BadRequest("That model name does not look right.")
            c["model"] = m
        self.store().update(choices=c)
        return self.view()

    def _apply(self, patch: dict) -> None:
        """Write settings: the throwaway copy in sample mode, the real settings otherwise."""
        try:
            store = self.b._prefs_store()
            window_edits.call_with_source(store.update, patch)
            self.b.bump("settings")
        except Exception:
            pass

    # -- the key --------------------------------------------------------------------------------------------
    def test_key(self, vendor: str, key: str) -> dict:
        vendor = str(vendor or "")
        if vendor not in keydoctor.VENDORS:
            raise BadRequest("Unknown provider.")
        key = str(key or "").strip()
        if len(key) > 512:
            raise BadRequest("That is too long to be a key.")
        if self.fake:
            d = keydoctor.sample(vendor, key)
        else:
            kw = {"get": self.sender} if self.sender else {}
            probe = bool((self._prefs().get("setup") or {}).get("key_probe"))
            d = keydoctor.diagnose(vendor, key, probe=probe, **kw)
            if d.code in (keydoctor.OK, keydoctor.RATE_LIMIT, keydoctor.OFFLINE, keydoctor.DOWN) and key:
                d.saved = self._save_key(vendor, key)
        key = ""    # never kept past this point
        return self._judged(vendor, d)

    def _judged(self, vendor: str, d) -> dict:
        """Keep the verdict on a key or server for the page, and let the mascot show it."""
        out = d.to_dict()
        keys = dict(self.store().setup().get("keys") or {})
        keys[vendor] = {k: out[k] for k in ("code", "ok", "title", "detail", "fix", "fix_url", "fix_label", "say",
                                            "mood", "models", "saved")}
        keys[vendor]["at"] = time.time()
        self.store().update(keys=keys)
        self.mascot = {"mood": {"ok": "happy", "warn": "puzzled", "red": "alarm"}[d.mood], "say": d.say, "title": d.title}
        out["nova_said"] = bool(self.problem(d))
        out["mascot"] = dict(self.mascot)
        return out

    def _save_key(self, vendor: str, key: str) -> bool:
        try:
            if self.keystore:
                return bool(self.keystore[0](vendor, key))
            ok = keys.save_key(vendor, key)
            keys.forget_cache()
            return ok
        except Exception:
            return False

    def _problem(self, d) -> None:
        """Nova's own mascot on screen (the overlay) turns red too, and Nova says the problem once, through the
        existing problem path (nova.problem). Cleared when the key works. Sample mode tells nobody."""
        if self.fake:
            return False
        try:
            speak = bool((self.b._prefs_store().get().get("setup") or {}).get("speak_problems", True))
        except Exception:
            speak = True
        try:
            msg = "" if d.mood == "ok" else f"{d.title}: {d.fix}"
            r = control.send({"cmd": "setup_problem", "message": msg[:160], "speak": speak and d.mood == "red"},
                             timeout=1.5)
            return bool(r.get("ok")) and speak and d.mood == "red"
        except Exception:
            return False

    # -- models ------------------------------------------------------------------------------------------------
    def models_of(self, vendor: str = "") -> dict:
        """The models to pick from, the recommended one first."""
        prov = self._provider()
        vendor = vendor or str(prov.get("name") or "anthropic")
        if vendor not in models_mod.ALL_PROVIDERS:
            raise BadRequest("Pick one of the providers listed.")
        out = {"vendor": vendor, "name": models_mod.ALL_PROVIDERS[vendor]["name"], "error": "", "date": "",
               "in_settings": (prov.get("model") or models_mod.default_model(vendor)) if prov.get("name") == vendor else ""}
        try:
            rows = self._catalog_rows(out) if vendor == "openrouter" else [
                {**m, "maker": "", "logo": vendor if vendor in setup_flow.PROVIDERS else "",
                 "tag": "" if m["recommended"] else m["tag"].lower()}
                for m in models_mod.model_choices(vendor, self._listed(vendor))]
        except Exception as e:
            rows, out["error"] = [], str(e) or "The list could not be loaded."
        out.update(models=rows, count=len(rows), default=next((r["id"] for r in rows if r["recommended"]), "") if
                   vendor != "openai-compatible" else "")
        if vendor == "openai-compatible":              # nobody knows which of a server's models is the best
            for r in rows:
                r["recommended"] = False
        return out

    def _listed(self, vendor: str) -> list[str]:
        """What the key, the plan or the server lists: from the test just made, else asked now."""
        found = ((self.store().setup().get("keys") or {}).get(vendor) or {}).get("models")
        if found or self.fake:
            return found or []
        if vendor == "chatgpt":
            return []                                  # its one entry is the plan's own model
        get = {"get": self.sender} if self.sender else {}
        if vendor == "openai-compatible":
            return keydoctor.server(str(self.choices().get("base_url") or self._provider().get("base_url") or ""), self._saved_key(vendor), **get)[1].models
        key = self._saved_key(vendor)
        return keydoctor.diagnose(vendor, key, **get).models if key else []

    def _catalog_rows(self, out: dict) -> list[dict]:
        cat = self._catalog("openrouter") if self._catalog else _sample_catalog() if self.fake else catalog.load("openrouter")
        out["date"] = cat.date
        usable = [m for m in cat.models if m.runs_nova()]
        want = models_mod.default_model("openrouter")
        if want not in {m.id for m in usable}:
            fast = sorted((m for m in usable if m.tag() == "fast"), key=lambda m: (m.price_in < 0, m.price_in, m.id))
            want = fast[0].id if fast else (usable[0].id if usable else want)
        rows = []
        for m in usable:
            maker, logo = MAKERS.get(m.maker, (m.maker.replace("-", " ").title(), ""))
            name = m.name.split(": ", 1)[1] if ": " in m.name else m.name
            rows.append({"id": m.id, "name": name, "maker": maker, "logo": logo, "tag": m.tag(), "recommended": m.id == want})
        return sorted(rows, key=lambda r: (not r["recommended"], r["maker"].lower(), r["name"].lower()))

    def check_model(self, model: str, vendor: str = "", save: str = "") -> dict:
        """One small real request with this model. A problem turns the mascot red with the reason."""
        model = str(model or "").strip()
        if not model or len(model) > 120:
            raise BadRequest("That model name does not look right.")
        vendor = vendor or str(self._provider().get("name") or "anthropic")
        if vendor not in models_mod.ALL_PROVIDERS:
            raise BadRequest("Pick one of the providers listed.")
        base = str(self.choices().get("base_url") or self._provider().get("base_url") or "") if vendor == "openai-compatible" else ""
        res = modelcheck.sample(model) if self.fake else (self._checker or modelcheck.check)(vendor, model, base)
        with self._lock:
            checks = dict(self.store().setup().get("model_check") or {})
            checks[f"{vendor}:{model}"] = {k: res.get(k) for k in ("ok", "code", "title", "detail", "fix", "fix_url", "fix_label",
                                                                  "say", "mood")}
            self.store().update(model_check=checks)
            if res.get("ok") and save == "settings":
                self._apply({"provider.name": vendor, "provider.model": model})
                res["saved"] = True
        self.mascot = {"mood": {"ok": "happy", "warn": "puzzled", "red": "alarm"}.get(res.get("mood"), "puzzled"),
                       "say": res.get("say", ""), "title": res.get("title", "")}
        self.problem(SimpleNamespace(mood=res.get("mood", "warn"), title=res.get("title", ""), fix=res.get("fix", "")))
        res["mascot"] = dict(self.mascot)
        return res

    # -- the user's voice ----------------------------------------------------------------------------------------
    def voice(self, do: str) -> dict:
        """{state: off | learning | testing | learned | failed | none, have, need, note, fails, passed, hears, sentences} from the running
        Nova."""
        if do not in ("start", "status", "stop", "forget"):
            raise BadRequest("Use start, status, stop or forget.")
        if self.fake:
            if do in ("stop", "forget"):
                self._lesson_at = None
            if do == "start":
                self._lesson_at = time.time()
            at = getattr(self, "_lesson_at", None)
            said = min(4, int((time.time() - at) / 2.5)) if at else 0
            state = "off" if not at else ("learning", "learning", "learning", "testing", "learned")[said]
            got = {"ok": True, "state": state, "have": min(said, 3), "need": 3, "note": "", "fails": [],
                   "passed": said == 4, "listening": bool(at) and said < 4, "hears": bool(at) and said < 4}
        else:
            got = self.nova({"cmd": "voice_lesson", "do": do})
            if not got.get("ok"):
                got = {"state": "off", "note": "Nova is not running. Open Nova again."}
            mic = next((c for c in self.permission_cards()["cards"] if c["name"] == "Microphone"), {})
            got["mic"] = bool(mic.get("ok"))
        if got["state"] == "failed":
            got["report"] = report_url("Voice ID did not learn my voice", {"Tries": got["fails"]})
        return {"mic": True, **got, "sentences": voiceid.ENROLL_SENTENCES}

    # -- downloads ------------------------------------------------------------------------------------------
    def download(self, do: str) -> dict:
        with self._lock:
            if do == "start":
                if self.job is None or self.job.state in ("error", "paused", "done"):
                    items = self.plan()
                    if not self.fake:
                        chk = md.disk_check(items)
                        if not chk["ok"]:
                            return {"state": "error", "message": chk["message"], "fraction": 0}
                    self.job = md.SampleJob(items) if self.fake else md.Job(items, connections=self._connections())
                self.job.start()
            elif do == "stop":
                if self.job:
                    self.job.stop()
            else:
                raise BadRequest("Use start or stop.")
        return self.download_progress()

    def _connections(self) -> int:
        """downloads.connections from the settings (8 when it cannot be read)."""
        try:
            return int(self.b._prefs_store().get().get("downloads", {}).get("connections") or md.DEFAULT_CONNECTIONS)
        except Exception:
            return md.DEFAULT_CONNECTIONS

    def download_progress(self) -> dict:
        if self.job is None:
            items = self.plan()
            total = sum(it.size for it in items)
            have = 0 if self.fake else sum(it.size if it.installed() else it.have_bytes() for it in items)
            return {"state": "idle", "fraction": have / total if total else 1.0, "total_text": md.human(total),
                    "done_text": md.human(have), "need_text": md.human(total - have),
                    "items": [dict(it.view(), installed=False) if self.fake else it.view() for it in items],
                    "message": ""}
        p = self.job.progress()
        p["need_text"] = md.human(p["total"])          # the title keeps the whole size while the bar moves
        return p

    # -- the last page: does it all work? ---------------------------------------------------------------------
    def ready(self, ask: bool = False) -> dict:
        """{items: [{id, name, state: ok | wait | bad, text, step?}], ok, download}. A download that stopped goes on."""
        if self.need() > 0 and (self.job is None or self.job.state == "paused"):
            self.download("start")
        dl = self.download_progress()
        here = dl["state"] in ("done", "idle") and (self.fake or self.need() == 0)
        if self.fake:
            got = {"ok": True, "hearing": here, "speaking": here, "deciding": here, "thinking": {"state": "ok", "message": ""}}
        else:
            got = self.nova({"cmd": "setup_check", "ask": ask})
        if not got.get("ok"):
            return {"items": [{"id": "nova", "name": "Nova", "state": "bad", "text": "Nova is not running. Open Nova again."}],
                    "ok": False, "download": dl}
        items = []
        mic = next((c for c in self.permission_cards()["cards"] if c["name"] == "Microphone"), {})
        if not mic.get("ok"):
            items.append({"id": "microphone", "name": "Microphone", "state": "bad", "step": "permissions",
                          "text": "Nova cannot hear you until it is on."})
        wait = "Downloading" if not here else "Starting"
        items += [{"id": i, "name": n, "state": "ok" if got.get(i) else "wait", "text": "" if got.get(i) else wait}
                  for i, n in (("hearing", "Hearing"), ("speaking", "Speaking"), ("deciding", "Quick decisions"))]
        t = got.get("thinking") or {}
        items.append({"id": "thinking", "name": "Thinking", "state": {"ok": "ok", "error": "bad"}.get(t.get("state"), "wait"),
                      "text": t.get("message") or ("" if t.get("state") == "ok" else "Asking your model"),
                      **({"step": "key"} if t.get("state") == "error" else {})})
        return {"items": items, "ok": all(i["state"] == "ok" for i in items), "download": dl}

    # -- permissions ----------------------------------------------------------------------------------------
    def permission_cards(self) -> dict:
        try:
            rows = {r["name"]: r for r in self.b.permissions()["permissions"]}
        except Exception:
            rows = {}
        cards = []
        for name, title, why in PERMISSIONS:
            r = rows.get(name)
            ok = bool(r and r.get("ok"))
            if self.fake and name == "Microphone":
                ok = True
            cards.append({"name": name, "title": title, "why": why, "ok": ok})
        missing = [c for c in cards if not c["ok"]]
        return {"cards": cards, "missing": missing, "all_ok": not missing}

    def open_permission(self, name: str) -> dict:
        return self.b.open_permission(name)

    # -- routing --------------------------------------------------------------------------------------------
    def route(self, method: str, rest: list, body: dict):
        match (method, rest):
            case ("GET", []):
                return self.view()
            case ("POST", []):
                return self.act(body)
            case ("POST", ["key"]):
                return self.test_key(body.get("vendor", ""), body.get("key", ""))
            case ("POST", ["signin"]):
                return self.signin_status()
            case ("POST", ["server"]):
                return self.connect_server(str(body.get("base_url") or ""), str(body.get("key") or ""))
            case ("POST", ["models"]):
                return self.models_of(str(body.get("vendor") or ""))
            case ("POST", ["model-check"]):
                return self.check_model(str(body.get("model") or ""), str(body.get("vendor") or ""), str(body.get("save") or ""))
            case ("POST", ["voice"]):
                return self.voice(str(body.get("do") or "status"))
            case ("POST", ["connections"]):
                return connections.view(self.b, self.nova, str(body.get("do") or "status"))
            case ("GET", ["download"]):
                return self.download_progress()
            case ("POST", ["download"]):
                return self.download(str(body.get("do", "")))
            case ("POST", ["ready"]):
                return self.ready(bool(body.get("ask")))
            case ("POST", ["permission"]):
                return self.open_permission(str(body.get("name", "")))
        return None

