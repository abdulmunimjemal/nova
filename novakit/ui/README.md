# Nova window, menu bar item and control channel

Main files: `server.py`, `menubar.py`, `control.py`, `dev_fake.py`, `web/`,
tests in `tests/test_ui_server.py`.

## Pieces

| File | What it is |
|------|------------|
| `server.py` | Local HTTP server (127.0.0.1 only, random port, token) with a JSON API over Store, Memory, Skills and Settings, plus the web app. Standard library only. |
| `routes.py` | Which backend call answers which `/api/` path. |
| `backend.py`, `backend_app.py` | `Backend`: the data, the edits and the live updates; then the menu bar box, the Settings panel, permissions, History and updates. |
| `api_shapes.py`, `settings_view.py` | The JSON shapes the window reads; the settings as the window shows and edits them. |
| `window_edits.py`, `api_errors.py`, `update_notice.py` | Plain words for an edit that did not go through; the API's errors; the "new version" notice. |
| `web/` | The Nova window: Thread, Today, Tasks, Memory, Skills, Rules and schedule. Plain HTML, CSS and JS. No build step, no CDN. |
| `menubar.py` | Menu bar sparkle with Open Nova, Morning brief now, Pause or Resume listening, Quit Nova. Opens a native window (NSWindow, sidebar vibrancy, WKWebView). |
| `control.py` | Unix socket line protocol. `ControlServer(handler).start()` for Nova, `send(cmd)` for clients. |
| `dev_fake.py` | In-memory stand-ins for Store, Memory, Skills, Settings with realistic sample data. |

All files live in DATA = `~/Library/Application Support/Nova/` (override with `NOVA_DATA_DIR`,
used by tests and development).

| File in DATA | Written by | Purpose |
|------|-----------|---------|
| `ui.port` | server (600) | port of the running window server |
| `ui.token` | server (600) | random token, required as `X-Nova-Token` on every `/api/` call |
| `control.sock` | Nova (600) | commands from the menu bar and window to Nova |
| `menubar.sock` | menu bar (600) | commands from Nova to the menu bar |

## Running

```bash
# development, sample data, open the window right away
.venv/bin/python -m novakit.ui.menubar --fake --open

# the server alone (prints a URL with the token; open it in Safari to poke around)
.venv/bin/python -m novakit.ui.server --fake [--fake-live 8]
.venv/bin/python scripts/meeting_demo.py                  # a made-up meeting, live, on the real server

# normal use: Nova starts the menu bar as a child process
.venv/bin/python -m novakit.ui.menubar
```

