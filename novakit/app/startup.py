"""Startup helpers: the model label for the Ready line and the one-time settings migrations."""

import json
from pathlib import Path
from novakit.core import paths
from novakit.core.log import log
from novakit.brain import providers
from novakit.settings import chat as chat_settings


# ---------------------------------------------------------------- Nova
def model_label(keys, args) -> str:
    """The provider and model the brain really uses, for the startup log: the --model flag only applies to the
    default provider; any other provider takes its model from the provider settings block."""
    vendor = str(getattr(keys, "vendor", "") or "anthropic")
    if vendor == "anthropic":
        return f"anthropic {args.model}"
    try:
        p = providers.settings_block({"provider": keys._setting("provider", {})})
        model = p.get("model") or providers.DEFAULT_MODELS.get(vendor, "") or "(no model set)"
    except Exception:
        model = "(unknown model)"
    return f"{vendor} {model}"


# (name in the marker file, setting, the old default, the new one)
MOVED_DEFAULTS = (
    ("speech.act_early.work", "speech.act_early", "instant", "work"),     # begin tasks while they talk
    ("screen_tasks.max_rounds.none", "screen_tasks.max_rounds", 40, 0),       # no step limit
    ("screen_tasks.max_seconds.none", "screen_tasks.max_seconds", 120, 0),    # no time limit
    ("screen_tasks.settle_s.08", "screen_tasks.settle_s", 1.5, 0.8),          # the screen is watched closely now
    ("speech.early_pause_ms.190", "speech.early_pause_ms", 250, 190),     # in time for the turn check
    ("speech.early_pause_ms.120", "speech.early_pause_ms", 190, 120),     # a sure end comes sooner (sure_silence_ms)
    ("capture.display.pointer", "capture.display", "front", "pointer"),  # with several monitors, where the mouse is
    ("chat.style.personality", "chat.style", chat_settings.OLD_STYLE, chat_settings.DEFAULT_STYLE),  # a personality of Nova's own
)


def migrate_settings_once(settings, marker=None) -> list[str]:
    """One-time fixes to the user's saved settings, each done once (a marker file remembers), so a later choice
    of their own is never undone: a saved old default moves to the new one (MOVED_DEFAULTS). Returns what changed."""
    marker = Path(marker) if marker else paths.DATA / "migrations.json"
    try:
        done = json.loads(marker.read_text()) if marker.exists() else []
    except Exception:
        done = []
    done = [d for d in done if isinstance(d, str)] if isinstance(done, list) else []
    changed = []
    for name, key, old, new in MOVED_DEFAULTS:
        if name in done:
            continue
        try:
            group, field = key.split(".")
            if (settings.get().get(group) or {}).get(field) == old:
                settings.update({key: new}, source="migration")
                changed.append(f"{key} {old} -> {new}")
            done.append(name)
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(json.dumps(done))
        except Exception as e:
            log(f"(settings migration skipped: {type(e).__name__})")
    return changed
