---
title: Privacy
description: What stays on your Mac, what leaves it, when and to whom, and the settings that change that.
---

# Privacy

Nova runs on your Mac. It has no server of its own and sends no telemetry. What leaves the Mac goes to services
you chose and set up yourself, under your own accounts and keys.

You can ask Nova at any time: **"Hey Nova, what leaves my Mac?"** It reads the current answer, built from your
settings. Nova also shows this statement once, as a notification, the first time it reads the screen.

## What Nova says when you ask

This is the text Nova builds (from `novakit/safety/disclosure.py`), shown here with the default settings:

- Your voice is turned into text on this Mac. The sound never leaves it.
- Your words, as text, go to the model provider. The reply is spoken by a voice on this Mac.
- For a few minutes after an answer, what is said without Nova's name goes to the model provider too, to tell whether it was for
  Nova. While Nova is asleep, speech stays on this Mac unless it has Nova's name in it, or something that sounds like it.
- When you ask for something on the screen, the text of the app in front (buttons, fields, page text) and, when
  needed, screenshots go to the model provider. Quick checks (is it done, did the screen change) send a small
  screenshot to the model provider too.
- What Nova types for you is kept out of its logs. What you say and what it answers is in its log file, on this Mac; run logs
  are off.

Depending on your settings it changes these lines, and adds others for Live mode, cloud voices, private mode, hidden apps, Google, Slack and Notion, and coding agents.
"The model provider" is replaced by the provider's name, or by "nowhere (a model on this Mac)" when the provider is
a local server.

## What stays on the Mac

| What | Where |
|---|---|
| Settings, memory, skills, conversation history and task history | `~/Library/Application Support/Nova/` |
| Speech recognition (Fluid Speech Pro or Parakeet) and the local voice (Pocket TTS) | run on the Mac |
| Voice ID (your voiceprint) | `~/Library/Application Support/Nova/voice/`, computed on the Mac |
| Location coordinates | `location.json` (mode 600), never logged |
| Calls you said yes to: transcript, notes, cards | `nova.db`; transcripts go after 30 days (`meetings.keep_transcript_days`), notes stay. Briefs, with the passages they were made from, go with the transcripts. Sound and pictures of shared screens are never stored |
| Pages about meetings, people and projects | `memory/wiki/`, plain Markdown; deleting a meeting removes its page and every fact that only it proves |
| API keys | the login Keychain (service `Nova`); never printed, logged or put on a command line |
| Logs | `~/Library/Logs/voice-assistant/`; typed text is kept only as its length unless `history.keep_typed_text` is on |

## What can leave the Mac, and when

| Data | Goes to | When |
|---|---|---|
| Your request as text, the conversation, memory entries the model needs | your model provider | every request that is not a single step done on the Mac |
| What is said near the Mac without Nova's name | your model provider | for a few minutes after an answer, to tell whether it was for Nova; while Nova is asleep only with `speech.decide` set to `model` (off by default) |
| Front app text, screenshots | your model provider | screen tasks and quick checks |
| Your voice audio | your live provider, or OpenAI transcription | only with Live mode (`live.provider`) or `speech.engine` set to `openai` |
| Reply text | your cloud voice provider | only with a cloud voice (`voice.engine`) |
| City, region, country, time zone (never coordinates) | your model provider's web search | when `location.share_city_with_search` is on (default) |
| A location point | Apple's geocoder | when `location.geocoder` is `apple` (default); `offline` uses a built-in city list |
| Mail and calendar requests | the mail or calendar service you connected in another program (or Google, through your own `gws` sign-in); what is found goes to your model provider | when you ask, before meetings, for the brief, and with the regular checks (`checks.enabled`) |
| Slack and Notion requests | Slack, Notion, with your tokens | when those accounts are on |
| A question or job | your coding agent's own provider, under your account | when Nova hands a job to Claude Code or Codex |
| A look or an action in a service you connected in another program (Codex, Claude Code or any program that keeps MCP servers in its settings) | that service, under your account there; the names of its tools and what they return go to your model provider. What only Claude Code reaches runs through Claude Code, with its provider | when you ask, and every hour with `checks.services` on (off by default), then with look-up tools only |
| The names of those services and their tools | your model provider (for Claude Code: its provider) | once when they are found, never before you agreed in setup, to learn what they are called and which tools only look |
| What a schedule needs to know (like "sunset", with your city) | your model provider's web search | when you schedule something whose times have to be looked up, and again before they run out |
| Model downloads | Hugging Face, GitHub | during setup, and when you pick another local model |
| Update checks | the feed you set in `updates.source` | only when `updates.check_daily` is on (off by default) |

