---
title: Settings
description: Every setting of Nova with its default, what it does and how to change it by voice, in the window or in the file.
---

# Settings

Say it: "Move my brief to 9." "Quiet hours from 11 PM to 7 AM." "Never bother me about newsletters." Any words work.

Or open Settings in Nova's window. Everything else is below.

## Every setting

This table is written from the settings themselves (`python -m novakit.settings.catalog`), so it always matches what Nova accepts.

<!-- settings:start -->

??? note "Day and schedule"
    | Key | Default | What it does |
    |---|---|---|
    | `brief.enabled` | on | The morning brief. |
    | `brief.time` | `08:30` | When the brief is due; it comes once a day, when the Mac is first used after that. |
    | `brief.rule` | `at brief time if the laptop is op...` | The brief's timing rule, in words. |
    | `quiet_hours` | `22:00, 07:00` | Silence from the first time to the second. |
    | `urgent_breaks_quiet_hours` | on | Urgent items still come through in quiet hours. |
    | `checks.enabled` | on | Regular checks of mail, calendar, Slack and Notion. |
    | `checks.busy_days` | `Mon, Tue, Wed, Thu, Fri` | The days checks run at the busy pace. |
    | `checks.busy_start` | `09:00` | When the busy pace starts. |
    | `checks.busy_end` | `19:00` | When the busy pace ends. |
    | `checks.busy_every_min` | `30` | Minutes between checks in busy hours. |
    | `checks.other_every_min` | `120` | Minutes between checks the rest of the time. |
    | `checks.style` | `balanced` | How much the checks tell: quiet, balanced or eager. |
    | `checks.services` | off | Also look for news in the services you connected to your coding agent (look-up tools only). |
    | `checks.services_every_min` | `60` | At most this often, in minutes. |
    | `checks.services_skip` | empty | Services Nova never starts, reads or acts in. |
    | `speak_policy` | `speak only if urgent; never durin...` | When Nova speaks on its own, and when it shows a notification. |
    | `rules` | empty | Your standing rules, in your own words. |
    | `catch_up.enabled` | on | The "while you were away" summary, said once, grouped; off: each fires late on its own. |
    | `catch_up.grace_min` | `2` | Minutes late something may be and still simply fire as normal. |
    | `user.name` | empty | What Nova calls you (empty: "the user"). |

