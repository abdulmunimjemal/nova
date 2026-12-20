"""The brain's model clients (KeyRing) and the check for a key that failed for account reasons
(account_problem): invalid, no permission, out of credits.
"""
import sys
import threading

from novakit.core import paths
from novakit.core.log import log
from novakit.brain import providers
from novakit.brain.providers import keys as keystore
from novakit.brain.providers import wire
from novakit import settings as settings_mod


class KeyRing:
    """The brain's model clients.

    Default provider (settings provider.name = "anthropic"): one Anthropic client per API key, in
    label order. Keys live in ~/.config/voice-assistant/keys/, one file per key (the file name is the
    label shown in logs; the key itself is never printed), and are copied into the macOS Keychain
    (service "Nova") with the files kept as the fallback. When a key fails for account reasons
    (invalid, no permission, out of credits) the assistant moves to the next key and retries the
    same turn.

    Any other provider (novakit/brain/providers/): one client that takes the same calls, built from the
    provider settings block and rebuilt when that block changes. A missing key gives a client that
    raises an error naming the fix.
    """

    def __init__(self, start: str | None = None, settings=None):
        self._settings = settings
        self._sig = None
        self.i = 0
        self._build()
        if start:
            names = [n for n, _ in self.entries]
            if start not in names:
                sys.exit(f"No key named {start!r}. Have: {', '.join(names)}")
            self.i = names.index(start)
        if self._setting("keys", {}).get("keychain", True):
            threading.Thread(target=self._migrate, daemon=True).start()

    def _setting(self, name, default):
        try:
            if self._settings is None:
                self._settings = settings_mod.Settings()
            return self._settings.get().get(name, default)
        except Exception:
            return default

    @staticmethod
    def _migrate():
        try:
            moved = keystore.migrate_files()
            if moved:
                log(f"  (copied {len(moved)} key file(s) into the Keychain; files kept as the fallback)")
        except Exception as e:
            log(f"  (keychain copy skipped: {type(e).__name__})")

    def _build(self):
        p = providers.settings_block({"provider": self._setting("provider", {})})
        self._sig = tuple(sorted(p.items()))
        self.vendor = p["name"]
        if self.vendor != "anthropic":
            self.entries = [providers.client_for_settings({"provider": p})]
            self.i = 0
            return
        use_kc = bool(self._setting("keys", {}).get("keychain", True))
        try:
            # Only Anthropic keys: the same folder also holds Slack and Notion tokens, never sent to Anthropic.
            services = tuple(s.strip() for s in str(self._setting("keys", {}).get("services") or "Nova").split(",")
                             if s.strip())
            keys = keystore.anthropic_keys(use_keychain=use_kc, services=services)
        except Exception:
            files = sorted(p for p in paths.KEY_DIR.glob("*") if p.is_file() and not p.name.startswith("."))
            keys = [(f.name, f.read_text().strip()) for f in files]
            keys = [(n, k) for n, k in keys if k.startswith("sk-ant-")]
        import anthropic        # lazy: a heavy library (about 0.7 s); the menu bar imports this module only for the doctor
        self.entries = [(n, anthropic.Anthropic(api_key=k)) for n, k in keys]
        if not self.entries:  # fall back to ANTHROPIC_API_KEY or an `ant auth login` profile
            try:
                self.entries = [("default", anthropic.Anthropic())]
            except Exception:
                self.entries = [("default", wire.MissingKeyClient(wire.MissingKey("anthropic", "ANTHROPIC_API_KEY", "Anthropic")))]
        self.i = min(self.i, len(self.entries) - 1)

    def _refresh(self):
        """Rebuild when the provider settings changed (voice or the Nova window)."""
        try:
            p = providers.settings_block({"provider": self._setting("provider", {})})
            if tuple(sorted(p.items())) != self._sig:
                self._build()
        except Exception:
            pass

    @property
    def label(self):
        return self.entries[self.i][0]

    @property
    def client(self):
        self._refresh()
        return self.entries[self.i][1]

    def rotate(self):
        self.i = (self.i + 1) % len(self.entries)


def account_problem(e: Exception) -> bool:
    import anthropic        # lazy: see KeyRing._build
    if isinstance(e, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)):
        return True
    return isinstance(e, anthropic.BadRequestError) and "credit balance" in str(e).lower()
