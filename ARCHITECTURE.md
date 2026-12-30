# Nova's architecture

Nova is a local, proactive, voice-first personal assistant for macOS: live voice with a wake word,
screen awareness and on-screen actions through the safety gate, long-term memory, skills written from
experience, searchable history, tasks, a morning brief and proactive checks. The model is swappable:
code, prompts and docs say "the model" or "the agent", never a product name.

Venv: .venv (Python 3.12, uv). Install a package with `uv pip install --python .venv/bin/python <pkg>`.
Keep dependencies few; prefer the standard library (sqlite3 with FTS5, json, threading).

## Processes and entry points

| What | How it starts |
|---|---|
| Nova (voice loop, brain, hands) | `.venv/bin/python nova.py`. Nova.app (launcher/NovaLauncher.swift) runs nova.py by path and relaunches it after a crash, so nova.py must always import and start. nova.py only calls `novakit.app.main.main()`. |
| Menu bar and the Nova window | `python -m novakit.ui.menubar` with the repo root as the working folder, started by Nova (novakit/app/runtime.py); novakit/ui/server.py serves the window (see novakit/ui/README.md). |
| Overlay and companion | novakit/ui/overlay/nova_overlay.py and novakit/ui/overlay/companion.py, separate processes started by path; they need nothing from novakit outside their own folder. companion.py only starts the process; controller.py runs it. |
| MCP server | `python novakit/integrations/mcp_server.py --stdio` (by path, for other agents). |
| Audio helper | audio/nova_audio (Swift, built from audio/nova_audio.swift). |
| `nova` command | the bash script `nova` in the repo root (linked from ~/.local/bin/nova): start, stop, restart, status, `nova key` (`-m novakit.brain.providers.cli`), `nova history` (`-m novakit.brain.memory.history`), `nova doctor` (`-m novakit.setup.doctor`), `nova update` (`-m novakit.setup.update`), screenshots (`-m novakit.ui.shots`). |
| Install, app and DMG | install.sh, scripts/build_app.sh, scripts/build_dmg.sh, scripts/check_dmg.sh, `-m novakit.setup.update` (updates; `stage` lists the release files). |
| Nightly check | bench/nightly.py (LaunchAgent com.nova.nightly): the tests, the web bench and the learning step. |

## Layout

All code is in the `novakit` package. nova.py at the root is a 13-line entry script with no state.

