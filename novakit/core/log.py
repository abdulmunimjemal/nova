"""Nova's log line: printed to stdout, which the launcher sends to the log file. Keys and typed text are
redacted first (novakit.safety.redact), so they never reach the log."""

from __future__ import annotations

import logging

from novakit.safety import redact


def log(msg) -> None:
    print(redact.log_line(msg), flush=True)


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
