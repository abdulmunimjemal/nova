"""Nova's log line: printed to stdout, which the launcher sends to the log file. Keys and typed text are
redacted first by the redactor the safety layer gives it (novakit/safety/redact.py calls use_redactor when it is
imported), so core imports nothing above it."""

from __future__ import annotations

import logging
from typing import Callable

_redact: Callable[[object], str] | None = None


def use_redactor(fn: Callable[[object], str]) -> None:
    global _redact
    _redact = fn


def log(msg) -> None:
    print(_redact(msg) if _redact is not None else str(msg), flush=True)


class _ToNovaLog(logging.Handler):
    """Lines from Nova's modules that use logging (nova.proactive, nova.connectors...) into Nova's own log:
    the email checks were invisible before."""

    def emit(self, record):
        try:
            name = record.name.split(".", 1)[-1]
            log(f"  ({name}: {record.getMessage()})")
        except Exception:
            pass


def route_module_logs(level=logging.INFO) -> None:
    """Send the "nova" logger tree to the log, once."""
    root = logging.getLogger("nova")
    if not any(isinstance(h, _ToNovaLog) for h in root.handlers):
        root.addHandler(_ToNovaLog())
    root.setLevel(level)