`menubar.py` uses a server that is already running (it reads `ui.port` and `ui.token` and pings
it). If none answers, it starts one in its own process over the real modules (`store`, `memory`,
`skills`, `settings`; SQLite WAL and the modules' file locks make that safe across processes).
When none of the real modules can be imported it falls back to sample data and the sidebar says
"Showing sample data".

Other flags: `--section today`, `--size 1180x780`, `--appearance dark`, `--debug`,
`--shot out.png --quit-after-shot` (saves a PNG of the real window, for visual checks).

## Wiring Nova (what the main engineer needs to do)

1. Run the control server in Nova and handle the commands below:

   ```python
   from novakit.ui.control import ControlServer

   def handle(cmd: dict) -> dict:
       c = cmd["cmd"]
       if c == "status":
           return {"ok": True, "running": True, "listening": not paused, "state": overlay_state}
       if c == "pause_listening":   pause_mic();  return {"ok": True, "listening": False}
       if c == "resume_listening":  resume_mic(); return {"ok": True, "listening": True}
       if c == "brief_now":         proactive.brief_now(); return {"ok": True}
       if c == "quit":              threading.Thread(target=shutdown).start(); return {"ok": True}
       return {"ok": False, "error": f"Unknown command {c}"}

   control = ControlServer(handle).start()      # DATA/control.sock
   ```

   The handler runs on a worker thread. Keep it fast (start long work on another thread).

2. Start the menu bar as a child process (like the overlay) and stop it on exit:

   ```python
   menubar = subprocess.Popen([sys.executable, "-m", "novakit.ui.menubar"], cwd=HERE)
   ...
   menubar.terminate()
   ```

   Optionally host the window server inside Nova instead, so the window gets instant live
   updates without file watching. Start it before the menu bar; the menu bar will reuse it:

   ```python
   from novakit.ui.server import start_server
   ui = start_server(store=store, memory=memory, skills=skills, settings=settings)
   ui.publish("state", {"state": "speaking"})   # mascot in the sidebar follows Nova
   ui.stop()                                    # on exit
   ```

   Without that, the server watches `nova.db`, `nova.db-wal`, `settings.json`, `memory/` and
   `skills/*/SKILL.md` (every 0.8 s) and the window refreshes on its own.

3. Optional: tell the menu bar about state changes and open the window by voice
   ("Hey Nova, show me my tasks"):

   ```python
   from novakit.ui.control import send, menubar_socket_path
   send({"cmd": "open", "section": "tasks"}, path=menubar_socket_path())
   send({"cmd": "state", "state": "listening", "listening": True}, path=menubar_socket_path())
   ```

   Or, if the server runs in another process, `POST /api/publish {"kind": "state", "data": {"state": "thinking"}}`
   with the token from `ui.token`.

## Control protocol

Unix domain socket, stream. The client sends one JSON object and a newline; the server answers
with one JSON object and a newline. More lines may follow on the same connection, one reply each.
Max line 64 KB. Every reply has `"ok"`; failures add `"error"` in plain English. If the handler
raises, the reply is `{"ok": false, "error": "RuntimeError: ..."}`. `send()` never raises; when
nobody listens it returns `{"ok": false, "unreachable": true, "error": "Nova is not running."}`.

Nova's socket, `DATA/control.sock` (sent by the menu bar and the window):

| Request | Reply |
|---------|-------|
| `{"cmd": "status"}` | `{"ok": true, "running": true, "listening": true, "state": "sleeping"}` (state: sleeping, waking, listening, thinking, speaking, acting, error) |
| `{"cmd": "pause_listening"}` | `{"ok": true, "listening": false}` |
| `{"cmd": "resume_listening"}` | `{"ok": true, "listening": true}` |
| `{"cmd": "brief_now"}` | `{"ok": true}` (give the morning brief now) |
| `{"cmd": "quit"}` | `{"ok": true}` then Nova exits |

Example from a shell:

```bash
printf '{"cmd":"status"}\n' | nc -U "$HOME/Library/Application Support/Nova/control.sock"
```

Menu bar socket, `DATA/menubar.sock` (sent by Nova):

| Request | Effect |
|---------|--------|
| `{"cmd": "ping"}` | `{"ok": true, "port": 53123}` |
| `{"cmd": "open", "section": "tasks"}` | opens or focuses the window; section is optional: thread, today, tasks, memory, skills, rules |
| `{"cmd": "close"}` | closes the window |
| `{"cmd": "state", "state": "listening", "listening": true}` | updates the menu bar icon and menu at once, and the sidebar mascot when the menu bar hosts the server |
| `{"cmd": "quit"}` | quits the menu bar process |

The menu bar also polls `status` every 5 seconds. Icon: filled sparkle = listening, outlined =
paused, faint outline = Nova not running (then the menu shows "Nova is not running" and only
Open Nova and Quit work).

## HTTP API

Every `/api/` call needs `X-Nova-Token: <DATA/ui.token>`. Host must be `127.0.0.1:<port>` or
`localhost:<port>`; a cross-site `Origin` is refused. Errors are `{"ok": false, "error": "..."}`
with 400, 401, 403, 404 or 503 (module not available). Times are epoch seconds (floats).

| Method and path | Body or query | Returns |
|-----------------|---------------|---------|
| GET `/api/ping` | | `{ok, version}` |
| GET `/api/status` | | `{fake, sources, version, nova: <status reply>, state}` |
| GET `/api/thread` | `offset`, `limit` (sessions) | `{sessions: [{id, title, summary, started, ended, messages: [...]}], has_more}` oldest first |
| GET `/api/sessions` | `limit` | `{sessions}` |
| GET `/api/sessions/<id>/messages` | | `{messages: [{id, session_id, ts, role, text, meta}]}` |
| GET `/api/search` | `q`, `limit` | `{hits: [{session_id, message_id, ts, role, snippet, session_title}]}` (`[term]` marks matches) |
| GET `/api/tasks` | `status` optional | `{tasks: [{id, title, details, status, source, due_at, created_at, updated_at}]}` |
| POST `/api/tasks` | `{title, details?, status?}` | `{id}` (source "user") |
| PATCH `/api/tasks/<id>` | any of `{title, details, status, due_at}` | `{id}` |
| GET `/api/memory` | | `{sections: [{key, label, hint, entries, chars, limit}]}` |
| POST `/api/memory/<section>` | `{action: "add", entry}`, `{action: "replace", old, new}`, `{action: "remove", old}` | `{ok, message, sections}` (ok false with a friendly message when nothing changed) |
| GET `/api/skills` | | `{skills: [{name, description, uses, updated}]}` |
| GET `/api/skills/<name>` | | `{name, text}` (full SKILL.md, does not count as a use) |
| GET `/api/settings` | | view: `brief_enabled, brief_time, brief_rule, quiet_start, quiet_end, urgent_in_quiet, checks_enabled, busy_every, busy_days, busy_start, busy_end, other_every, speak_policy, rules, accounts, changes, editable` |
| PATCH `/api/settings` | `{set: {brief_time: "09:00", busy_every: 45, "account:slack": true, ...}}`, or `{add_rule: "..."}`, or `{remove_rule: "<exact text>"}` | `{ok, changed, message, settings}` |
| GET `/api/notices` | `limit`, `unread_only=1` | `{notices: [{id, kind, title, body, urgency, ts, read, delivered_via}]}` |
| POST `/api/notices/<id>/read` | | `{ok}` |
| GET `/api/events` | `since=<version>`, `timeout` (s, max 55) | long poll: `{version, areas: ["thread","tasks","notices","memory","skills","settings","meeting"], events, state}` |
| `/api/meetings...` | see `novakit/ui/meetings_api.py` | list, search, read, edit and delete meetings; live commands, help, notes, actions and questions |
| POST `/api/control` | `{cmd}` one of status, brief_now, pause_listening, resume_listening | Nova's reply |
| POST `/api/publish` | `{kind, data}` | `{version}` (kind "state" sets the sidebar mascot) |

Settings edits go through `Settings.update()` with a minimal nested patch (only the changed
leaves), tagged `source="window"` so the change history says "In this window".

## Tests

```bash
.venv/bin/python -m pytest tests/test_ui_server.py -q
```