??? note "Hearing and speaking"
    | Key | Default | What it does |
    |---|---|---|
    | `stay_awake_min` | `3` | Minutes Nova keeps listening without the wake word after a reply. |
    | `live.provider` | `off` | Speech to speech: off, gemini, openai, xai, azure or compatible. |
    | `live.model` | empty | The live model; empty is the provider's default. |
    | `live.voice` | empty | The live voice; empty is the provider's default. |
    | `live.speak` | on | Speak the replies of live mode. |
    | `live.silence_ms` | `300` | Silence that ends a turn, in milliseconds. |
    | `live.base_url` | empty | The https address of the resource (azure) or server (compatible). |
    | `live.check_provider` | empty | The yes/no verifier's provider; empty is the brain's own client. |
    | `live.check_model` | empty | The yes/no verifier's model; empty is the background model. |
    | `speech.language` | `en` | The language you speak, a hint for the engine ("auto" detects it). |
    | `speech.engine` | `auto` | The hearing engine: auto, fluid-pro, parakeet-v2, parakeet-v3, canary-180m, whisper-small, whisper-turbo, whisper-local or openai. |
    | `speech.clean_mode` | on | fluid-pro: drop fillers (um) and repeated words. |
    | `speech.server_url` | empty | The whisper-local server (this Mac only); empty is http://127.0.0.1:8178/v1. |
    | `speech.microphone` | empty | Device name or ID; empty is the system default (unplugged: the default). |
    | `speech.when_mic_in_use` | `close` | Another app records: close Nova's microphone (the talk key opens it), or listen beside it. |
    | `speech.partials` | on | Transcribe while you talk (captions, acting early). |
    | `speech.act_early` | `work` | What may run before you finish: off, stop (only an order to stop) or work (also each complete part of a request). |
    | `speech.model_idle_s` | `1800` | Seconds unused before the local decider and the voice are let go; 0 keeps them loaded. |
    | `speech.end_on_hum_ms` | `750` | A steady hum this long after speech ends the utterance; 0 is off. |
    | `speech.end_silence_ms` | `500` | Silence that ends what you say, in milliseconds. |
    | `speech.early_pause_ms` | `120` | Quiet that starts the early transcript and the turn check, in milliseconds. |
    | `speech.sure_silence_ms` | `200` | Silence that ends a sentence the local model is sure has ended, in milliseconds. |
    | `speech.turn` | `model` | model: the local model hears whether the sentence is finished; silence: always end_silence_ms. |
    | `speech.decide` | `wake` | Asleep, speech without the wake word: wake ignores it (stays on this Mac); model sends its text to the provider to decide. |
    | `speech.decide_awake` | `parallel` | Awake, no name: parallel starts the brain and holds the words until the verdict; first waits for it. |
    | `speech.decide_threshold` | `0.5` | Probability from which words are for Nova (awake). |
    | `speech.decide_threshold_asleep` | `0.65` | The same, asleep: a wrong yes talks over the room, so a higher bar. |
    | `speech.decide_min_words` | `2` | Shorter utterances are not sent for a verdict. |
    | `speech.decide_max_per_min` | `20` | At most this many verdicts a minute; the rest follow the wake word rule. |
    | `speech.decide_timeout_s` | `2.5` | No verdict in time: the wake word rule for that utterance. |
    | `speech.voice_id` | `hint` | hint: voice ID is context for the decision; gate: other voices are dropped. |
    | `voice.replies` | on | Speak replies out loud (off: written in the Nova window only). |
    | `voice.name` | `fantine` | Which voice: alba, javert, cosette or fantine. |
    | `voice.rate` | `1.0` | Speaking speed, 0.7 to 1.4. |
    | `voice.feelings` | on | The voice takes a gentle tone of the line's feeling (brighter when happy, softer when sad). |
    | `voice.volume` | `100` | The loudest Nova speaks, as a place on the Mac's volume slider; 100 is as loud as the Mac. |
    | `voice.output` | `auto` | auto: clean on headphones, echo-cancelled on speakers; or always clean or call. |
    | `voice.engine` | `local` | local: this Mac; auto: the cloud voice whose key exists; openrouter or openai: that cloud voice. |
    | `voice.cloud_model` | empty | The cloud voice model; empty is the engine's default. |
    | `voice.cloud_voice` | empty | The cloud voice; empty is the engine's default. |
    | `voice.cloud_timeout_s` | `3.0` | No audio this soon: this sentence in this Mac's voice. |
    | `voice.cloud_retry_s` | `60` | After a failure, this Mac's voice for this long before trying again. |
    | `voice.cloud_rate` | `0` | Sample rate of the cloud audio; 0 is from the reply. |
    | `hotkeys.enabled` | on | The keyboard shortcuts. |
    | `hotkeys.talk` | `rightoption` | The talk key: a tap switches listening mode, a hold is push to talk. |
    | `hotkeys.tap_ms` | `350` | A press of the talk key shorter than this is a tap. |
    | `hotkeys.open` | `shift+cmd+space` | Opens the Nova window; empty is none. |
    | `hotkeys.stop` | empty | An extra stop key (Esc twice always stops); empty is none. |
    | `hotkeys.meeting_say` | `control+option+cmd+w` | In a meeting: what do I say. |
    | `hotkeys.meeting_catch_up` | `control+option+cmd+u` | In a meeting: what did I miss. |
    | `hotkeys.meeting_panel` | `control+option+cmd+m` | Show or hide the meeting window. |
    | `hotkeys.keyboard_confirm` | on | Return is yes and Esc is no while Nova waits for a spoken yes. |
    | `hotkeys.talk_moved` | off | Set once the input-source clash was handled on this Mac. |
    | `hotkeys.talk_key_updated` | off | Set once an old default talk key moved to Right Option. |
    | `listening.mode` | `passive` | passive: the wake word; active: everything heard is for Nova. |
    | `listening.active_idle_min` | `10` | Active goes back to passive after this many quiet minutes; 0 is never. |

??? note "This Mac"
    | Key | Default | What it does |
    |---|---|---|
    | `memory_limit_gb` | `8` | Above this much memory Nova restarts itself at a free moment (at twice this, at once). |

