"""The model boundary: one port per provider kind, typed events, capabilities and errors (port.py)."""
from novakit.model.port import ModelCaps, ModelError, ModelEvent, ModelPort, from_sdk, sdk_events  # noqa: F401
from novakit.model.anthropic_port import AnthropicPort
from novakit.model.compat_port import CompatPort
from novakit.brain.providers.wire import CompatClient


def port_for(keys) -> ModelPort:
    """The port for a key ring: the default provider's SDK client, or the compatibility client of any other."""
    client = getattr(keys, "client", None)
    vendor = str(getattr(keys, "vendor", "anthropic") or "anthropic")
    if vendor == "anthropic" and not isinstance(client, CompatClient):
        return AnthropicPort(client)
    return CompatPort(client)