```
nova.py                 entry script: from novakit.app.main import main
novakit/
  app/                  main.py (start: umask, offline speech models, permissions, main()), startup.py
                        (settings migrations), runtime.py (the Nova object), and its mixins: loop.py (the
                        main loop, the steps of one utterance, sleep, live mode), conversation.py (one turn and its model rounds),
                        commands.py (instant commands, to-dos, scheduled requests), transcribe.py (speech to
                        text), problems.py (the red mascot's problems and how they clear), first_run.py (setup's
                        check, the first talk, learning the voice); instant.py
                        (the instant-command grammar), quitting.py (clean quit)
  brain/                brain.py (Brain: prompt, sessions, learning, warm-up, the streamed request) with its
                        mixins tools.py (TOOLS schemas and tool dispatch) and safety_glue.py (the gate);
                        prompts.py (SYSTEM), keyring.py, chat.py, compact.py, recipes.py
  brain/decide/         decide.py (the small fast model: yes/no, pick one), heard_gate.py (was it for Nova)
  brain/providers/      model providers, key checks, runtime_errors.py (connection and key problems),
                        the `nova key` command (cli.py)
  brain/memory/         memory.py, skills.py, reflect.py (the learning loop), history.py, app_notes.py
  voice/listen/         listener.py (Listener: microphone frames to utterances), wake.py (wake word, stop
                        and sleep words), ears.py, engines.py (speech to text engines; tdt_cpu.py decodes on the CPU), audio_io, vad,
                        utterance, hearing (corrections), voiceid, hotkeys (the talk key: tap switches the
                        listening mode, hold talks), listen_mode (passive or active listening, listening.*),
                        downloads (model files)
  voice/speak/          player.py (speak_stream and the voice, a Nova mixin), pocket.py (the local voice),
                        cloud.py (cloud voices), voice_out.py
  voice/live/           live mode (one realtime session; gemini, openai, fake backends; agent.py)
  hands/                acting.py (the Brain's hands, a mixin), displays.py (screens, screenshots),
                        chrome.py, computer.py (input), pointer, opener, wire.py (hands settings and kill
                        switch), screen_run, verify, worktasks, guide, draw, capture, and the input helpers
    fasthands.py        FastHands, the direct path: an app read as text with ids, and steps on those ids. Its
                        mixins: seeing.py (the text view, described targets), step_gate.py (the safety check of
                        a step), stopping.py (Esc twice, the user taking over)
    act_run.py          one batch of steps, in order; act_state.py (what they share), act_web.py (page elements),
                        act_app.py (an app's controls, windows, menus), act_keys.py (typing, keys), act_pixels.py
    ax.py               Accessibility, one element at a time; apps.py (running apps), axread.py (what an element
                        says it is), axtable.py (the list with ids), axmatch.py (words to a control), axact.py
                        (press, focus, type), axpost.py (events to one app, Background mode), axmenu.py
    webpage.py          the page in Chrome through JavaScript; windows.py (which window takes a click, moving one)
  safety/               the action safety gate (see below), loaded.py (the one availability flag),
                        redact.py, disclosure.py
  settings/             __init__.py (Settings, DEFAULTS, validation) and one module per area
  core/                 paths.py (every folder), log.py (the log line), user.py, store.py (SQLite), filelock.py
  assistant/            todo, schedule (anything at a time), location, proactive, activity, catchup (while you
                        were away: what came due in a sleep or while Nova was off, told once, grouped);
                        meeting/ (a call from the offer to the notes); first_talk.py (after setup)
  integrations/         connectors/ (Google, Slack, Notion), mcp_server.py, and two kinds of other agents.
                        The user's coding agents (Claude Code, Codex), which do jobs for Nova: delegate.py
                        (Delegator: settings, starting a job, its words), assembled from delegate_agents.py (which
                        are here, their command lines, reading the answer), delegate_run.py (the queue, the runs,
                        the review, the stop), delegate_memory.py (which model and account worked) and
                        delegate_services.py (actions in the user's services); delegate_tool.py (the model's two
                        tools), delegate_deliver.py (the result for the user), delegate_prompts.py,
                        delegate_folders.py.
                        What the user connected to any program of theirs: mcp_find.py (MCP servers in settings
                        files, by their shape), service_accounts.py (the places, what is kept, which way leads
                        there), service_scan.py (the scan), service_links.py and mcp_client.py (live
                        connections), service_loop.py (a job with Nova's own model), services.py (Services:
                        the routes, what is new); mailcal.py with mail_services.py (mail and calendar)
                        The user's other personal agents (Hermes, OpenClaw), whose notes Nova can import:
                        agents_bridge.py (Bridge: finding, asking, handing over a job), agents_sync.py (import,
                        export, the ledger), agents_files.py (their files and formats)
  setup/                flow.py (first run), models.py (the providers and models it offers), doctor.py,
                        update.py (updates from git or a signed feed, release staging)
  ui/                   menubar.py, setup_api, meetings_api, panels, control (the sockets), box, shots,
                        overlay_state.py; web/ (the window's pages). The window's local server: server.py (HTTP,
                        token, static files), routes.py (which call answers which path), backend.py and
                        backend_app.py (the data, edits and live updates; the menu bar box, permissions, updates),
                        api_shapes.py, api_errors.py, settings_view.py, window_edits.py, update_notice.py;
                        overlay/ (overlay and companion processes and their clients). The companion: companion.py
                        (starts the process), messages.py (checks the commands), controller.py (runs them and the
                        frame timer), screens.py (its windows), cursor.py and cursor_art.py (the cursor, its marks,
                        its look), drawings.py, drawing_layers.py and cards.py (what the model draws), chrome.py
                        (pills, bubble, notice), geometry.py and drawkit.py (pure math and rules), paint.py,
                        accessibility.py and companion_io.py (shared by all), draw_shots.py (offscreen pictures)
  platform/mac/         notify.py
audio/ launcher/        the Swift audio helper and the app launcher
bench/ scripts/ tests/ docs/
```

