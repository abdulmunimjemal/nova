"""The keys and models of setup: testing a key, saving it, what went wrong, the models a vendor offers and checking one."""
from __future__ import annotations

import time
from types import SimpleNamespace
from novakit.setup import flow as setup_flow
from novakit.setup import models as models_mod
from novakit.brain.providers import catalog
from novakit.brain.providers import keydoctor
from novakit.brain.providers import keys
from novakit.brain.providers import modelcheck
from novakit.ui import control
from novakit.ui.api_errors import BadRequest


MOODS = {"ok": "happy", "warn": "puzzled", "red": "alarm"}      # a verdict's mood: the mascot's face for it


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


class SetupKeys:
    """The keys and models of setup: testing a key, saving it, what went wrong, the models a vendor offers and checking one."""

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
            d = keydoctor.diagnose(vendor, key, probe=self._prefs()["setup"]["key_probe"], **kw)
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
        self.mascot = {"mood": MOODS[d.mood], "say": d.say, "title": d.title}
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
        speak = self._prefs()["setup"]["speak_problems"]
        try:
            # Only what is really broken turns Nova red: offline, busy or "could not check" would stay red for good.
            msg = f"{d.title}: {d.fix}" if d.mood == "red" else ""
            r = control.send({"cmd": "setup_problem", "message": msg[:160], "speak": speak and d.mood == "red"},
                             timeout=1.5)
            return bool(r.get("ok") and speak and msg)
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
        self.mascot = {"mood": MOODS.get(res.get("mood"), "puzzled"),
                       "say": res.get("say", ""), "title": res.get("title", "")}
        self.problem(SimpleNamespace(mood=res.get("mood", "warn"), title=res.get("title", ""), fix=res.get("fix", "")))
        res["mascot"] = dict(self.mascot)
        return res