??? note "The model"
    | Key | Default | What it does |
    |---|---|---|
    | `compact_at_tokens` | `60000` | How long a conversation grows (in tokens) before it is summarized. |
    | `model` | `claude-opus-5-5` | The main model. |
    | `background_model` | empty | The model for briefs, checks, learning and compaction; empty is the provider's fast model. |
    | `learning.reflect_after_sessions` | on | Reflect on a conversation after it ends, to remember what matters. |
    | `learning.min_user_messages` | `1` | Fewest messages from you that a conversation needs to be reflected on. |
    | `learning.reflect_wait_ms` | `150` | The most a conversation's first reply waits for a reflection still running. |
    | `learning.update_check` | on | A second small call when a new memory may replace an older one. |
    | `memory.active_tokens` | `1500` | What is always in the prompt about you, in tokens; the rest comes back when it bears on the request. |
    | `provider.name` | `anthropic` | The company that runs the model. |
    | `provider.model` | empty | The model; empty is the provider's default. |
    | `provider.background_model` | empty | The background model; empty is the model. |
    | `provider.base_url` | empty | The server address for openai-compatible; empty is the company's own. |
    | `provider.effort` | empty | How hard the model thinks, for providers that take it. |
    | `provider.think` | off | Let the model think first, for providers that take it. |
    | `provider.sort` | `auto` | OpenRouter only: which serving company (auto, latency, throughput, price, default). |
    | `provider.reasoning` | empty | OpenRouter only: the reasoning mode, for every model or as model=mode pairs. |
    | `provider.strict_tools` | off | Send tools marked strict as strict (adds about half a second to a first word). |
    | `keys.keychain` | on | Read API keys from the macOS Keychain. |
    | `keys.services` | `Nova` | The Keychain entries keys are read from, in order, comma separated. |
    | `persona.pronouns` | `auto` | How Nova is referred to: she, he or they; auto goes with the voice. |
    | `chat.style` | `Nova is a girl, and she owns it w...` | Who Nova is: the personality, the feelings and the way of talking. Rewrite it in your own words. |
    | `chat.light_context` | on | Plain conversation skips the heavy screen context (faster replies). |
    | `chat.screen_every_s` | `30` | Seconds since the model last saw the screen before plain conversation gets a picture; 0 only when the words are about the screen. |
    | `web_search.enabled` | on | The provider's own web search. |
    | `web_search.max_uses` | `3` | Searches per request. |
    | `web_search.allowed_domains` | empty | Only these sites; not together with blocked_domains. |
    | `web_search.blocked_domains` | empty | Never these sites; not together with allowed_domains. |
    | `web_search.user_location.city` | empty | Where you are, for the search (city level). |
    | `web_search.user_location.region` | empty | The region of that city. |
    | `web_search.user_location.country` | empty | A two-letter country code, or empty. |
    | `web_search.user_location.timezone` | empty | The time zone, like Europe/London. |
    | `web_search.providers.anthropic` | on | Use Anthropic's web search. |
    | `web_search.providers.openrouter` | on | Use OpenRouter's web search. |
    | `web_search.providers.openai` | on | Use OpenAI's web search. |
    | `web_search.providers.gemini` | on | Use Google Search grounding. |
    | `decider.model` | `LiquidAI/d1-2B-MLX-4bit` | The local model (a Hugging Face repo already downloaded, or a folder on this Mac). |
    | `decider.log_mb` | `20` | Megabytes the intent log grows before it rotates. |
    | `decider.intent` | `live` | live: a quick local intent for short speech (a sure stop or sleep acts at once); shadow: only logged; off. |
    | `decider.intent_model` | `LiquidAI/d1-2B-MLX-4bit` | The local model for the intent; empty is decider.model. |
    | `decider.intent_threshold` | `0.85` | How sure the intent must be before stop or sleep acts on it. |
    | `decider.intent_accept` | `0.95` | How sure the intent must be that speech is for Nova before the cloud check is skipped for it. |
    | `decider.steps` | `live` | live: one simple step is done by the local model at once, with no cloud call; off: the bigger model does it all. |
    | `decider.learn` | on | Learn from how steps went which to do itself (numbers only, on this Mac). |
    | `decider.past_cut` | `0.5` | How sure the local model must be that the words refer to something from before for the history to be searched ahead (1 never). |
    | `decider.see_cut` | `0.5` | How sure it must be that the words are about the screen for a picture to go with them (1 never). |
    | `router.enabled` | on | Choose the model by how hard the request is. |
    | `router.mode` | `compare` | live: the answer picks the model; compare: it is only logged; off. |
    | `router.by` | `local` | Which decider answers (local). |
    | `smart_model.model` | `claude-opus-5-5` | A stronger model for hard requests and stuck tasks. |

