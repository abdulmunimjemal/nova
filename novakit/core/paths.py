"""Where Nova keeps things. One place for every folder, so a test or a tool patches it once.

    ROOT        the Nova source tree this copy runs from (nova.py lives here)
    DATA        ~/Library/Application Support/Nova: history, memory, skills, settings, models
    LOG_DIR     ~/Library/Logs/voice-assistant
    CONFIG_DIR  ~/.config/voice-assistant; KEY_DIR (one key per file) is inside it

Modules read these at call time (paths.DATA / "nova.db"), so patching paths.DATA moves every default.
data_dir() is DATA unless NOVA_DATA_DIR is set (the self-test, development, the window server's tests);
only the code that honored NOVA_DATA_DIR before uses it. Only version() reads the disk.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = Path.home() / "Library" / "Application Support" / "Nova"
LOG_DIR = Path.home() / "Library" / "Logs" / "voice-assistant"
CONFIG_DIR = Path.home() / ".config" / "voice-assistant"
KEY_DIR = CONFIG_DIR / "keys"


def data_dir() -> Path:
    """DATA, or the folder NOVA_DATA_DIR names."""
    env = os.environ.get("NOVA_DATA_DIR")
    return Path(env).expanduser() if env else DATA


def version() -> str:
    """Nova's version, from the VERSION file of the tree this copy runs from."""
    try:
        return (ROOT / "VERSION").read_text().strip() or "unknown"
    except OSError:
        return "unknown"


def python() -> str:
    """The program that runs Nova's own Python processes (its windows, the menu bar): NovaCore when Nova.app started
    Nova, so macOS calls them Nova (launcher/NovaCore.c), else this Python."""
    core = os.environ.get("NOVA_CORE", "")
    return core if core and os.environ.get("NOVA_PYTHON") and os.access(core, os.X_OK) else sys.executable
