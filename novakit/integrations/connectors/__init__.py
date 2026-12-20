"""Nova's connectors: Google (Gmail, Calendar) through gws, Slack and Notion. Each one is optional.

  lookups() -> every place that is connected and can be searched (_common.Lookup)
  google, slack, notion submodules for direct use (read_mail, create_draft, send_draft, events, ...)

Mail and calendar are read over everything that is connected in novakit/integrations/mailcal.py.
"""
from __future__ import annotations

from . import google, notion, slack
from ._common import Lookup

__all__ = ["lookups", "google", "slack", "notion"]


def lookups() -> list[Lookup]:
    return [x for mod in (google, slack, notion) if mod.configured() for x in mod.lookups()]