??? note "Accounts, agents and calls"
    | Key | Default | What it does |
    |---|---|---|
    | `accounts.google.enabled` | on | Watch the Google account (through gws). |
    | `accounts.google.config_dir` | `~/.config/gws` | The gws config folder of that account; more accounts: ~/.config/gws-NAME. |
    | `accounts.slack.enabled` | off | Watch Slack. |
    | `accounts.slack.token_file` | `~/.config/voice-assistant/keys/slack` | The file holding the Slack token. |
    | `accounts.notion.enabled` | off | Watch Notion. |
    | `accounts.notion.token_file` | `~/.config/voice-assistant/keys/no...` | The file holding the Notion token. |
    | `mcp.enabled` | off | Nova as an MCP server for other agents (this Mac only, with a token). |
    | `mcp.port` | `8766` | The port the MCP server listens on. |
    | `mcp.mode` | `dry-run` | dry-run: nothing runs; guide: never acts; drive: real input through the safety gate. |
    | `mcp.drive_consent` | off | Lets drive mode act; only you can set it. |
    | `agents.hermes.enabled` | on | Bridge to Hermes Agent. |
    | `agents.hermes.home` | empty | Hermes's home folder; empty is found on its own (HERMES_HOME or ~/.hermes). |
    | `agents.hermes.mode` | `keep_updated` | How Nova uses what Hermes knows: keep_updated (import, then re-read new knowledge, read-only), once, separate (nothing) or ask. |
    | `agents.openclaw.enabled` | on | Bridge to OpenClaw. |
    | `agents.openclaw.home` | empty | OpenClaw's home folder; empty is found on its own. |
    | `agents.openclaw.agent_id` | `main` | Which OpenClaw agent a handed-over job goes to. |
    | `agents.openclaw.mode` | `keep_updated` | The same choices as for Hermes. |
    | `agents.share` | `import` | import: Nova only reads them; both: Nova also writes what it learns into their memory files; off. |
    | `agents.share_kinds` | `user, people, projects, corrections` | What is shared: user, people, projects, corrections (name spellings), nova (Nova's own lessons). |
    | `agents.import_notes` | `classify` | The other agent's own notes file: classify (only lines about you, your people or projects), all, or off. |
    | `agents.import_skills` | `own` | Skills to import: own (that agent's or yours, not the ones it ships with), all, or off. |
    | `agents.poll_seconds` | `60` | How often Nova looks for changes in their files (a cheap file-date check). |
    | `agents.never_share` | `password, passcode, api key, toke...` | Words that keep an entry from being shared. |
    | `agents.ask.enabled` | on | Hand a long job to another agent. |
    | `agents.ask.max_minutes` | `20` | Time limit of such a job, in minutes. |
    | `agents.ask.max_turns` | `60` | Step limit of such a job. |
    | `agents.delegate` | on | ask_agent: hand what Nova's own tools cannot do (code, scripts, shell and file jobs) to your Claude Code or Codex. |
    | `agents.delegate_prefer` | `auto` | auto (Claude Code, then Codex), claude or codex. |
    | `agents.delegate_timeout_s` | `3600` | Time limit of one job in seconds, review included (an hour by default). |
    | `agents.delegate_can_edit` | off | A handed-over job may edit files. |
    | `agents.build_jobs` | on | Build jobs: the agent makes something (a deck, a document, a script, a small app) in a fresh work folder, then a review checks it. |
    | `agents.work_dir` | empty | Where build jobs get their folders; empty is ~/Documents/Nova Work. |
    | `agents.max_parallel_jobs` | `4` | How many agent jobs run at once; more wait in a queue. |
    | `agents.review_rounds` | `1` | Review and fix rounds after a build job; 0 is no review. |
    | `agents.actions` | on | agent_action: do things in the services you connected to Claude Code through MCP (needs agents.delegate). |
    | `meetings.enabled` | on | Spot calls (another app records and plays sound): called by name or the talk key only. Nova's microphone is closed whenever another app records. |
    | `meetings.assist` | `ask` | ask: an offer at each call, nothing transcribed before the yes; always; notes_only: always, but no help while it runs; off. |
    | `meetings.auto_help` | `few` | Help nobody asked for: off, few (what you are asked, terms, wrong numbers) or many. |
    | `meetings.length` | `auto` | How long an answer is. |
    | `meetings.my_words` | `when_unmuted` | Your own words: always kept, kept when unmuted (when the mute button cannot be read they are kept), or never. |
    | `meetings.notes` | on | Write notes after the call. |
    | `meetings.store` | `keep` | keep the transcript, keep notes_only, or keep nothing. Audio is never kept. |
    | `meetings.keep_transcript_days` | `30` | After this many days the transcript goes and the notes stay; 0 keeps it. |
    | `meetings.web_search` | on | An answer may use the web. |
    | `meetings.screen` | on | An answer may use a picture of the screen. |
    | `meetings.read_shared_screen` | on | Describe in words what the others show on the screen (the picture is never kept). |
    | `meetings.names` | on | Tell the others apart by voice and name them, from the call's window, the calendar or the talk. |
    | `meetings.code_agent` | on | An answer may use your coding agent (also needs agents.delegate). |
    | `meetings.hide_when_sharing` | on | Nova's meeting windows are not in what you share. |
    | `meetings.remember` | on | Meetings become pages in Nova's memory. |
    | `meetings.brief` | on | Before a meeting in the calendar: what it is about, where it was left and what is open. |
    | `meetings.brief_minutes` | `5` | The brief comes this many minutes before the start. |
    | `meetings.look_up` | on | Briefs and answers may look in past meetings, Nova's pages and the accounts you connected (read only). |
    | `meetings.about_me` | empty | What the model should know about you in every meeting. |
    | `meetings.speak` | off | Speak replies aloud during a call (off: shown as text). |
    | `meetings.apps` | empty | Apps that are always a call, separated by commas; the rest is judged. |
    | `meetings.ignore_apps` | empty | Apps that are never a call, separated by commas. |
    | `meetings.max_cost_usd` | `1.0` | The most one meeting may cost, in US dollars; 0 is no limit. |

??? note "Screen and hands"
    | Key | Default | What it does |
    |---|---|---|
    | `safety.level` | `relaxed` | relaxed: what you asked for runs; careful: every risky step asks; off: only the most serious steps ask. |
    | `safety.confirmations` | on | Ask before a step that needs a yes. |
    | `safety.block_remote_scripts` | on | Never run a script fetched from the network; only you can turn this off, in the settings window. |
    | `safety.remember_yes` | on | A step you said yes to once runs next time without asking. |
    | `safety.go_ahead` | on | "Do it all, don't ask" covers the whole job, credentials apart. |
    | `safety.risk_check` | `model` | model: a fast model scores each risky action; offline: only the structure of the step decides. |
    | `safety.risk_model` | empty | The model that scores actions; empty is the fast model. |
    | `safety.risk_threshold` | `0.6` | The score from which an action asks. |
    | `safety.risk_timeout_s` | `2.5` | Seconds to wait for a score before the structure decides. |
    | `safety.raw_coordinates_strict` | on | Refuse a click at raw coordinates that is not on a known control. |
    | `safety.stale_frame_check` | on | Refuse an action on a screen that changed since the model saw it. |
    | `history.enabled` | on | Keep the history of past tasks. |
    | `history.keep_tasks` | `200` | How many past tasks the history keeps. |
    | `history.keep_typed_text` | off | Keep typed text in the history; off keeps only its length. |
    | `pointer.grounder` | `off` | A model for precise pointing: off, dexter (a server at url) or model (a vision model). |
    | `pointer.url` | empty | The address of the dexter server. |
    | `pointer.model` | empty | The vision model for pointing, as vendor:model. |
    | `pointer.max_seconds` | `20` | The most seconds one pointing job may take. |
    | `pointer.max_presses` | `2` | The most clicks one pointing job may make. |
    | `pointer.guard_box` | empty | A box x0,y0,x1,y1 that clicks must stay inside; empty is the whole screen. |
    | `pointer.allow_cleartext` | off | Allow a dexter server without https. |
    | `screen_tasks.max_seconds` | `0` | Seconds a screen task may take; 0 is no limit. |
    | `screen_tasks.max_rounds` | `0` | Rounds a screen task may take; 0 is no limit. |
    | `screen_tasks.picture_after_act` | on | The screen goes back with each action's result in tasks done by the picture. |
    | `screen_tasks.narrate` | off | Say what a screen task is doing as it goes. |
    | `screen_tasks.verify_done` | on | Check that a task is really done before saying so. |
    | `screen_tasks.done_threshold` | `0.5` | Below this score a task continues. |
    | `screen_tasks.early_done_threshold` | `0.8` | From this score a task is done early. |
    | `screen_tasks.replan_check` | on | Check whether the plan went stale. |
    | `screen_tasks.replan_threshold` | `0.6` | From this score the plan is made again. |
    | `screen_tasks.settle_s` | `0.8` | Seconds an action may take to show on the screen. |
    | `screen_tasks.max_refusals` | `2` | Retries after a refusal. |
    | `screen_tasks.stream_steps` | on | Start each step while the plan is still arriving. |
    | `fast_model.model` | `claude-haiku-5-5` | The small fast model for quick yes/no judgments. |
    | `fast_model.addressed_check` | on | Speech heard without Nova's name is checked first and ignored when it is for someone else. |
    | `fast_model.timeout_s` | `5` | Seconds a quick judgment may take. |
    | `capture.fps` | `4` | Most pictures of the screen a second. |
    | `capture.heartbeat_s` | `1.0` | A picture at least this often, in seconds, even when nothing changed. |
    | `capture.max_edge` | `1280` | Longest edge of a picture, in pixels. |
    | `capture.jpeg_quality` | `70` | Picture quality. |
    | `capture.change_threshold` | `6` | How much a picture must change to count as new. |
    | `capture.display` | `pointer` | Which display Nova looks at: pointer (the one the mouse is on), front (the front window's), main, or a number. |
    | `capture.own_windows` | off | Nova's own windows are in the pictures. |
    | `capture.private_app` | empty | Only this app is read; empty is every app. |
    | `capture.hidden_apps` | empty | Apps Nova never reads. |
    | `privacy.run_logs` | off | Keep a log of every run. |
    | `privacy.app_notes` | on | Keep short notes per app. |
    | `notifications.read` | on | Nova may see the banners the Mac shows while it works (kept in memory only). |
    | `notifications.context` | on | The recent notifications (codes masked) go into each turn. |
    | `notifications.surface` | on | An important one is told in a few words and shown in full. |
    | `notifications.context_items` | `30` | Most notifications kept. |
    | `notifications.context_minutes` | `60` | Minutes a notification is kept. |
    | `notifications.gather_per_hour` | `12` | Lookups an hour for more of a message (the services, the sending app's window). |
    | `drawing.enabled` | on | The model may draw on screen. |
    | `drawing.visible_to_model` | on | Drawings show in Nova's own screenshots, so the model sees what it drew. |
    | `companion.follow_cursor` | off | The companion trails the pointer when idle. |
    | `companion.speed` | `normal` | Speed of the companion's flights and ink: slow, normal or fast. |
    | `companion.confirm_pill` | on | A countdown pill with Cancel and Now while Nova waits for a yes. |
    | `companion.confirm_seconds` | `10` | Seconds the pill waits. |
    | `companion.bubbles` | on | The transcript and reply bubble beside the companion. |
    | `mascot.style` | `mascot` | What is on the screen: the mascot, or an avatar of a person. |
    | `mascot.feelings` | on | The mascot's face shows a feeling that fits what Nova says (the model on this Mac picks it). |
    | `mascot.colour` | `violet` | The mascot's colour: violet, blue, teal, green, pink, orange, or any colour as #rrggbb. |
    | `mascot.tip` | `star` | What is on the tip of the mascot's antenna: star, heart, dot or none. |
    | `mascot.cheeks` | on | The mascot has pink cheeks. |
    | `mascot.avatar_follows_voice` | on | The avatar matches the voice, until a part of it is picked. |
    | `mascot.avatar.skin` | `tan` | The avatar's skin tone: porcelain, fair, light, warm, golden, tan, bronze, brown, deep, ebony. |
    | `mascot.avatar.eyes` | `brown` | The avatar's eyes: brown, dark, hazel, green, blue, grey. |
    | `mascot.avatar.brows` | `soft` | The avatar's brows: soft, straight, arched, thick. |
    | `mascot.avatar.beard` | `none` | The avatar's facial hair: none, stubble, moustache, full. |
    | `mascot.avatar.hair` | `curls` | The avatar's hair: curls, afro, long, bob, braids, bun, short, buzz, bald. |
    | `mascot.avatar.hair_colour` | `darkbrown` | The avatar's hair colour: black, darkbrown, brown, auburn, ginger, blonde, grey, white, violet, pink, teal. |
    | `mascot.avatar.headwear` | `none` | The avatar's headwear: none, beanie, cap, hijab, turban. |
    | `mascot.avatar.headwear_colour` | `violet` | The avatar's headwear colour: violet, indigo, blue, teal, green, yellow, coral, rose, grey, charcoal. |
    | `mascot.avatar.glasses` | `none` | The avatar's glasses: none, round, square. |
    | `mascot.avatar.earrings` | `none` | The avatar's earrings: none, studs, hoops. |
    | `mascot.avatar.outfit` | `violet` | The avatar's outfit: violet, indigo, blue, teal, green, yellow, coral, rose, grey, charcoal. |
    | `hands.input_mode` | `drive` | drive: real keys and clicks, the app comes to the front; background: inside the app; dry_run: plans only; guide: never acts. |
    | `hands.pointer_tolerance` | `standard` | How far your pointer may drift before Nova stops: sensitive (any travel), standard, assistive (48 points). |
    | `hands.coordinate_space` | `auto` | How the model writes coordinates: pixels, norm1000 or auto (by model name). |
    | `hands.restrict_clicks_to_app` | on | Drive: refuse a pixel click that would land on another app's window. |
    | `hands.resume_after_takeover` | off | After you take over, wait until you are idle 1.5 s and hand back a fresh view; off stops and waits. |
    | `hands.esc_twice_stops` | on | Esc twice within 1 s stops everything and lets go of held input. |
    | `hands.esc_silences_speech` | on | Esc once stops Nova speaking. |
    | `hands.shell` | on | The model may run terminal commands, checked like any other action. |

??? note "Place, setup and updates"
    | Key | Default | What it does |
    |---|---|---|
    | `updates.check_daily` | off | Tell you about a newer version once a day. |
    | `updates.source` | empty | A folder, file:// or https:// address holding nova-update.json; empty is the default feed. |
    | `location.source` | `device` | device (this Mac's location), timezone (the city of the Mac's time zone) or manual. |
    | `location.manual.city` | empty | The city, when the source is manual. |
    | `location.manual.lat` | empty | Its latitude, when known. |
    | `location.manual.lng` | empty | Its longitude, when known. |
    | `location.recheck_min` | `30` | Minutes between looking the place up again. |
    | `location.share_city_with_search` | on | Web search and "near me" may use the city. |
    | `location.geocoder` | `apple` | apple (this Mac's geocoder) or offline (a built-in city list). |
    | `setup.show_on_first_run` | on | Open setup on a new Mac (NOVA_FORCE_SETUP=1 always opens it). |
    | `setup.key_probe` | on | After the free key check, one 1-token request finds a missing credit or billing. |
    | `setup.speak_problems` | on | Nova says a key problem out loud once, as well as turning red. |
    | `setup.sounds` | on | Gentle sounds in setup. |
    | `downloads.connections` | `8` | Connections at once per model file (1 is one plain stream). |
    | `telemetry.enabled` | off | Send anonymous reports of what breaks to Nova's makers: never words, screen or names. |
    | `telemetry.posthog_key` | empty | The PostHog project the reports go to; empty: NOVA_POSTHOG_KEY, else Nova's own. No key: nothing is sent. |
    | `telemetry.host` | empty | Where the reports are sent; empty: NOVA_POSTHOG_HOST, else https://us.i.posthog.com. |

<!-- settings:end -->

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
