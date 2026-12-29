"""Every area that registers a setting rule (novakit/settings/registry.py). Each process that may change settings (the
app, the settings window, the menu bar, the companion, the MCP server, the agents bridge, the setup flow, the command
line) imports this module at its start, so every rule is there before a setting changes. A new area with its own rule is
added here; tests/test_layers.py checks that every expected rule is registered and that each writer process, started
alone, can change a key of every area."""
from novakit.brain.decide import road  # noqa: F401  router.by
from novakit.brain.providers import http  # noqa: F401  provider.base_url
from novakit.hands import pointer  # noqa: F401  pointer.url
from novakit.voice.listen import engines, hotkeys  # noqa: F401  speech.language, speech.engine, speech.server_url, hotkeys.*
