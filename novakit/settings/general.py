"""The settings that belong to no one area: the day's schedule, the model, safety, accounts, pointing, the provider,
live mode and updates. Declared like every area (novakit/settings/schema.py); the order here is the order of
settings.json and of the key list the settings tool shows the model."""
from __future__ import annotations

import re
from typing import Any

from novakit.settings import models, values
from novakit.settings.schema import S, External, section

# A model id (the lower-case names the Anthropic models have) and the looser ids other providers use.
_MODEL_ID = r"[a-z0-9][a-z0-9.\-]{2,80}"
_PROVIDER_MODEL = r"[A-Za-z0-9][A-Za-z0-9._:/@+\-]{0,199}"
_PROVIDER_MODEL_RE = re.compile(_PROVIDER_MODEL)
_REASONING_MODES = ("off", "minimal", "low", "medium", "high", "omit")
_LIVE_TEXT = values.matching(r"[A-Za-z0-9][A-Za-z0-9._:/\-]{0,80}", "a name like the provider's model or voice id")


def _services_skip(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    names = values.items(value)
    ok = len(names) <= 50 and all(len(n) <= 60 for n in names)
    return (names, None) if ok else (None, "checks.services_skip takes up to 50 names of services.")


def _keychain_names(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    names = values.items(value, r"\s*,\s*")
    if not names or any(not re.fullmatch(r"[A-Za-z0-9 ._-]{1,40}", n) for n in names):
        return None, "keys.services must be Keychain entry names separated by commas, like: Nova, Nova-backup."
    return ", ".join(names), None


def _guard_box(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    s = str(value).replace(" ", "")
    return values.matching(r"-?\d+,-?\d+,-?\d+,-?\d+", "x0,y0,x1,y1 or empty")(key, s)


def _live_url(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    s, err = values.matching(r"https://[^\s@/]+(/[^\s@]*)?", "an https:// address without credentials")(key, value)
    return (None, err) if err else (s.rstrip("/"), None)


def _reasoning(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    """provider.reasoning: empty (learned), one mode for every model, or "model=mode" pairs with commas."""
    bad = "provider.reasoning must be empty, a mode (off, minimal, low, medium, high, omit) or model=mode pairs."
    out = []
    for part in values.items(str(value if value is not None else "").lower(), r"\s*,\s*"):
        model, eq, mode = part.rpartition("=")
        model, mode = model.strip(), mode.strip()
        if mode not in _REASONING_MODES or (eq and not _PROVIDER_MODEL_RE.fullmatch(model)):
            return None, bad
        out.append(f"{model}={mode}" if eq else mode)
    if len(out) > 40 or sum(1 for x in out if "=" not in x) > 1:
        return None, bad
    return ", ".join(out), None


def _sort(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    """OpenRouter's choice of serving company; empty is OpenRouter's own (default)."""
    s = str(value if value is not None else "").strip() or "default"
    return values.choice("auto", "latency", "throughput", "price", "default")(key, s)


def _rules(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    if not isinstance(value, list):
        return None, "rules must be a list of sentences."
    return [r.strip() for r in value if isinstance(r, str) and r.strip()], None


def _updates_source(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    s = str(value if value is not None else "").strip()
    if s and not (s.lower().startswith(("https://", "file://")) or s.startswith(("/", "~"))):
        return None, "updates.source must be a folder like ~/Nova-updates, a file:// or https:// address, or empty."
    return (s, None) if len(s) <= 1000 else (None, "updates.source is too long (keep it under 1000 characters).")


def _provider_name(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    return values.choice(*models.PROVIDERS)(key, models.canonical(str(value if value is not None else "").strip()))


SETTINGS = (
    *section(
        "Day and schedule",
        S("brief.enabled", True, values.on_off, "The morning brief."),
        S("brief.time", "08:30", values.clock, "When the brief is due; it comes once a day, when the Mac is first used after that."),
        S("brief.rule", ("at brief time if the laptop is open and in use, otherwise the first time the laptop "
                         "is used after that time; at most once a day"),
          values.line(1000, "a sentence"), "The brief's timing rule, in words."),
        S("quiet_hours", ["22:00", "07:00"], values.clock_span, "Silence from the first time to the second."),
    ),
    *section("Hearing and speaking",
             S("stay_awake_min", 3, values.number(0.25, 240), "Minutes Nova keeps listening without the wake word after a reply.")),
    *section("This Mac",
             S("memory_limit_gb", 8, values.number(3, 20),
               "Above this much memory Nova restarts itself at a free moment (at twice this, at once).")),
    *section("The model",
             S("compact_at_tokens", 60000, values.number(10_000, 400_000, int),
               "How long a conversation grows (in tokens) before it is summarized.")),
    *section(
        "Day and schedule",
        S("urgent_breaks_quiet_hours", True, values.on_off, "Urgent items still come through in quiet hours."),
        S("checks.enabled", True, values.on_off, "Regular checks of mail, calendar, Slack and Notion."),
        S("checks.busy_days", ["Mon", "Tue", "Wed", "Thu", "Fri"], values.weekdays, "The days checks run at the busy pace."),
        S("checks.busy_start", "09:00", values.clock, "When the busy pace starts."),
        S("checks.busy_end", "19:00", values.clock, "When the busy pace ends."),
        S("checks.busy_every_min", 30, values.number(5, 1440, int), "Minutes between checks in busy hours."),
        S("checks.other_every_min", 120, values.number(5, 1440, int), "Minutes between checks the rest of the time."),
        S("checks.style", "balanced", values.choice("quiet", "balanced", "eager"), "How much the checks tell: quiet, balanced or eager."),
        # what is new in the services the user connected to their own agent (novakit/integrations/services.py), read-only.
        # Off until the user wants it: it runs their coding agent, on their plan
        S("checks.services", False, values.on_off,
          "Also look for news in the services you connected to your coding agent (look-up tools only)."),
        S("checks.services_every_min", 60, values.number(5, 1440, int), "At most this often, in minutes."),
        S("checks.services_skip", [], _services_skip, "Services Nova never starts, reads or acts in."),
        S("speak_policy", "speak only if urgent; never during a call or meeting; otherwise notification plus mascot",
          values.line(1000, "a sentence"), "When Nova speaks on its own, and when it shows a notification."),
    ),
    *section(
        "Accounts, agents and calls",
        S("accounts.google.enabled", True, values.on_off, "Watch the Google account (through gws)."),
        S("accounts.google.config_dir", "~/.config/gws", values.path("~/.config/gws", empty=False),
          "The gws config folder of that account; more accounts: ~/.config/gws-NAME."),
        S("accounts.slack.enabled", False, values.on_off, "Watch Slack."),
        S("accounts.slack.token_file", "~/.config/voice-assistant/keys/slack", values.path("~/.config/voice-assistant/keys/slack", "file", empty=False),
          "The file holding the Slack token."),
        S("accounts.notion.enabled", False, values.on_off, "Watch Notion."),
        S("accounts.notion.token_file", "~/.config/voice-assistant/keys/notion", values.path("~/.config/voice-assistant/keys/notion", "file", empty=False),
          "The file holding the Notion token."),
    ),
    *section("Day and schedule", S("rules", [], _rules, "Your standing rules, in your own words.")),
    *section(
        "The model",
        S("model", "claude-opus-5-5", values.matching(_MODEL_ID, "a model id", empty=False), "The main model."),
        # The model for briefs, checks, reflection and compaction. Empty = the provider's fast model.
        S("background_model", "", values.matching(_MODEL_ID, "a model id, or empty for the provider's fast model"),
          "The model for briefs, checks, learning and compaction; empty is the provider's fast model."),
        S("learning.reflect_after_sessions", True, values.on_off, "Reflect on a conversation after it ends, to remember what matters."),
        S("learning.min_user_messages", 1, values.number(0, 50, int), "Fewest messages from you that a conversation needs to be reflected on."),
        S("learning.reflect_wait_ms", 150, values.number(0, 1000, int),
          "The most a conversation's first reply waits for a reflection still running."),
        S("learning.update_check", True, values.on_off, "A second small call when a new memory may replace an older one."),
        S("memory.active_tokens", 1500, values.number(300, 8000, int),
          "What is always in the prompt about you, in tokens; the rest comes back when it bears on the request."),
    ),
    # The safety gate (novakit/safety). confirmations off: whatever would ask runs, except quitting and closing
    # (and signing), which always ask.
    *section(
        "Screen and hands",
        S("safety.level", "relaxed", values.choice("relaxed", "careful", "off"),
          "relaxed: what you asked for runs; careful: every risky step asks; off: only the most serious steps ask."),
        S("safety.confirmations", True, values.on_off, "Ask before a step that needs a yes."),
        S("safety.block_remote_scripts", True, values.on_off,
          "Never run a script fetched from the network; only you can turn this off, in the settings window."),
        S("safety.remember_yes", True, values.on_off, "A step you said yes to once runs next time without asking."),
        S("safety.go_ahead", True, values.on_off, '"Do it all, don\'t ask" covers the whole job, credentials apart.'),
        S("safety.risk_check", "model", values.choice("model", "offline"),
          "model: a fast model scores each risky action; offline: only the structure of the step decides."),
        S("safety.risk_model", "", values.matching(_MODEL_ID, "a model id, or empty for the fast model"),
          "The model that scores actions; empty is the fast model."),
        S("safety.risk_threshold", 0.6, values.number(0.05, 1.0), "The score from which an action asks."),
        S("safety.risk_timeout_s", 2.5, values.number(0.5, 10.0), "Seconds to wait for a score before the structure decides."),
        S("safety.raw_coordinates_strict", True, values.on_off, "Refuse a click at raw coordinates that is not on a known control."),
        S("safety.stale_frame_check", True, values.on_off, "Refuse an action on a screen that changed since the model saw it."),
        S("history.enabled", True, values.on_off, "Keep the history of past tasks."),
        S("history.keep_tasks", 200, values.number(10, 2000, int), "How many past tasks the history keeps."),
        S("history.keep_typed_text", False, values.on_off, "Keep typed text in the history; off keeps only its length."),
    ),
    # MCP server (novakit/integrations/mcp_server.py): other agents use Nova's screen through the same verbs as Freefall's.
    # 127.0.0.1 only, bearer token (Keychain NOVA_MCP_TOKEN).
    *section(
        "Accounts, agents and calls",
        S("mcp.enabled", False, values.on_off, "Nova as an MCP server for other agents (this Mac only, with a token)."),
        S("mcp.port", 8766, values.number(1024, 65535, int), "The port the MCP server listens on."),
        S("mcp.mode", "dry-run", values.choice("dry-run", "guide", "drive"),
          "dry-run: nothing runs; guide: never acts; drive: real input through the safety gate."),
        S("mcp.drive_consent", False, values.on_off, "Lets drive mode act; only you can set it."),
    ),
    # Pointer lane (novakit/hands/pointer.py): a grounding model does the mouse work for one short instruction.
    *section(
        "Screen and hands",
        S("pointer.grounder", "off", values.choice("off", "dexter", "model"),
          "A model for precise pointing: off, dexter (a server at url) or model (a vision model)."),
        S("pointer.url", "", External("novakit.hands.pointer"),
          "The address of the dexter server."),
        S("pointer.model", "", values.matching(r"[a-z][a-z0-9\-]{1,30}:[A-Za-z0-9._:/\-]{1,120}",
                                               "vendor:model, like openrouter:google/gemini-3.1-flash-lite"),
          "The vision model for pointing, as vendor:model."),
        S("pointer.max_seconds", 20, values.number(1, 120, int), "The most seconds one pointing job may take."),
        S("pointer.max_presses", 2, values.number(1, 10, int), "The most clicks one pointing job may make."),
        S("pointer.guard_box", "", _guard_box, "A box x0,y0,x1,y1 that clicks must stay inside; empty is the whole screen."),
        S("pointer.allow_cleartext", False, values.on_off, "Allow a dexter server without https."),
    ),
    # Which company runs Nova's brain (novakit/brain/providers/); model empty = that provider's default.
    *section(
        "The model",
        S("provider.name", "anthropic", _provider_name, "The company that runs the model."),
        S("provider.model", "", values.matching(_PROVIDER_MODEL, "a model id"), "The model; empty is the provider's default."),
        S("provider.background_model", "", values.matching(_PROVIDER_MODEL, "a model id"),
          "The background model; empty is the model."),
        S("provider.base_url", "", External("novakit.brain.providers.http"),
          "The server address for openai-compatible; empty is the company's own."),
        S("provider.effort", "", values.choice("", "none", "minimal", "low", "medium", "high", "xhigh"),
          "How hard the model thinks, for providers that take it."),
        S("provider.think", False, values.on_off, "Let the model think first, for providers that take it."),
        S("provider.sort", "auto", _sort, "OpenRouter only: which serving company (auto, latency, throughput, price, default)."),
        S("provider.reasoning", "", _reasoning, "OpenRouter only: the reasoning mode, for every model or as model=mode pairs."),
        S("provider.strict_tools", False, values.on_off, "Send tools marked strict as strict (adds about half a second to a first word)."),
        S("keys.keychain", True, values.on_off, "Read API keys from the macOS Keychain."),
        S("keys.services", "Nova", _keychain_names, "The Keychain entries keys are read from, in order, comma separated."),
    ),
    # Live mode (novakit/voice/live/): one always-on speech-to-speech session that hears and sees and runs Nova's tools.
    *section(
        "Hearing and speaking",
        S("live.provider", "off", values.choice("off", "gemini", "openai", "xai", "azure", "compatible"),
          "Speech to speech: off, gemini, openai, xai, azure or compatible."),
        S("live.model", "", _LIVE_TEXT, "The live model; empty is the provider's default."),
        S("live.voice", "", _LIVE_TEXT, "The live voice; empty is the provider's default."),
        S("live.speak", True, values.on_off, "Speak the replies of live mode."),
        S("live.silence_ms", 300, values.number(100, 3000, int), "Silence that ends a turn, in milliseconds."),
        S("live.base_url", "", _live_url, "The https address of the resource (azure) or server (compatible)."),
        S("live.check_provider", "", _LIVE_TEXT, "The yes/no verifier's provider; empty is the brain's own client."),
        S("live.check_model", "", _LIVE_TEXT, "The yes/no verifier's model; empty is the background model."),
    ),
    *section(
        "Place, setup and updates",
        S("updates.check_daily", False, values.on_off, "Tell you about a newer version once a day."),
        S("updates.source", "", _updates_source, "A folder, file:// or https:// address holding nova-update.json; empty is the default feed."),
    ),
)