Nova does not send, post, delete, pay or buy anything you did not ask for: such a step asks first. With
`safety.level` set to `careful`, every send, delete, payment or sign-in asks, even when you asked for it. Mail
from your Google account is written as a draft and sent only when you say so.

## Controls

- **Private mode:** `capture.private_app` limits reading and capture to one app.
- **Hidden apps:** `capture.hidden_apps` lists apps Nova never reads or captures.
- **App notes:** `privacy.app_notes` turns off the short notes Nova keeps per app.
- **Run logs:** `privacy.run_logs` (off by default).
- **Typed text in history:** `history.keep_typed_text` (off by default).
- **Location:** `location.source` (device, timezone, manual), `location.geocoder` (apple or offline),
  `location.share_city_with_search`.
- **Briefs before meetings:** `meetings.brief` (on). A few minutes before a meeting in your calendar the invitation, notes of
  earlier meetings, matching pages of Nova's memory and what a search in your connected mail, files, Slack and Notion found go to
  the model provider. It only reads. `meetings.look_up` off: no searches, for briefs and during calls.
- **Help in calls:** `meetings.assist` (ask by default: nothing is transcribed, stored or sent until you say yes to that
  call). The call is turned into text on the Mac. With help on, the text so far goes to the model provider. After the call
  the transcript goes to the model for the notes (`meetings.notes`) and once to find names that are still missing.
- **The window of a call:** only the one window that is the call is read, and only during a call you said yes to. With
  `meetings.read_shared_screen` (on) its picture goes to the model when it changed clearly; the description is kept, the
  picture is not. With `meetings.names` (on) its text goes to the model to see who takes part and who speaks. Voices are
  told apart on the Mac; their voiceprints are in memory only and are gone within minutes after the call.
- **What stays of a call:** `meetings.store` (keep, notes_only, nothing), `meetings.keep_transcript_days` (30),
  `meetings.my_words` (when_unmuted: what you say while muted in the call is left out, when Nova can see that you are),
  `meetings.remember` (pages in Nova's memory). One meeting or all can be deleted in the window, with everything about them.
- **The others in a call** may have to agree before you turn what they say into text. The offer has a sentence you can paste
  into the call chat.
- **Coding agents:** `agents.delegate` (on). Questions about your folders are read-only unless `agents.delegate_can_edit` is on.
  `agents.build_jobs` (on): when you ask for something to be made, the agent works in a new folder under `Documents/Nova Work`,
  with permission to write files, run commands and use the web, without asking about each. Only you can start that, by asking.
- **Services from other programs:** Nova looks in the settings files of programs on this Mac for services you connected there
  and uses them as they are (`agents.actions`, on). It keeps their names and the names of their tools, never a key, token or
  header: those are read from the program's own file when a service is started and given only to that service. Sign-ins of
  Codex and Claude Code stay inside those programs. Leave a service out in Settings, or with `checks.services_skip`.
- **Other assistants:** if Hermes or OpenClaw is installed, Nova imports what they know about you and re-reads it
  when it changes, read-only. Writing back into their memory is opt-in (`agents.share` set to `both`). Turn the
  import off with `agents.hermes.enabled` and `agents.openclaw.enabled`.
  `agents.never_share` lists words (passwords, tokens, screenshots) that are never shared.
- **MCP server:** off by default; when on, it listens on 127.0.0.1 only, needs a token, and starts in dry-run mode.

All of these can be changed by voice or in the window. See [configuration.md](configuration.md).

## The log

`~/Library/Logs/voice-assistant/nova.log` holds what Nova heard you say and what it answered, so that a problem can be found. Only
your macOS user can read it. Above 20 MB it starts anew, and one older part is kept. It is never sent anywhere. Look through it
before you show it to anyone.

## Memory safety

Everything that enters the model's instructions (memory entries, skills, skill packs, notes imported from other
assistants) is scanned for text that looks like an injected instruction or a secret before it is saved, and again
when it is read.
