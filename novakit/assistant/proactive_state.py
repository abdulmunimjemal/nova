"""The proactive loop's log, its state keys in the store and its limits."""
from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path
from novakit.core import paths


log = logging.getLogger("nova.proactive")
LOG_PATH = paths.LOG_DIR / "proactive.log"
# State keys in store.get_state / set_state
K_LAST_BRIEF = "proactive.last_brief_date"
K_LAST_BRIEF_AT = "proactive.last_brief_at"
K_LAST_CHECK = "proactive.last_check_at"
K_PENDING = "proactive.pending"
K_SENT = "proactive.sent_log"
K_URGENT = "proactive.urgent_log"
K_CALENDAR = "proactive.calendar"
K_HEADSUP = "proactive.meeting_headsup"
HEADSUP_MIN = 5
SERVICES_WAIT_MIN = 4       # a due brief waits this long for the look at the user's services
SERVICES_FRESH_MIN = 45     # read less than this ago: new enough for a brief
K_BRIEF_OFFERED = "proactive.brief_offered"   # the date the catch-up offered a brief missed in a sleep
MAX_ITEMS_PER_DIGEST = 40
SNIPPET_CHARS = 400
LOOKAHEAD_MIN = 60          # a calendar event starting this soon is a check item
ACTIVE_IDLE_S = 120         # keyboard or mouse used this recently: the user is at the Mac
MAX_PER_HOUR = 3            # normal notices delivered per hour at most
MIN_GAP_MIN = 15            # and at least this far apart
MAX_URGENT_PER_HOUR = 4     # a safety valve against alert storms


def _safe(fn, default):
    try:
        return fn()
    except Exception:
        log.exception("%s failed", getattr(fn, "__name__", "a call"))
        return default


def _clip(v, n=SNIPPET_CHARS) -> str:
    s = re.sub(r"\s+", " ", str(v or "")).strip()
    return s if len(s) <= n else s[: n - 3] + "..."


def setup_logging(path: Path = LOG_PATH) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    for h in log.handlers:
        if isinstance(h, RotatingFileHandler) and Path(h.baseFilename) == path:
            return
    h = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(h)
    log.setLevel(logging.INFO)
