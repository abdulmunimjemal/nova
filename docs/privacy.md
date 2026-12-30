---
title: Privacy
description: What stays on your Mac, what leaves it, when and to whom, and the settings that change that.
---

# Privacy

Nova has no server of its own. What leaves the Mac goes to services you chose, under your own accounts. The one exception
is [anonymous reports](anonymous-reports.md) of what breaks: off unless you turn them on, and they carry no words, screen or names.

Ask **"Hey Nova, what leaves my Mac?"** for the answer with your settings. Nova also shows it once, the first time it reads
the screen.

## What stays on the Mac

The sound of your voice, your memory, history, settings, voiceprint and keys. While Nova is asleep, speech without its name (or
something that sounds like it) stays too.

??? note "Where each thing is kept"
    | What | Where |
    |---|---|
    | Settings, memory, skills, conversation and task history | `~/Library/Application Support/Nova/` |
    | Speech recognition (Fluid Speech Pro or Parakeet) and the local voice (Pocket TTS) | run on the Mac |
    | Your voiceprint | `voice/` in that folder, computed on the Mac. "Forget my voice" deletes it |
    | Location coordinates | `location.json` (mode 600), never logged |
    | Calls you said yes to | `nova.db`. Transcripts, and briefs with the passages they were made from, go after 30 days (`meetings.keep_transcript_days`); notes stay. Sound and pictures of shared screens are never stored |
    | Pages about meetings, people and projects | `memory/wiki/`, plain Markdown. Deleting a meeting removes its page and every fact that only it proves |
    | API keys | the login Keychain (service `Nova`); never printed, logged or put on a command line |
    | What you say, what Nova answers | the log, below. What Nova types for you is kept only as its length (`history.keep_typed_text`, off) |

## What leaves the Mac

| What | To whom | When |
|---|---|---|
| Your words as text, the conversation, the memory it needs | your model provider | every request your Mac cannot do alone |
| What else is said nearby | your model provider | for a few minutes after an answer, to tell whether it was for Nova |
| The text of the app in front, and screenshots | your model provider | screen tasks, and small quick checks during them |
| What you ask of a connected service | that service; the names of its tools and what they return go to your model provider, or to Claude Code's when only Claude Code reaches the service | when you ask. For mail and calendar also before meetings, for the brief and in regular checks (`checks.enabled`, on) |
| Your city, region, country and time zone, never coordinates | your provider's web search | with searches (`location.share_city_with_search`, on) |
| What a schedule needs to know, like "sunset" with your city | your provider's web search | when you schedule it, and again before the times run out |
| A location point | Apple, to name the place | unless `location.geocoder` is `offline` |
| A job for a coding agent | that agent's provider, under your account | when Nova hands one to Claude Code or Codex |

If the provider is a server on your own Mac, what goes to it stays on the Mac.

??? note "Once, or at setup"
    | What | To whom | When |
    |---|---|---|
    | The names of your connected services and their tools | your model provider (for Claude Code: its provider) | once when they are found, never before you agreed in setup, to learn which tools only look |
    | Model downloads | Hugging Face, GitHub | in setup, and when you pick another local model |

??? note "Only when you turn it on"
    | What | To whom | Setting |
    |---|---|---|
    | The sound of your voice | your live provider, or OpenAI | Live mode (`live.provider`), or `speech.engine` set to `openai` |
    | The text of replies | your cloud voice provider | `voice.engine` |
    | Speech without Nova's name while it is asleep | your model provider | `speech.decide` set to `model` |
    | Hourly looks into connected services, with look-up tools only | those services and your model provider | `checks.services` |
    | Mail and calendar through `gws` | Google | when you signed in with it |
    | Slack and Notion with your own tokens | Slack, Notion | `accounts.slack.enabled`, `accounts.notion.enabled` |
    | Update checks | the feed in `updates.source` | `updates.check_daily` |
    | [Anonymous reports](anonymous-reports.md) of what breaks | PostHog (US), for Nova's makers | `telemetry.enabled` |

## What Nova does without asking

Nothing is sent, posted, deleted, paid or bought that you did not ask for: such a step asks first. Set `safety.level` to `careful`,
and it asks even when you did. Mail from your Google account is a draft until you say send.

## Switches

Change any of them by voice or in the [settings](configuration.md).

??? note "What Nova sees and keeps"
    - `capture.private_app`: read and capture only this app. `capture.hidden_apps`: never these.
    - `privacy.app_notes` (on): short notes Nova keeps per app.
    - `privacy.run_logs` and `history.keep_typed_text`: both off.
    - `location.source` (device, timezone, manual), `location.geocoder` (apple, offline), `location.share_city_with_search`.

### Calls

??? note "Before, during and after a call"
    - **Briefs** (`meetings.brief`, on): before a meeting, the invitation, earlier notes, matching memory pages and what a search
      in your connected mail, files, Slack and Notion found go to the model provider. It only reads. `meetings.look_up` off: no
      searches, in briefs or calls.
    - **Help** (`meetings.assist`, ask): nothing is transcribed, stored or sent until you say yes to that call. The Mac makes the
      text. With help on, the text so far goes to the model provider; afterwards the transcript goes there for the notes
      (`meetings.notes`) and once to find missing names.
    - **The call's window**, only that one and only after your yes: its picture goes to the model when it changed clearly
      (`meetings.read_shared_screen`, on), and only the description is kept. Its text goes there to see who takes part and speaks
      (`meetings.names`, on).
    - **Voices** are told apart on the Mac. Their voiceprints stay in memory and are gone within minutes after the call.
    - **What stays:** `meetings.store` (keep, notes_only, nothing), `meetings.keep_transcript_days` (30), `meetings.my_words`
      (when_unmuted: what you say while muted is left out, when Nova can see that you are), `meetings.remember` (memory pages).
      Delete one meeting or all in the window, with everything about them.
    - **The others** may have to agree before a call becomes text. The offer has a sentence for the chat.

### Other programs

??? note "Services, coding agents and other assistants"
    - **Connected services** (`agents.actions`, on): Nova reads the settings files of programs on this Mac to find them. It keeps
      their names and the names of their tools, never a key, token or header: those are read when a service starts and given only
      to it. Sign-ins of Codex and Claude Code stay there, and what only Claude Code reaches runs through it, with its provider.
      Leave a service out in Settings, or with `checks.services_skip`.
    - **Coding agents** (`agents.delegate`, on): questions about your folders are read-only unless `agents.delegate_can_edit` is on.
      For something you ask to be made (`agents.build_jobs`, on), the agent may write files, run commands and use the web in a new
      folder under `Documents/Nova Work`, without asking about each. Only you can start that.
    - **Hermes and OpenClaw**: if installed, Nova imports what they know about you and reads it again when it changes. Off:
      `agents.hermes.enabled`, `agents.openclaw.enabled`. Writing back only with `agents.share` set to `both`.
      `agents.never_share` lists words that are never shared (passwords, tokens, screenshots).
    - **Nova's MCP server**: off. When on, it listens on 127.0.0.1 only, needs a token and starts in dry-run mode.

## The log and the memory check

??? note "The log"
    `~/Library/Logs/voice-assistant/nova.log` holds what Nova heard you say and what it answered, to find problems. Only your macOS
    user can read it. It is never sent anywhere. Above 20 MB it starts anew, and one older part is kept. Read it before you share it.

??? note "The memory check"
    Memory, skills, skill packs and imported notes are scanned for injected instructions and secrets, before they are saved and
    each time they are read.
