"""How nova.py tells Nova.app's launcher that the user quit on purpose.

Nova.app (launcher/NovaLauncher.swift) runs nova.py as a child and starts it again when it crashes. A quit
the user asked for must not come back, so nova.py ends with QUIT_EXIT_CODE when it stops on purpose:
- menu bar "Quit Nova" (the control command "quit", which interrupts nova.py with SIGINT);
- SIGTERM sent to nova.py itself (install_sigterm_handler turns it into the same clean shutdown);
- Ctrl+C when nova.py runs in a terminal.
`nova stop` sends SIGTERM to the launcher, which interrupts nova.py and exits without restarting it.
The launcher also treats nova.py dying from SIGTERM or SIGINT (before this handler is in place) as a quit.
Any other exit (an exception, a crash, SIGKILL) is restarted, with the launcher's crash-loop limit.
"""
from __future__ import annotations

import signal

QUIT_EXIT_CODE = 86   # must match deliberateQuitCode in launcher/NovaLauncher.swift


def _on_sigterm(_signum, _frame):
    raise KeyboardInterrupt


def install_sigterm_handler() -> None:
    """SIGTERM shuts Nova down like Ctrl+C (the finally blocks run), then main() exits QUIT_EXIT_CODE."""
    signal.signal(signal.SIGTERM, _on_sigterm)