Nova and Brain are each one class assembled from mixins (`class Nova(LoopMixin, ConversationMixin,
CommandsMixin, TranscribeMixin, SpeechMixin, ProblemsMixin)`, `class Brain(BrainToolsMixin, BrainHandsMixin,
SafetyGlueMixin, ScreenRunMixin)`), so the methods are spread over files but `self` is one object.
Dependencies point one way: app -> brain, hands, voice -> safety, settings, core.

### Why `novakit` and not `nova`
The repo root holds the `nova` command (a bash script), so a `nova/` folder cannot sit beside it, and a
package named `nova` would also hide nova.py from every `import nova`. tests/test_package_layout.py checks
both, and that running nova.py as `__main__` and importing it again never loads a second copy of a module.

### Import rules (so a moved module never fails quietly)
- Import the module and use its names through it: `from novakit.hands import computer`, then
  `computer.click(...)`. An importer that used another local name keeps it by binding the module
  (`from novakit.core import user as user_profile`), so a test that patches the module reaches the caller.
- Patch a name on the module that looks it up (`monkeypatch.setattr(safety_gate, "gate", ...)`), never
  on a re-export. Package `__init__.py` files re-export nothing.
- Module names written as strings count too: `pytest.importorskip`, `importlib.import_module`, ui/backend.py's
  modules, conftest's live-reader stubs, `-m` entry points and the `python -c` code in bench/nightly.py.
  A wrong name there turns into a quiet skip or a "missing" backend, so tests/test_imports.py resolves every
  one of them, imports every module in a clean interpreter, and checks every import statement statically.
- Import novakit modules at the top of the file, never inside a function. A running Nova keeps the code it
  started with; a lazy import would load a module from disk later, maybe after an update or a merge changed
  it. The only exceptions are a few import cycles and modules that load something heavy, listed with their reason in
  tests/test_imports.py ALLOWED_LAZY (a test fails on any other). Heavy or optional third-party libraries
  (anthropic in keyring.py, mlx, Quartz) may stay lazy, with a comment saying why.
- A few imports are optional (`try: import x except Exception: x = None`). test_imports.py is what catches a
  broken one; keep it passing.
- The model files (speech recognition, the voice, the decision model) are not in this repository: setup downloads
  them, each checked against a pinned SHA-256 (novakit/voice/listen/downloads.py).
- Folders come from novakit.core.paths (DATA, LOG_DIR, KEY_DIR, ROOT; data_dir() honours NOVA_DATA_DIR) and
  the log line from novakit.core.log. Tests patch paths.X once instead of a copy per module.

## The safety gate (novakit/safety)

Every computer-use action passes `gate.gate(name, inp, ctx, scorer=...)` and gets allow, ask or block:
1. `rules.check_action`: the rules and the named-target floor, offline, under 5 ms. Block typing into
   password fields and dangerous shell text; ask for what sends, submits, posts, deletes, pays, buys,
   signs in, quits or closes; allow the rest. The word lists and deny rules are ported from Freefall (MIT;
   the notice is in rules.py).
2. For an action the rules let through that can still change something, a model-scored risk check (ask at
   0.6, 2.5 s timeout, an unusable answer asks) with the offline keyword check as its floor.
3. The confirmations switch (off: every ask runs, except quitting and closing).

