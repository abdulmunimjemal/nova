---
title: Settings
description: Every setting of Nova with its default, what it does and how to change it by voice, in the window or in the file.
---

# Settings

Say it: "Move my brief to 9." "Quiet hours from 11 PM to 7 AM." "Never bother me about newsletters." Any words work.

Or open Settings in Nova's window. Everything else is below.

## Every setting

??? note "Day and schedule"
    | Key | What it does |
    |---|---|
    | `brief.*` | The morning brief: `enabled` (on), `time` (08:30), once a day when the Mac is first used after that. |
    | `quiet_hours` | Silence, 22:00 to 07:00. `urgent_breaks_quiet_hours` (on) lets urgent items through. |
    | `checks.*` | Regular checks of mail, calendar, Slack and Notion: `enabled`, `busy_days`, `busy_start`, `busy_end`, `busy_every_min` (30), `other_every_min` (120), `style` (quiet, balanced, eager). `services` (off): also news from your connected services, with look-up tools only, at most every `services_every_min` (60). `services_skip`: services Nova never starts, reads or acts in. |
    | `rules` | Your standing rules, in your own words. |
    | `speak_policy` | When Nova speaks on its own, and when it shows a notification. |
    | `catch_up.*` | The "while you were away" summary: `enabled`, `grace_min`. |
    | `user.name` | What Nova calls you. |

??? note "The model"
    | Key | What it does |
    |---|---|
    | `provider.*` | Your provider: `name`, `model`, `background_model`, `base_url`, `effort`, `think`, for OpenRouter `sort` and `reasoning`. Empty: the provider's default. |
    | `background_model` | For briefs, checks, learning and compaction. Empty: the provider's fast model. |
    | `smart_model.model` | A stronger model for hard requests and stuck tasks. |
    | `fast_model.*` | Quick yes/no checks in screen tasks. |
    | `router.*` | Which model does a request: `enabled` (on), `mode` (compare, the default: how hard it is, is only logged; live: hard ones go to the smart model; off), `by` (local). Unless off, a stuck task moves to the smart model. |
    | `decider.*` | The small model on the Mac: `mode` (shadow: only logs what it would decide), `model`, `early_prefill`, `log_mb`. `intent` (live: a sure stop or sleep acts at once, speech surely not for Nova is ignored before the cloud check; shadow: only logged; off), `intent_model`, `intent_threshold` (0.85). `steps` (live: it does one simple step itself; off). `learn` (on: learns which steps to do itself; only numbers are kept, on this Mac). `past_cut` and `see_cut` (0.5): how sure it must be that the words are about something from before, or about the screen, before the history is searched or a picture of the screen goes along. See `nova decider report`. |
    | `keys.*` | Where keys are read: `keychain` (on), `services` (Keychain names, `Nova`). |
    | `compact_at_tokens` | When a long conversation is summarized (60000). |
    | `learning.*` | Learning after a talk: `reflect_after_sessions`, `min_user_messages`, `reflect_wait_ms`. |
    | `hands.shell` | on (default): the model may run terminal commands; one that only reads runs at once, one that changes something is checked like any other action. off takes the tool away. |
    | `chat.*` | `style` (a sentence you can rewrite), `light_context`, `screen_every_s` (how often plain conversation gets a picture of the screen, 30 seconds by default). |
    | `web_search.*` | The provider's web search: `enabled`, `max_uses`, `allowed_domains`, `blocked_domains`, `user_location`, `providers`. |

??? note "Hearing and speaking"
    | Key | What it does |
    |---|---|
    | `speech.*` | Hearing: `language`, `engine` (auto, parakeet-v2, parakeet-v3, whisper-*, openai, ...), `microphone`, `when_mic_in_use` (close; listen: also during calls), end-of-speech timing, and "was that for Nova?" (`decide`, thresholds, `voice_id`). |
    | `voice.*` | The voice: `replies`, `name` (alba or javert), `rate`, `engine` (local: this Mac, or a cloud voice), `cloud_model`, `cloud_voice`, `output`. |
    | `listening.*` | `mode` (passive: wake word; active: everything is for Nova) and `active_idle_min` (10). |
    | `hotkeys.*` | `talk` (right Option), `tap_ms`, `open` (Shift+Cmd+Space), `stop`, `keyboard_confirm`. |
    | `live.*` | Speech to speech: `provider` (off, openai, gemini, xai, azure, compatible), `model`, `voice`, `base_url`, `silence_ms`. |
    | `stay_awake_min` | Listening without the wake word after a reply (3). |
    | `downloads.connections` | Connections for model downloads (8). |

