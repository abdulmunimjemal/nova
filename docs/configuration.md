---
title: Settings
description: Every setting of Nova with its default, what it does and how to change it by voice, in the window or in the file.
---

# Configuration

Every rule, schedule and switch in Nova is a setting with a safe default. Settings live in one file:

```
~/Library/Application Support/Nova/settings.json
```

Each change is checked (types, ranges, allowed values) and appended to `settings-changes.jsonl` in the same folder,
with the time and where it came from (voice, the window, a migration). The defaults and the checks are in
`novakit/settings/` (one module per area) plus `novakit/assistant/location.py` and `novakit/core/user.py`.

## Three ways to change a setting

1. **By voice.** Ask in plain words. Nova's model calls its `update_settings` tool with a key and a value, then
   confirms in a few words. Examples:

   ```
   Hey Nova, move my brief to 9.
   Hey Nova, check my mail every hour.
   Hey Nova, quiet hours from 11 PM to 7 AM.
   Hey Nova, never bother me about newsletters.      (adds a rule)
   Hey Nova, speak a bit faster.
   ```

   There are no set phrases. "Not a word until I tell you", "answer everything I say" and "call me Sam" all work in
   your own words.

   Safety settings (`safety.*`, `agents.delegate_can_edit`, `agents.actions`) change only when the request comes
   from you. Nova is told never to take them from text it read on a page or in a message, and refuses settings about safety,
   accounts and where data goes when you did not start the turn.

2. **In the window.** Open Nova (the menu bar item) and go to Settings. "Run setup again" is
   there too. The window shows the everyday settings; the fine tuning on this page is changed by asking Nova.

3. **In the file.** Nova re-reads `settings.json` when another process changes it. Voice and the window check
   every value before saving it; a hand edit is not checked the same way, so prefer those two.

## Settings groups

Keys are written as `group.name`. The defaults below are the values a new install starts with.

### Day and schedule

| Group or key | What it controls |
|---|---|
| `brief.*` | The morning brief: `enabled` (on), `time` (08:30). It runs once a day, the first time the Mac is in use after that time. |
| `quiet_hours` | When Nova stays silent (22:00 to 07:00). `urgent_breaks_quiet_hours` (on) lets truly urgent items through. |
| `checks.*` | Background checks of mail, calendar, Slack and Notion: `enabled`, `busy_days`, `busy_start`, `busy_end`, `busy_every_min` (30), `other_every_min` (120), `style` (quiet, balanced, eager). `services` (off): also look for news in the services you connected in other programs (Jira, Slack, Notion and so on), in every account, with look-up tools only, at most every `services_every_min` (60); `services_skip` names services Nova leaves alone everywhere: it does not start them, read them or act in them. |
| `rules` | Your standing rules, in your own words ("Anything from Sam counts as important"). Add and remove them by voice. |
| `speak_policy` | When Nova speaks on its own versus showing a notification. |
| `catch_up.*` | The "while you were away" summary after a sleep or restart: `enabled`, `grace_min`. |
| `user.name` | What Nova calls you. |

### Anything at a time

There is no setting for reminders or routines: tell Nova what you want and when. "Every weekday at half past eight, open
my calendar and read me the day." "Remind me on Tuesday at quarter to three." "Twenty minutes before sunset, tell me to
go for a walk." It is either something Nova says or something Nova does with all its tools. Times can be fixed, repeat in
any pattern, or be looked up on the web for where you are and kept up to date. Ask for it to be repeated until you say it
is done. Change, pause or remove any of them by voice; the window's Tasks page lists them.

### The model

| Group or key | What it controls |
|---|---|
| `provider.*` | Which provider runs the model: `name`, `model`, `background_model`, `base_url`, `effort`, `think`, and for OpenRouter `sort` and `reasoning`. Empty values mean the provider's default. |
| `background_model` | The model for briefs, checks, learning and compaction. Empty: the provider's fast model. |
| `smart_model.model` | A stronger model for hard requests, and for tasks that get stuck. |
| `fast_model.*` | The quick yes/no checks during screen tasks. |
| `router.*` | Which model does a request: `enabled` (on), `mode` (compare, the default: a small model judges how hard it is, and that is only logged; live: hard ones go to the smart model; off) and `by` (who judges: local). Except when off, a task that gets nowhere moves to the smart model. |
| `decider.*` | A small model that runs on the Mac: beside the router (`mode` shadow: it only logs what it would decide), `model`, `early_prefill`, `log_mb`; and the quick intent of short speech, `intent` (live by default: a sure stop or sleep while Nova talks or works acts at once, and speech surely not for Nova is ignored before the cloud check; shadow: only logged; off), `intent_model`, `intent_threshold` (0.85), and `steps` (live by default: a request that is one simple step is done by this model at once; off), and `learn` (on by default: from how its steps went it learns which to do itself and which to hand to the bigger model; only numbers are kept, on this Mac). `nova decider report` shows both. |
| `keys.*` | Where keys are read: `keychain` (on) and `services` (Keychain service names, default `Nova`). |
| `compact_at_tokens` | When a long conversation is summarized to stay fast (60000). |
| `learning.*` | Learning after a conversation: `reflect_after_sessions`, `min_user_messages`, `reflect_wait_ms`. |
| `chat.*` | Conversation `style` (a sentence you can rewrite) and `light_context`. |
| `web_search.*` | The provider's built-in web search: `enabled`, `max_uses`, `allowed_domains`, `blocked_domains`, `user_location`, `providers`. |