Around it: approvals.py (one spoken yes per action, 60 s, dropped by a stop), frames.py (refuse a pixel
click on an area that changed since the last look), opening.py (which links and paths may be opened),
drawing.py (stroke limits, drawing on a signature asks). The parts call each other through the module
(`rules.ask`, `opening.open_link`); a test keeps it that way. When the gate itself fails, Nova asks.

Callers reach the gate through `from novakit.safety import loaded as safety`: `safety.ok` says whether all
six parts imported, and calls go through it (`safety.gate.gate(...)`, `safety.approvals...`). Without the
gate every action asks and nothing is opened. No module keeps its own try/except around a safety import
(tests/test_package_layout.py checks it).

## Data locations
- DATA = ~/Library/Application Support/Nova/
  - nova.db         SQLite (WAL): sessions, messages with FTS5, tasks, notices, seen items, small state
  - memory/         curated memory sections (markdown, bounded size)
  - skills/<name>/SKILL.md   skills in the agentskills.io format (front matter: name, description)
  - settings.json   all rules and schedules (editable by voice through Nova's tools)
- Keys: ~/.config/voice-assistant/keys/ (one file each) or the Keychain. Never printed or logged.
- Logs: ~/Library/Logs/voice-assistant/

## Main interfaces
- `novakit.core.store.Store`: thread-safe. Sessions (start_session, end_session, lineage), messages
  (add_message, search over messages and summaries, messages_around), tasks (add_task, update_task,
  list_tasks; only the user marks a task done), notices (add_notice, list_notices, mark_notice), seen items
  and get_state/set_state.
- `novakit.brain.memory.memory.Memory`: curated sections (user, people, projects, nova), each capped;
  when full, Nova merges or replaces instead of appending. add, replace, remove, prompt_block, as_dict,
  history. Entries are scanned for injected instructions before they are saved.
- `novakit.brain.memory.skills.Skills`: index, load, save (keeps SKILL.prev.md), patch, delete.
- `novakit.settings.Settings`: typed defaults, validated update(patch), rules, change history, describe.
  run_settings_tool serves the model's settings tool.
- `novakit.brain.memory.reflect`: after a session ends, one model call titles and summarizes it, edits
  memory and may write or improve a skill (reflect, reflect_pending).
- novakit/integrations/connectors/: Google (the local `gws` command), Slack and Notion, as plain dicts. Optional: nothing needs
  them. Drafts only; a send needs the user's yes.
- novakit/integrations/mailcal.py: MailCalendar, the one reader of mail and calendar for the tools, the brief, the regular
  checks and the meeting briefs. Its sources are the gws accounts and every service the scan says holds mail or a calendar
  (mail_services.py: one small job with the shape of the answer, no adapter for any product, kept for a while). A Reading says
  what was found and what could not be read: never take the second for an empty one. Tools with nothing behind them are not
  offered, so the model works in the app on the screen.
- novakit/assistant/proactive.py: the morning brief and periodic checks in their own thread, with quiet hours and the
  user's rules; most checks end in "nothing".
- novakit/assistant/meeting/: session.py holds a meeting's state (offered, live, paused, ending, writing, done) and is the
  only writer of it; hearing.py and mute.py make the lines, context.py what the model reads (closed blocks stay the same, so
  the provider's cache holds), moments.py decides about help nobody asked for, answers.py streams the cards, notes.py writes
  and checks the notes, pages.py puts them into memory. novakit/app/meeting_parts.py connects it to Nova; the window talks to
  it through novakit/ui/meetings_api.py.
- novakit/brain/memory/wiki.py: linked Markdown pages with an index and a log. Each fact links to the page it came from; what
  a person writes into a page is kept.
- novakit/assistant/catchup.py: Away notices a gap (the Mac slept: the wall clock jumped and the monotonic
  clock did not; or Nova was not running: the stored heartbeat, state alive_at). Todo, Schedules, Timers and
  the proactive brief ask held(when) before firing, so nothing that came due in the gap fires on its own;
  CatchUp collects those items, marks them given in their source, and Nova says one grouped line when the
  screen is on, with the items in the model's context; the user decides. Quiet hours: what the user set is
  spoken, Nova's own items wait. Setting catch_up.* (enabled, grace_min).
- novakit/assistant/schedule.py: what the user wants to happen later, once or again and again. It knows no topic: the model
  writes an item with the schedule tool (say or do; a rule, exact times, or find_times: words that say what to look up).
  finder() has the model search the web for those times; Schedules looks again when none is left a day ahead or the place
  changed. A `do` item runs as a turn of the user's own on the main loop, with the words they set it up with, so the
  safety gate judges it like any request; it waits for the end of a call. New topics never need code here.
- novakit/integrations/services.py: the services the user connected to a program of theirs, in every account. A scan per place
  finds them; what only looks things up is told by the server (readOnlyHint) or sorted by the model once. Two routes:
  Nova calls the tools itself (Codex through `codex app-server` without running its model, any other program's servers with
  mcp_client.py), in a loop of its own quick model that can run the tools of the picked services only, and only those that
  read unless something is to be changed; or a run of `claude -p`. The first goes first; a way that fails before anything was
  changed is followed by the next. The model has one tool, agent_action, and does not pick the route. services.json keeps
  names only: a server's env and headers are read from its program's file when it is started and go nowhere else.
  mcp_client.py is Nova's own (three requests over stdio or HTTP): the official package brings 28 packages and about a second
  of start. How an agent ran last time (which model and account worked, what failed) is one line in memory's section tools.
- novakit/ui/: see novakit/ui/README.md.

## Rules for everyone
- Nova may be running live from the main checkout. Never start, stop or restart it from a task or a test;
  the user does, after being asked. Work on a branch in a separate worktree.
- Tests and checks never send real input: no real mouse moves, clicks or keystrokes, no posted events, no
  moving windows, no AppleScript that clicks or types, no real accounts. Use fakes, scripts/smoke_start.py,
  or the headless browser benches (hidden Chrome over CDP with event posting blocked).
- Never send, post, delete, pay, buy or sign anything without the user's explicit yes. Drafts are fine.
- Never print, log or copy API keys or tokens.
- Everything configurable: a new policy gets a setting with a safe default (novakit/settings DEFAULTS
  plus validation) and, where sensible, can be changed by voice.
- Behaviour ported from Freefall keeps Freefall's numbers (timeouts, limits, thresholds) unless Nova has a
  measured reason not to. Port and adapt; improve only where it is clearly better, and say so.
- The Nova and Brain mixins are shared: change them with small, local edits; never reformat a file
  wholesale or undo others' work. nova.py stays a short entry script.
- Never use the em dash character anywhere (code, comments, prompts, UI text). Use commas, colons, periods
  or plain hyphens.
- Everything user-facing is plain, friendly English. No internal codes. No AI attribution anywhere.
- Thread safety: the voice loop, the proactive scheduler and the UI server run in different threads or
  processes.
- Do not install system-wide software; Python packages go into .venv only when truly needed.

## Checks before a change lands
- `.venv/bin/python -m pytest tests -q -p no:randomly` (offline, no paid API calls, no real email).
- tests/test_imports.py (every module imports, every import and module-name string resolves, no lazy
  imports of novakit modules) and tests/test_start_smoke.py (nova.py starts with fake audio, ears, voice
  and model, answers, and quits).
- `.venv/bin/python scripts/smoke_start.py --seconds 10` (the same start, from the command line).
- `.venv/bin/python -c "import nova"` from the repo root.
- Offline bench: `.venv/bin/python -I bench/speed_bench.py --runs 3` (stand-in speech to text and model,
  simulated app). bench/day_bench.py and bench/web_bench.py need a real model and Chrome.
