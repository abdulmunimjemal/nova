"""Which models and provider Nova uses: the names settings checks (merged into settings.DEFAULTS by its owner).

smart_model.model  the smart model for hard questions (novakit/brain/think.py)
provider.name      one of PROVIDERS, also said in other words (ALIASES); novakit/brain/providers reads the same table
"""
from __future__ import annotations

from novakit.settings import schema, values
from novakit.settings.schema import S, section

SMART_MODEL = "claude-opus-5-5"
PROVIDERS = ("anthropic", "openai", "gemini", "openrouter", "chatgpt", "openai-compatible", "demo")  # demo: brain/providers/demo.py
ALIASES = {"google": "gemini", "codex": "chatgpt", "open router": "openrouter", "chat gpt": "chatgpt",
           "chatgpt plan": "chatgpt", "chatgpt sign-in": "chatgpt", "demo model": "demo",
           "other": "openai-compatible", "another server": "openai-compatible", "local": "openai-compatible"}


def canonical(name: str) -> str:
    n = (name or "").strip().lower()
    return ALIASES.get(n, n)


SETTINGS = section(
    "The model",
    S("smart_model.model", SMART_MODEL, values.matching(r"\S{1,120}", "one model name", empty=False),
      "A stronger model for hard requests and stuck tasks."),
)
DEFAULTS = schema.defaults(SETTINGS)
validate = schema.validator(SETTINGS)
