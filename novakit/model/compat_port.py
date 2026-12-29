"""Every other provider's adapter: the provider adapters in novakit/brain/providers stream Nova's internal events and
the compatibility client (providers.wire.CompatClient) gives them the SDK's shape. None of the default provider's
request fields (thinking switches, fallbacks, fast mode) reach them: the client reads only what every provider has,
so no model here takes those. A web search runs on the provider's side when it has one."""
from __future__ import annotations

from novakit.model.port import ModelCaps, SDKShapedPort


class CompatPort(SDKShapedPort):
    def caps(self, model: str) -> ModelCaps:
        return ModelCaps(web_search=True)