??? note "Screen and hands"
    | Key | What it does |
    |---|---|
    | `safety.*` | `level` (relaxed, careful, off), `confirmations`, `go_ahead` (on: "do it all, don't ask" lets a whole job run without a yes, credentials apart, until a stop or 15 minutes idle), `remember_yes` (on: a yes to submitting, closing or quitting holds next time, "ask me again" forgets it; never for paying, passwords, sending or deleting; careful always asks), `risk_check` (model or offline), `risk_model`, `risk_threshold` (0.6), `risk_timeout_s`, `raw_coordinates_strict`, `stale_frame_check`. |
    | `hands.*` | `input_mode` (drive: the app comes to the front, with real keys and clicks; background), `pointer_tolerance`, `coordinate_space`, `restrict_clicks_to_app`, `resume_after_takeover`, `esc_twice_stops`, `esc_silences_speech`. |
    | `screen_tasks.*` | Limits for a screen task: `max_seconds`, `max_rounds` (0: none), done checks, re-planning. |
    | `capture.*` | `fps`, `max_edge`, `jpeg_quality`, `display`, `private_app` (only this app is read), `hidden_apps`. |
    | `privacy.*` | `run_logs` (off), `app_notes` (on: short notes per app). |
    | `drawing.*`, `companion.*` | The companion on screen, and the marks Nova draws. |
    | `pointer.*` | A model for precise pointing: `grounder` (off, dexter, model). |
    | `history.*` | Past tasks: `enabled`, `keep_tasks` (200), `keep_typed_text` (off: only the length is kept). |

??? note "Accounts, agents and calls"
    | Key | What it does |
    |---|---|
    | `accounts.*` | Optional, each with `enabled`: `google` (through `gws`), `slack`, `notion` (token files). |
    | `agents.*` | `delegate` (on: coding agents), `delegate_prefer` (auto, claude, codex), `delegate_timeout_s`, `delegate_can_edit` (off), `build_jobs` (on), `actions` (on: use your connected services), and the memory of Hermes and OpenClaw (`hermes`, `openclaw`, `share`, `never_share`). |
    | `meetings.*` | Before: `brief` (on), `brief_minutes` (5), `look_up` (on: may look in your mail, files and messages). Help: `assist` (ask, always, notes_only, off), `auto_help` (off, few, many), `length`, `about_me`, `web_search`, `screen`, `read_shared_screen`, `names`, `code_agent`, `max_cost_usd`. Kept: `notes`, `store` (keep, notes_only, nothing), `keep_transcript_days` (30), `my_words` (always, when_unmuted, never), `remember`. Also `enabled`, `speak` (off), `hide_when_sharing`, `apps` (always a call), `ignore_apps` (never one). |
    | `hotkeys.meeting_*` | `meeting_say` (words to say), `meeting_catch_up`, `meeting_panel` (show or hide). |
    | `mcp.*` | Nova as an MCP server: `enabled` (off), `port` (8766), `mode` (dry-run, guide, drive), `drive_consent` (only you can set it). |

??? note "Place, setup and updates"
    | Key | What it does |
    |---|---|
    | `location.*` | `source` (device, timezone, manual), `manual`, `recheck_min`, `share_city_with_search`, `geocoder` (apple or offline). |
    | `setup.*` | `show_on_first_run`, `key_probe`, `speak_problems`, `sounds`. |
    | `updates.*` | `check_daily` (off): tells you about a newer version. `source`: a signed feed of your own, see `novakit/setup/update.py`. |

Reminders and routines need no setting: [just say them](using-nova.md).

## Good to know

- Settings about safety (`safety.*`, `agents.delegate_can_edit`, `agents.actions`), accounts and where data goes change only when you
  ask, never because of text on a page or in a message.
- The file is `~/Library/Application Support/Nova/settings.json`. Voice and the window check a value before saving; an edit by hand
  is not checked the same way.
- Every change is logged beside it in `settings-changes.jsonl`, with its time and source.

## Keys

`nova key openrouter` saves a key in your Keychain (service `Nova`). `nova keys` shows which exist, never the values.

??? note "Where else Nova looks"
    The environment variable, such as `OPENROUTER_API_KEY`, then `~/.config/voice-assistant/keys/<vendor>`, then
    `~/.config/nova/<vendor>.env`.