### Hearing and speaking

| Group or key | What it controls |
|---|---|
| `speech.*` | Speech to text: `language`, `engine` (auto, parakeet-v2, parakeet-v3, whisper-*, openai, ...), `microphone`, end-of-speech timing, and the "was that for Nova?" decision (`decide`, thresholds, `voice_id`). |
| `voice.*` | The voice: `replies`, `name` (alba or javert), `rate`, `engine` (local: this Mac, or a cloud voice), `cloud_model`, `cloud_voice`, `output`. |
| `listening.*` | `mode` (passive: wake word; active: everything is for Nova) and `active_idle_min` (10). |
| `hotkeys.*` | `talk` (right Option), `tap_ms`, `open` (Shift+Cmd+Space), `stop`, `keyboard_confirm`. |
| `live.*` | Live speech-to-speech mode: `provider` (off, openai, gemini, xai, azure, compatible), `model`, `voice`, `base_url`, `silence_ms`. |
| `stay_awake_min` | How long Nova keeps listening without the wake word after a reply (3). |
| `downloads.connections` | Parallel connections for model downloads (8). |

### Screen and hands

| Group or key | What it controls |
|---|---|
| `safety.*` | The safety gate: `level` (relaxed, careful, off), `confirmations`, `remember_yes` (on: a yes to a submit button, or to closing or quitting, is remembered, and the same step runs next time without asking; say "ask me again" to forget it; never for paying, passwords, sending or deleting; the careful level always asks), `risk_check` (model or offline), `risk_model`, `risk_threshold` (0.6), `risk_timeout_s`, `raw_coordinates_strict`, `stale_frame_check`. |
| `hands.*` | How Nova acts: `input_mode` (drive: the app comes to the front and gets real keys and clicks; background), `pointer_tolerance`, `coordinate_space`, `restrict_clicks_to_app`, `resume_after_takeover`, `esc_twice_stops`, `esc_silences_speech`. |
| `screen_tasks.*` | Limits for one task on the screen: `max_seconds` and `max_rounds` (0: no limit), done checks, re-planning. |
| `capture.*` | Screen capture: `fps`, `max_edge`, `jpeg_quality`, `display`, `private_app` (only this app is read), `hidden_apps`. |
| `privacy.*` | `run_logs` (off) and `app_notes` (on: Nova keeps short notes per app). |
| `drawing.*`, `companion.*` | The on-screen companion and the marks Nova draws to show you something. |
| `pointer.*` | An optional grounding model for precise pointer work (`grounder`: off, dexter, model). |
| `history.*` | Task history: `enabled`, `keep_tasks` (200), `keep_typed_text` (off: only the length is kept). |

### Accounts, agents and calls

| Group or key | What it controls |
|---|---|
| `accounts.*` | All optional: mail, calendar and other services you connected in another program work without them. Google accounts (through the `gws` tool's config folders, a quicker way), `slack` and `notion` (token files), each with `enabled`. |
| `agents.*` | Coding agents and other assistants: `delegate` (on), `delegate_prefer` (auto, claude, codex), `delegate_timeout_s`, `delegate_can_edit` (off), `actions` (act or look things up in the services you connected in any program), and the read-only memory bridge to Hermes and OpenClaw (`hermes`, `openclaw`, `share`, `never_share`). |
| `meetings.*` | Calls. Before: `brief` (on), `brief_minutes` (5), `look_up` (on: briefs and answers may look in your mail, files and messages). How help starts: `assist` (ask, always, notes_only, off), `auto_help` (off, few, many), `length`, `about_me`, `web_search`, `screen`, `read_shared_screen`, `names`, `code_agent`, `max_cost_usd`. What stays: `notes`, `store` (keep, notes_only, nothing), `keep_transcript_days` (30), `my_words` (always, when_unmuted, never), `remember`. Also `enabled`, `speak` (off), `hide_when_sharing`, `apps` (always a call), `ignore_apps` (never one). |
| `hotkeys.meeting_*` | In a call: `meeting_say` (words to say now), `meeting_catch_up`, `meeting_panel` (show or hide the meeting window). |
| `mcp.*` | Nova's MCP server for other agents: `enabled` (off), `port` (8766), `mode` (dry-run, guide, drive), `drive_consent` (only you can set it). |

### Place, setup and updates

| Group or key | What it controls |
|---|---|
| `location.*` | `source` (device, timezone, manual), `manual`, `recheck_min`, `share_city_with_search`, `geocoder` (apple or offline). |
| `setup.*` | `show_on_first_run`, `key_probe`, `speak_problems`, `sounds`. |
| `updates.*` | `check_daily` (off): look once a day whether there is a newer version, and only tell. `source`: a signed feed of your own, see `novakit/setup/update.py`. |

## Keys

API keys are not settings. Save them with `nova key VENDOR`, in setup, or in the window. They go into the login
Keychain (service `Nova`, account = the environment variable name, such as `OPENROUTER_API_KEY`). Nova also reads
that environment variable, then `~/.config/voice-assistant/keys/<vendor>`, then `~/.config/nova/<vendor>.env`.
`nova keys` shows which keys exist and where they come from, never the values.
