"""What leaves your Mac (ported from Freefall Disclosure.swift): one plain statement of what Nova sends and to whom,
shown once (a notification the first time Nova reads the screen) and recorded, and available any time by voice
("what leaves my Mac?").

Nova already runs for its owner, so the disclosure never blocks it: it is shown, the time is stored
(store state "disclosure_shown_at"), and Nova goes on.
"""
from __future__ import annotations

import contextlib
import time
from urllib.parse import urlsplit

STATE_KEY = "disclosure_shown_at"
_COMPANIES = {"anthropic.com": "Anthropic", "openai.com": "OpenAI", "openrouter.ai": "OpenRouter",
              "googleapis.com": "Google", "deepseek.com": "DeepSeek"}


def company_for(base_url: str) -> str:
    host = (urlsplit(str(base_url or "")).hostname or "").lower()
    if host in ("localhost", "127.0.0.1", "::1"):
        return ""
    for dom, name in _COMPANIES.items():
        if host == dom or host.endswith("." + dom):
            return name
    return host or "the model provider"


def destination(client=None) -> str:
    """Where screen text and screenshots go: the model provider's company (never a model name)."""
    url = ""
    with contextlib.suppress(Exception):
        url = str(getattr(client, "base_url", "") or "")
    return company_for(url or "https://api.anthropic.com") or "nowhere (a model on this Mac)"


def text(client=None, settings: dict | None = None) -> str:
    s = settings or {}
    dest = destination(client)
    cap = s.get("capture") or {}
    accounts = s.get("accounts") or {}
    speech, voice, checks = s.get("speech") or {}, s.get("voice") or {}, s.get("checks") or {}
    live = str((s.get("live") or {}).get("provider") or "off")
    hears = "OpenAI" if speech.get("engine") == "openai" else ""
    speaks = {"openai": "OpenAI", "openrouter": "OpenRouter", "auto": "OpenAI or OpenRouter, when you have a key for one,"}.get(
        str(voice.get("engine") or "local"), "")
    lines = ["What leaves your Mac:"]
    if live != "off":
        lines.append(f"- Live mode is on: while you talk to Nova your voice itself goes to {live}, and its voice comes back.")
    lines.append(f"- Your voice goes to {hears} to be turned into text." if hears else
                 "- Your voice is turned into text on this Mac" + (" the rest of the time." if live != "off" else ". The sound never leaves it."))
    lines.append(f"- Your words, as text, go to {dest}, the model provider. " + (
        f"What Nova answers goes to {speaks} to be spoken." if speaks else "The reply is spoken by a voice on this Mac."))
    lines.append(f"- For a few minutes after an answer, what is said without Nova's name goes to {dest} too, to tell whether it was for Nova. "
                 + ("So does what is said near the Mac while Nova is asleep (speech.decide)." if speech.get("decide") == "model" else
                    "While Nova is asleep, speech stays on this Mac unless it has Nova's name in it, or something that sounds like it."))
    lines += [
        f"- When you ask for something on the screen, the text of the app in front (buttons, fields, page text) "
        f"and, when needed, screenshots go to {dest}. Quick checks (is it done, did the screen change) send a "
        f"small screenshot to {dest} too.",
        "- What Nova types for you is kept out of its logs. What you say and what it answers is in its log file, on this Mac; run logs "
        "are " + ("on." if (s.get("privacy") or {}).get("run_logs") else "off."),
    ]
    if cap.get("private_app"):
        lines.append(f"- Private mode is on: only {cap['private_app']} is read or captured.")
    if cap.get("hidden_apps"):
        lines.append("- Hidden from capture: " + ", ".join(cap["hidden_apps"]) + ".")
    on = [k for k, v in accounts.items() if isinstance(v, dict) and v.get("enabled")]
    if any(k.startswith("google") for k in on):
        lines.append("- Mail and calendar are read from Google through your own sign-in; drafts stay drafts until "
                     "you say send.")
    if "slack" in on or "notion" in on:
        lines.append("- Slack and Notion are read with your own tokens, only when Nova checks them.")
    if (s.get("meetings") or {}).get("assist", "ask") != "off":
        lines.append(f"- In a call, after your yes, what is said is turned into text on this Mac and goes to {dest} for help "
                     "and notes, with pictures of shared screens unless you turn that off. Text and notes are kept on this Mac; "
                     "sound and pictures are not.")
    if checks.get("enabled", True) and checks.get("services"):
        lines.append("- Every hour or so Nova looks for news in the services you connected in other programs, under your accounts; what it "
                     f"finds goes to {dest} (checks.services).")
    if (s.get("agents") or {}).get("delegate", True):
        lines.append("- When Nova hands a job to your own Claude Code or Codex, the question goes to that tool's "
                     "own provider (Anthropic or OpenAI) under your own account, and the agent reads files in the "
                     "project folder; it changes files there only if you allowed it (agents.delegate_can_edit).")
        if (s.get("agents") or {}).get("build_jobs", True):
            lines.append("- When you ask for something to be made (a deck, a document, a script), the agent works "
                         "in a new folder of its own under Documents/Nova Work, where it may create files and run "
                         "commands, then a second pass reviews the result (agents.build_jobs).")
    if (s.get("telemetry") or {}).get("enabled"):
        lines.append("- Anonymous reports of what breaks (what failed and how long it took, never words, screen or names) "
                     "go to Nova's makers when Nova has a project key to send them with (telemetry.enabled).")
    return "\n".join(lines)


def ensure_shown(store, notify=None, client=None, settings: dict | None = None) -> bool:
    """Show the disclosure once ever and record when. Returns True when it was shown now. Never blocks Nova."""
    try:
        if store.get_state(STATE_KEY):
            return False
        store.set_state(STATE_KEY, time.time())
    except Exception:
        return False
    if notify is not None:
        try:
            dest = destination(client)
            notify("What leaves your Mac", f"Nova sends what it reads on screen and your words (as text) to {dest}. "
                   "Ask Nova \"what leaves my Mac\" for details.")
        except Exception:
            pass
    return True
