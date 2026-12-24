"""The model's tools: their schemas (TOOLS) and BrainToolsMixin, which runs one tool call (Brain._run_tool) and
the tasks and open tools."""

import subprocess
import time
from novakit.brain.memory.memory import MEMORY_TOOLS, SKILL_TOOLS, MEMORY_TOOL_NAMES, run_memory_tool
from novakit.brain.memory import wiki as wiki_mod
from novakit.brain import mail_tools
from novakit.integrations import mailcal
from novakit.settings import SETTINGS_TOOLS, run_settings_tool
from novakit.assistant.meeting import session as meeting_mod
from novakit.assistant import first_talk
from novakit.assistant import schedule as schedule_mod
from novakit.assistant import todo as todo_mod
from novakit.app import instant
from novakit.hands import spotlight
from novakit.hands import shell as shell_mod
from novakit.brain import go_ahead as go_ahead_mod
from novakit.core.log import log
from novakit.safety import redact
from novakit.hands import draw as draw_mod  # the model's drawings and the answer card (novakit/hands/draw.py, novakit/ui/overlay/companion.py)
from novakit.hands.screen_run import PORT_TOOLS
from novakit.hands import computer
try:
    from novakit.integrations import agents_bridge    # Hermes and OpenClaw share memory with Nova, jobs handed to them
except Exception:                       # Nova runs without it
    agents_bridge = None
try:
    from novakit.integrations import delegate_tool          # ask_agent: the user's own Claude Code or Codex
except Exception:                       # Nova runs without it
    delegate_tool = None
from novakit.hands import pointer as pointer_mod  # the pointer lane: a grounding model clicks a described target
from novakit.voice.listen import listen_mode
from novakit.safety import loaded as safety
from novakit.hands import apps
from novakit.hands.chrome import chrome
from novakit.hands.displays import image_block
from novakit.hands import displays as displays_mod
from novakit.hands import actgrammar
from novakit.core import user as user_profile
from novakit.hands import opener
from novakit.hands import pictures
from novakit.brain import think as think_mod  # hard questions go to the smart model
from novakit.brain.memory import packs as packs_mod  # skill packs from others (SKILL.md format)
from novakit.hands import wire as handswire


NO_SEARCH = ("Web search is not available right now (it is off, or this model provider has none). Answer from "
             "what you know and say it may be out of date; open a page in the browser only if they ask to see it "
             "or the answer really needs it.")


def tool(name, description, props=None, required=None, strict=True):
    return {"name": name, "description": description, "strict": strict, "eager_input_streaming": True,
            "input_schema": {"type": "object", "properties": props or {}, "required": required or [],
                             "additionalProperties": False}}


TOOLS = [
    tool("see", "Read an app as text: its buttons, links, fields and, on web pages, links and text, each with an id. "
         "Fast and exact: use it, not look, to find what to click or type into. app: empty for the front app. "
         "find: optional words to list only the best matches. [menu], [popover], [sheet], [dialog] mark controls open on "
         "top: prefer them to a same-named control behind. '(more not listed)' means the list was cut off: use find.",
         {"app": {"type": "string"}, "find": {"type": "string"}}, [], strict=False),
    tool("act", "Run steps in order on element ids from see or the context (ids from the last 8 reads stay usable; "
         "each is re-checked before use, and a changed one fails with 'read the app again'). Steps: "
         "{do: click, id} presses it exactly (disabled controls are refused); {do: type, id, text, submit} fills a field, "
         "replacing its text after a checked select-all (no id = types at the focus; submit true presses return; up "
         "to 2000 characters a step); {do: insert, text} types one clean line at the focus; {do: key, keys} like cmd+l, "
         "return, ⌘⇧T (repeat: n); {do: scroll, direction, amount, id optional}; {do: focus, id}; {do: menu, id}; "
         "{do: menu_pick, path: 'View > Show Sidebar'} runs a menu bar command; "
         "{do: paste_text, text} puts text in at the focus in one go, or a whole table with rows: [[cell, cell], ...]; "
         "{do: draw, id, strokes: [[[x,y],[x,y],...], ...]} drags on a web element (canvas, slider, "
         "map) along each stroke, points as fractions of the element (0,0 top-left, 1,1 bottom-right); "
         "{do: drag, id, to: id} drag and drop (or to_text: visible text to drop on, like a column or folder name; or dx, dy in points); "
         "{do: double_click, id}; {do: right_click, id}; {do: middle_click, id}; {do: triple_click, id}; {do: move, id} hovers; "
         "{do: key, keys, hold: seconds} holds a key; {do: hold, key} and {do: release, key or 'all'} keep a "
         "modifier down across later steps (shift-click a range); held keys are always let go when the batch ends. "
         "Pixels of the last look image, only for things see cannot list: {do: click, x, y, button: left|right|middle, "
         "count: 1-3, mods: [shift, cmd]}; {do: move, x, y} hovers; {do: drag, x, y, x2, y2, mods}; {do: scroll, x, y, "
         "dx, dy} exact pixels (dy > 0 down, dx sideways); {do: hold_mouse, x, y, button}, more move steps, then "
         "{do: release_mouse} for a drawn path; {do: copy, x, y, w, h} puts that part of the screen on the clipboard "
         "as a picture (at least 8 x 8). Steps on the screens these steps bring up go in then, by the words of their "
         "controls. "
         "{do: open, name} opens an app, folder or https link. "
         "{do: window, how} moves or resizes the app's window: left half, right half, top half, bottom half, left third, "
         "right third, maximize, center, or x, y, w, h; add display: laptop, external, main to move it to that monitor; "
         "{do: wait, seconds} up to 10, only for something slow (a download, an export): act itself waits for the "
         "screen to answer each step. Steps may also be plain lines like 'click 120 340 right' or 'press cmd+shift+t'. "
         "Esc pressed twice, or the user taking the mouse or keyboard, stops the batch at once. "
         "Returns what happened and the app's new text view; when you click by position, also a picture of the screen "
         "as it is now, so no look is needed after it.",
         {"steps": {"type": "array", "items": {"anyOf": [{"type": "object"}, {"type": "string"}]}},
          "then": {"type": "array", "items": {"anyOf": [{"type": "object"}, {"type": "string"}]},
                   "description": "The steps after those, on the screens they bring up (a menu, a dialog, the field a "
                                  "search button opens, the results, the next page), each naming its control by the "
                                  "words it will show: {do: click, target: 'Save'}, {do: type, target: 'Search', text}. "
                                  "Write them whenever you can tell what comes next, up to the end of the task. Each "
                                  "runs as soon as its control appears; the call stops at the first that does not, "
                                  "and you go on from the view it returns, so a wrong guess costs nothing."},
          "app": {"type": "string", "description": "Empty for the front app."}}, ["steps"], strict=False),
    tool("look", "A view of the screen, for you. Leave display out: the monitor you are working on (where the front app is) "
         "comes first and every other one after it, so nothing on another monitor is missed. To act on another one, look "
         "with its number first. For visual questions and things see cannot "
         "list; slower than see. Pixel steps in act (x, y) are pixels of the first image; the reply says where the pointer is.",
         {"display": {"type": "integer"}}, [], strict=False),
    tool("take_screenshot", "Make a screenshot for the user: a picture of an app's window, even behind others, or of a whole "
         "monitor, saved where their screenshots go and copied to the clipboard. One call, nothing to click. If they want "
         "their own screenshot app used, use that, and this when it does not work.",
         {"app": {"type": "string", "description": "The app whose window to take. Empty: the monitor."},
          "display": {"type": "integer"}}, [], strict=False),
    tool("hover", "Move the pointer over a spot without clicking (to show a tooltip or a hover menu): an id from see, "
         "or x, y pixels of the last look image.",
         {"id": {"type": "string"}, "x": {"type": "number"}, "y": {"type": "number"},
          "app": {"type": "string"}}, [], strict=False),
    tool("inspect", "A close-up of part of the last look image (x, y, w, h in its pixels), upscaled up to 4x and taken at "
         "full screen resolution, plus what control is at its centre. For small text or icons look shows too small.",
         {"x": {"type": "number"}, "y": {"type": "number"}, "w": {"type": "number"}, "h": {"type": "number"}},
         ["x", "y", "w", "h"], strict=False),
    tool("copy_region", "Copy part of the screen to the clipboard as a picture (x, y, w, h in pixels of the last look "
         "image, at least 8 x 8), to paste into a chat or document. It replaces what the user had copied.",
         {"x": {"type": "number"}, "y": {"type": "number"}, "w": {"type": "number"}, "h": {"type": "number"}},
         ["x", "y", "w", "h"], strict=False),
    tool("guide", "Teach instead of doing: when the user asks 'show me how to', 'teach me', 'walk me through' or 'where "
         "is', call see first, then plan steps using ids from that view only (call guide right away; ids expire). Nova "
         "boxes each control on screen, says the line, waits until the user does it, then moves on; you never act. "
         "Each step: say is one short spoken line; expect click (they click it), type (they type into it; text is what "
         "to type if known) or any (a key or click, for keyboard shortcuts; id may be omitted). Controls that appear "
         "only after a step (a menu, a new page) cannot be planned yet: guide up to there, and when you hear it ended, "
         "see again and start a new guide. action stop cancels; status reports progress. Do not call act while a "
         "guide runs. action show (a question about the screen, 'where is', 'what does this do'): answer is the "
         "written answer card (Markdown), marks up to 6 draw lines (box, arrow, step, point X Y snaps to the "
         "element there) showing where to look. action zoom: x, y, w, h pixels of the last look, returned "
         "upscaled with the element at its centre. In guide mode acting tools are refused; you only show.",
         {"action": {"type": "string", "enum": ["start", "stop", "status", "show", "zoom"]},
          "answer": {"type": "string", "description": "show: the written answer, Markdown."},
          "marks": {"type": "array", "maxItems": 6, "items": {"type": "string"},
                    "description": "show: draw lines, e.g. 'box #e12 \"Settings\"' or 'point 640 300'."},
          "x": {"type": "number"}, "y": {"type": "number"}, "w": {"type": "number"}, "h": {"type": "number"},
          "steps": {"type": "array", "maxItems": 12, "items": {"type": "object", "properties": {
              "id": {"type": "string", "description": "Element id from see, e.g. w12 or e7."},
              "say": {"type": "string", "description": "One short spoken line, e.g. 'Click Settings, top right.'"},
              "expect": {"type": "string", "enum": ["click", "type", "any"]},
              "text": {"type": "string", "description": "For type: what they should type, if known."},
              "label": {"type": "string", "description": "2 to 4 words shown next to the box."}},
              "required": ["say", "expect"]}},
          "done_say": {"type": "string", "description": "Spoken when every step is done. Default: That's it."}},
         ["action"], strict=False),
    schedule_mod.TOOL,
    tool("spotlight", "The Mac's Spotlight index (what Cmd+Space searches), instantly and without showing anything: find "
         "apps, files and folders by name, and open the best match with open=true. Use it to open any file, folder or "
         "app the user names, with open=true in the first call when they asked to open it (one call, no Open dialog). For a System Settings pane, open_url x-apple.systempreferences:<pane id> instead.",
         {"query": {"type": "string"}, "open": {"type": "boolean"}}, ["query"], strict=False),
    tool("recent_activity", "What the user had in front of them over the last minutes: app, window title, web page and "
         "address, newest last. Use it for 'this', 'that page', 'what was I doing', 'go back to'.",
         {"minutes": {"type": "integer"}}, [], strict=False),
    tool("fix_hearing", "The speech recognizer misheard a word, name or company (the user corrected you, or a known name "
         "came through wrong, e.g. 'acme corp' heard as 'a me corp'). Saves the fix forever; every later transcript is "
         "corrected before you read it. Call it the first time, immediately. remove=true deletes a wrong fix.",
         {"heard": {"type": "string", "description": "What the transcript said."},
          "meant": {"type": "string", "description": "The right spelling."},
          "remove": {"type": "boolean"}}, ["heard"], strict=False),
    tool("open_app", "Open or switch to a Mac app by name, e.g. Safari, Notes, Calendar.",
         {"name": {"type": "string"}}, ["name"], strict=False),
    tool("open_url", "Open a web address in the default browser.", {"url": {"type": "string"}}, ["url"], strict=False),
    tool("browser", "Instant Chrome control, no clicking: list open tabs, switch to an open tab whose title or address "
         "matches query, open a url in a new tab, or go back/forward/reload the current tab. monitor: work in the "
         "Chrome window on another monitor (query: main, laptop, external, a number or name); it opens a window there "
         "if needed, and later browser work stays on that monitor until changed.",
         {"action": {"type": "string", "enum": ["list_tabs", "switch_tab", "open", "back", "forward", "reload", "monitor"]},
          "query": {"type": "string", "description": "switch_tab: words from the tab title or address. monitor: which "
                    "monitor. Else empty."},
          "url": {"type": "string", "description": "For open, else empty."}},
         ["action", "query", "url"], strict=False),
    tool("check_email", "List recent emails. account: one connected account, or all.",
         {"account": {"type": "string", "description": "A connected account name, or all."},
          "hours_back": {"type": "integer", "description": "How far back to look, default 24."},
          "query": {"type": "string", "description": "Optional mail search, e.g. from:lina is:unread. Empty for all."}},
         ["account", "hours_back", "query"]),
    tool("read_email", "Read one email in full.", {"account": {"type": "string", "description": "The account name, as check_email shows it, or empty for the first one."},
                                                   "id": {"type": "string"}}, ["account", "id"]),
    tool("draft_email", "Create a draft (never sends). For a reply, give reply_to_id and leave to and subject "
         "empty to reuse the original. After drafting, read the key part back and ask whether to send it.",
         {"account": {"type": "string", "description": "The account name, as check_email shows it, or empty for the first one."}, "to": {"type": "string"},
          "subject": {"type": "string"}, "body": {"type": "string"},
          "reply_to_id": {"type": "string", "description": "Id of the email being replied to, or empty."}},
         ["account", "to", "subject", "body", "reply_to_id"]),
    tool("send_draft", "Send a draft. Only after the user clearly said yes to sending that exact draft.",
         {"account": {"type": "string", "description": "The account name, as check_email shows it, or empty for the first one."}, "draft_id": {"type": "string"}},
         ["account", "draft_id"]),
    tool("calendar", "List calendar events. account: one connected account, or all.",
         {"account": {"type": "string", "description": "A connected account name, or all."},
          "days_ahead": {"type": "integer", "description": "0 for the rest of today, 1 for through tomorrow, etc."}},
         ["account", "days_ahead"]),
    tool("timer", "Nova's own timers: they ring with a notice and sound, and survive a restart. Use this for any "
         "timer or countdown, never the Clock app or a web page. action: set (minutes and/or seconds, label such as "
         "'tea'), cancel (all timers), list.",
         {"action": {"type": "string", "enum": ["set", "cancel", "list"]},
          "minutes": {"type": "number", "description": "For set, else 0."},
          "seconds": {"type": "number", "description": "For set, else 0."},
          "label": {"type": "string", "description": "What the timer is for, else empty."}},
         ["action", "minutes", "seconds", "label"]),
    tool("tasks", "The user's task list (also their to-dos and reminders). action: list (status filter or empty for "
         "open tasks), add (title, details, due), update (id plus new title, status or due). Statuses: active, waiting "
         "(waiting on the user), done, dropped. due: when to remind them, worked out from the time in [context] and written "
         "like 2026-03-14T17:00; a day without a time means 09:00; 'none' clears it; empty leaves it. Snooze or move a "
         "reminder with update and due. Set done or dropped only when the user says so.",
         {"action": {"type": "string", "enum": ["list", "add", "update"]},
          "id": {"type": "integer", "description": "Task id for update, else 0."},
          "title": {"type": "string", "description": "For add or a rename, else empty."},
          "details": {"type": "string", "description": "For add, else empty."},
          "status": {"type": "string", "enum": ["", "active", "waiting", "done", "dropped"]},
          "due": {"type": "string", "description": "For add or update: when to remind, like 2026-03-14T17:00; 'none' "
                  "clears it; empty leaves it."}},
         ["action", "id", "title", "details", "status", "due"]),
    tool("morning_brief", "Prepare and give the morning brief right now.", strict=False),
    tool("check_now", "Check mail, calendar and every service they are connected to right now for anything that needs the user.",
         strict=False),
    tool("show_window", "Open the Nova window on a section: thread, today, tasks, memory, skills or rules.",
         {"section": {"type": "string", "enum": ["thread", "today", "tasks", "memory", "skills", "rules"]}},
         ["section"], strict=False),
    tool("go_to_sleep", "Stop listening until the user says the wake word again. minutes: for how long, when they say it (or "
         "until a time: the minutes until then); in that time you say nothing on your own either, and only your name wakes "
         "you. reminders: true only when they say their reminders or timers may still wake you; each is said and you sleep on.",
         {"minutes": {"type": "number", "description": "0 when they give no time."},
          "reminders": {"type": "boolean"}}, strict=False),
    tool("listening", "How you listen and whether you speak, when they say so in any words. quiet: say nothing and answer "
         "nothing for minutes (0: until they tell you), only your name still reaches you; then reply [silent]. talk: end "
         "that early. everything: answer all that is said, no name needed. when_called: only when they call you. "
         "new_topic: they drop the subject or want a fresh start; the conversation so far is forgotten.",
         {"mode": {"type": "string", "enum": ["quiet", "talk", "everything", "when_called", "new_topic"]},
          "minutes": {"type": "number", "description": "For quiet; 0 until they tell you."}}, ["mode"], strict=False),
    tool("voice_id", "Their voice, so that other people and videos are not taken for them. learn: from what they said to you in "
         "this talk, only after they said yes to it. forget: delete it. status.",
         {"do": {"type": "string", "enum": ["learn", "forget", "status"]}}, ["do"], strict=False),
    tool("get_to_know", "What you found on this Mac and what is not set up yet, to lead a talk about it: when they want to set "
         "you up, go on with the first talk, or find out together what you could do for them.", strict=False),
    tool("mac", "Switches of the Mac itself, at once and without clicking: volume (level 0 to 100), dark or light look, "
         "display_off, quit_app or hide_app (app: its name).",
         {"do": {"type": "string", "enum": ["volume", "dark", "light", "display_off", "quit_app", "hide_app"]},
          "level": {"type": "number"}, "app": {"type": "string"}}, ["do"], strict=False),
]


for _t in MEMORY_TOOLS + [wiki_mod.PAGE_TOOL] + SKILL_TOOLS + SETTINGS_TOOLS:
    TOOLS.append({**_t, "eager_input_streaming": True})


TOOLS.extend(PORT_TOOLS)          # working tasks, app notes, privacy (novakit/hands/screen_run.py)


TOOLS.extend([draw_mod.DRAW_TOOL, draw_mod.ANSWER_TOOL])   # drawings on screen, the written answer card


TOOLS.append(pointer_mod.POINT_TOOL)       # the pointer lane (offered only while pointer.grounder is on)


if agents_bridge is not None:
    TOOLS.append(agents_bridge.AGENTS_TOOL)    # the user's other agents: status, sync, hand a job over


if delegate_tool is not None:
    TOOLS.append(delegate_tool.ASK_AGENT_TOOL)  # hand code, scripts and deep questions to Claude Code or Codex
    TOOLS.append(delegate_tool.AGENT_ACTION_TOOL)  # act in the user's services through their Claude Code's MCP
TOOLS.append(meeting_mod.TOOL)                 # the call the user is in: help on screen, notes, what was said
TOOLS.append(think_mod.THINK_TOOL)             # a hard question to the smart model
TOOLS.append(shell_mod.SHELL_TOOL)             # a terminal command (hands.shell)
TOOLS.append(go_ahead_mod.GO_AHEAD_TOOL)       # one yes for a whole job (safety.go_ahead)
TOOLS.append(packs_mod.SKILL_PACKS_TOOL)       # install skill packs (how to work in apps and sites)


assert sum(1 for _t in TOOLS if _t.get("strict")) <= 20, "the API allows at most 20 strict tools"



# Settings only the user may change, in their own words: never from a turn that came from mail, pages or tools.
# What Nova may do, who may use it, and who gets what it hears and sees.
SAFETY_KEYS = ("safety.", "agents.delegate_can_edit", "agents.build_jobs", "agents.work_dir", "agents.actions", "agents.share", "mcp.",
               "provider.", "smart_model.", "fast_model.", "live.", "voice.engine", "speech.engine", "speech.server_url", "speech.decide",
               "capture.", "privacy.", "accounts.", "updates.")


def touches_safety(changes) -> bool:
    """True when any change sets a safety key, also through a nested value ({"key": "agents", "value":
    {"build_jobs": true}}), which update_settings would flatten."""
    def keys(prefix: str, value):
        if isinstance(value, dict):
            for k, v in value.items():
                yield from keys(f"{prefix}.{str(k).strip()}" if prefix else str(k).strip(), v)
        else:
            yield prefix
    for c in changes or []:
        if not isinstance(c, dict):
            continue
        for k in keys(str(c.get("key", "")).strip(), c.get("value")):
            if (k + ".").startswith(SAFETY_KEYS) or k.startswith(SAFETY_KEYS):
                return True
    return False


class BrainToolsMixin:
    """Brain: one tool call (_run_tool) and the tasks and open tools."""

    def run_timer_tool(self, inp: dict) -> str:
        """Set, cancel or list Nova's own timers (novakit/app/instant.py)."""
        timers = getattr(self.nova, "timers", None) if self.nova else None
        if timers is None:
            return "Timers are not available right now."
        action = str(inp.get("action") or "set")
        if action == "cancel":
            n = timers.cancel_all()
            return f"Cancelled {n} timer{'s' if n != 1 else ''}." if n else "There is no timer running."
        if action == "list":
            now = time.time()
            items = [f"{t['label']}: {max(0, round((t['end'] - now) / 60, 1))} min left" for t in list(timers.items)]
            return "; ".join(items) if items else "No timers are running."
        try:
            secs = float(inp.get("minutes") or 0) * 60 + float(inp.get("seconds") or 0)
        except (TypeError, ValueError):
            secs = 0
        if not 1 <= secs <= 24 * 3600:
            return "A timer needs a length between 1 second and 24 hours."
        mins = secs / 60
        length = (f"{int(secs)} second{'s' if secs != 1 else ''}" if secs < 60 else
                  f"{mins:g} minute{'s' if mins != 1 else ''}")
        what = str(inp.get("label") or "").strip()[:40]
        label = f"{what} ({length})" if what else length
        timers.add(secs, label)
        return f"Timer set: {label}. It rings with a notice when it ends."

    def run_listening_tool(self, inp):
        """Be quiet for a while, listen to everything or only when called, or start the conversation afresh."""
        mode, nova = inp.get("mode"), self.nova
        if mode == "new_topic":
            self.fresh_requested = True
            return "The conversation starts afresh after this reply. Say one or two words at most."
        if nova is None:
            return "Not available."
        if mode in ("quiet", "talk"):
            minutes = float(inp.get("minutes") or 0)
            nova.quiet_for(0 if mode == "talk" else minutes or None)
            return "You talk again." if mode == "talk" else (
                f"Quiet {f'for {minutes:g} minutes' if minutes else 'until they tell you'}. Reply [silent] now.")
        want = {"everything": listen_mode.ACTIVE, "when_called": listen_mode.PASSIVE}.get(mode)
        if want is None:
            return "Pick one of the modes."
        nova.listen_mode.set(want, "by voice", source="voice")
        return f"Done. Say only: {listen_mode.LINES[want]}"

    def run_shell_tool(self, inp):
        """A terminal command, through the same safety check and spoken yes as a step on the screen."""
        cmd = str(inp.get("command") or "").strip()
        if not self.turn_from_user:
            return f"Refused: this turn did not come from {user_profile.name()}."
        mode = self._open_mode()
        if mode == "guide":
            return "Refused: guide mode never acts. Tell the user the command instead."
        if mode == "dry_run":
            return f"Dry run: would run {cmd}"
        if safety.ok:
            step = {"text": cmd}                          # the gate and the yes read the command as the step's words
            key = safety.approvals.action_key("shell", step)
            self._yes_once = bool(self._take_yes([key]))
            try:
                v = self._safety("shell", step, {"task": self.task_words(), "from_user": True})
            finally:
                self._yes_once = False
            if v.get("verdict") == "block":
                return f"Refused: {v.get('reason') or 'blocked by the safety rules'}."
            if v.get("verdict") == "ask":
                self._ask_yes(key, v.get("reason") or "it changes something")
                return (f"Needs a spoken yes from {user_profile.name()}: {v.get('reason')}. Ask out loud in one short "
                        "question that says what the command will do. A clear yes in their next words, within a "
                        "minute, approves this one command once: then run exactly the same command again. Anything "
                        "else, silence or a stop means no.")
        log(f"  [shell] {redact.input_line('shell', inp)}")
        return shell_mod.run(cmd, str(inp.get("folder") or ""), inp.get("timeout_s"))

    def run_mac_tool(self, inp):
        do, app = inp.get("do"), str(inp.get("app") or "").strip()
        if do == "volume":
            level = max(0, min(100, int(inp.get("level") or 0)))
            return f"Done: volume {level}." if instant.osa(f"set volume output volume {level}") else "That did not work."
        if do in ("dark", "light"):
            ok = instant.osa(f'tell application "System Events" to tell appearance preferences to set dark mode to {"true" if do == "dark" else "false"}')
            return f"Done: the {do} look." if ok else "That did not work."
        if do == "display_off":
            return "Done." if subprocess.run(["pmset", "displaysleepnow"], timeout=5).returncode == 0 else "That did not work."
        if do not in ("quit_app", "hide_app") or not app:
            return "Say what to do, and the app's name for quit_app and hide_app."
        why = self.gate_instant((do, app, f"{'quit' if do == 'quit_app' else 'hid'} {app}"), self.task_words(), asked=self._asked_for)
        if why:
            return f"Not done. Say this: {why}"
        return f"Done: {app}." if (instant.quit_app if do == "quit_app" else instant.hide_app)(app) else f"{app} is not running."

    def run_schedule_tool(self, inp):
        """Anything at a time (novakit/assistant/schedule.py). What will run on its own later is set up by the user only."""
        sch = getattr(self, "schedules", None)
        if sch is None:
            return "Scheduling is not available right now."
        if inp.get("do") and not self.turn_from_user:
            return f"Refused: this turn did not come from {user_profile.name()}. Ask them first."
        return sch.run_tool(inp, asked=self.task_words())

    def run_tasks_tool(self, inp):
        action = inp.get("action")
        due_text = str(inp.get("due") or "").strip()
        due = None if not due_text else "none" if due_text.lower() == "none" else todo_mod.to_dt(due_text)
        if due_text and due is None:
            return f"'{due_text}' is not a time I can use. Write it like 2026-03-14T17:00."
        if action == "add":
            title = str(inp.get("title") or "").strip()
            if not title:
                return "A task needs a title."
            tid = self.store.add_task(title, str(inp.get("details") or ""), source="nova",
                                      due_at=todo_mod.iso(due) if due and due != "none" else None)
            return f"Added task {tid}: {title}." + (f" I'll remind them {todo_mod.say_when(due)}."
                                                     if due and due != "none" else "")
        if action == "update":
            tid = int(inp.get("id") or 0)
            fields = {}
            if inp.get("title"):
                fields["title"] = inp["title"]
            if inp.get("status"):
                fields["status"] = {"waiting": "waiting_on_user"}.get(inp["status"], inp["status"])
            if not (tid and (fields or due)):
                return "Give a task id and what to change."
            if self.store.get_task(tid) is None:
                return f"There is no task {tid}."
            if fields:
                self.store.update_task(tid, **fields)
            if due:                                   # snooze or move: it reminds again at the new time
                todo_mod.Todo(self.store).set_due(tid, None if due == "none" else due)
                return f"Task {tid} updated" + (", no reminder time." if due == "none" else
                                                f", I'll remind them {todo_mod.say_when(due)}.")
            return f"Task {tid} updated."
        status = inp.get("status") or None
        rows = self.store.list_tasks(status) if status else [
            t for t in self.store.list_tasks() if t.get("status") != "done"]
        if not rows:
            return "No tasks."
        return "\n".join(f"{t['id']}. [{t.get('status')}] {t.get('title')}" for t in rows[:30])

    def _open_mode(self) -> str:
        """The hands' input mode for opening: drive (the app comes forward, the user watches Nova work), background
        (opens without taking focus), dry_run (only says what it would open) or guide (never opens)."""
        try:
            handswire.wire(self)                    # the hands settings, so the mode is the current one
        except Exception:
            pass
        return str(getattr(self.fast, "mode", "drive") or "drive")

    def _open_app(self, app: str):
        """open_app through opener (Freefall OpenTarget): installed apps by name or translated name, never a path
        or a program. Drive brings it forward and checks it is in front; Background opens it without focus."""
        if not app:
            return "open_app needs an app name."
        mode = self._open_mode()
        if mode == "guide":
            return "Refused: guide mode never acts. Tell the user which app to open."
        res = opener.open_target(app, activate=(mode == "drive"), dry_run=(mode == "dry_run"), apps_only=True)
        if not res.get("ok"):
            why = {"open_not_found": "no app has that name on this Mac", "open_timeout": "it did not open within 5 s"
                   }.get(str(res.get("error")), str(res.get("error") or "it did not open"))
            return f"Could not open {app}: {why}. Use the exact app name, or spotlight to find it."
        shown = res.get("name") or app
        if res.get("dry_run"):
            return f"Dry run: would open {shown}."
        if mode != "drive":
            return f"Opened {shown} in the background (input mode {mode}); it was not brought forward."
        pid = res.get("pid")
        t_end = time.monotonic() + 8.0              # a cold start (Excel, Word) takes seconds to come forward
        while time.monotonic() < t_end:             # Freefall _app_check: the opened app must be in front
            if not pid or apps.front_app().get("pid") == pid:
                break
            time.sleep(0.05)
        if pid and apps.front_app().get("pid") != pid:
            self.fast.front(pid)
            time.sleep(0.15)
        front = (computer.front_window() or {}).get("app", "")
        if pid:
            in_front = apps.front_app().get("pid") == pid and apps.is_active(pid)
        else:
            in_front = front.lower() in (shown.lower(), app.lower().removesuffix(".app"))
        if in_front and pid and not apps.has_window(pid):
            self.fast.last_pid, self.fast.last_app, self.fast.last_mode = pid, shown, "ax"
            return (f"{shown} is in front but has no window open. Press cmd+n for a new window, then look at "
                    f"{shown} before typing.")
        if not in_front:
            return (f"{shown} is starting but not in front yet ({front or 'another app'} is). Do not open it again: "
                    f"wait a second, then see {shown}.")
        time.sleep(0.1)
        note = ""
        if str((computer.front_window() or {}).get("title") or "") == "Open":
            note = (" It shows its Open window (a file browser). For a new document press cmd+n (a theme or template "
                    "picker may follow: press return for the selected one); to open a file, pick it there.")
        return f"Opened {shown}; it is in front.{note}\n" + self.fast.see(shown)

    def _open_link(self, url: str):
        """A link the safety check accepted: web links and mail drafts through opener, app links (System
        Settings panes, slack:, zoommtg: ...) with the same open, both without focus outside Drive."""
        mode = self._open_mode()
        if mode == "guide":
            return "Refused: guide mode never acts. Tell the user where to go."
        scheme = url.split(":", 1)[0].lower()
        kind = "draft" if scheme == "mailto" else "url"
        if mode == "dry_run":
            return f"Dry run: would open {url}."
        if scheme in ("http", "https", "mailto"):
            res = opener.open_target(url, activate=(mode == "drive"))
            err = None if res.get("ok") else str(res.get("error") or "open_failed")
        else:
            err = opener.perform({"kind": kind, "url": url}, activate=(mode == "drive"))
        if err:
            return f"Could not open {url}: {err}."
        what = "a mail draft (nothing is sent)" if kind == "draft" else url
        return f"Opened {what}" + ("." if mode == "drive" else " in the background.")

    # -------------------------------------------------------- tools
    def _front_app_elsewhere(self, index) -> str:
        """look was pointed at a monitor the front app is not on: say where it is, so the model does not
        decide the app is gone (Haiku looked at the laptop screen while Chrome was on the big monitor)."""
        try:
            app = self.front_app_name()
            for w in displays_mod.screen_layout().get("windows") or []:
                if w and w[0] == app:
                    k = (w[2] or {}).get("index")
                    if k and k != index:
                        return (f" {app} is not on this monitor: it is on monitor {k}. "
                                f"Call look with display {k} (or leave display out) to see it.")
                    return ""
        except Exception:
            pass
        return ""

    def _after_position_act(self, inp, out):
        """A click or drag by screen position changes what only a picture shows, and the screen may
        answer a moment later. Return (note, screenshot) taken after that, so the next step is decided on the
        screen as it is now, never on the old one."""
        if not isinstance(out, str) or out.startswith(("Nothing ran", "Refused", "Stopped", "Needs")):
            return None
        if getattr(self.fast, "web_only", False):
            return None
        try:
            steps, _ = actgrammar.normalize(inp.get("steps") or [])
            if not any(isinstance(s, dict) and "x" in s and s.get("do") in ("click", "double", "double_click", "right_click",
                                                                          "drag", "tap") for s in steps):
                return None
            time.sleep(0.8)                      # let the page draw the result and the other side move
            d = self.computer.display
            w, h = self.computer.size
            img = image_block(self.computer.screenshot())
            return (f"\nThe screen after those steps (monitor {d['index']}, {w}x{h} pixels; this replaces your "
                    f"last look):" + handswire.after_look(self), img)
        except Exception:
            return None

    def _run_tool(self, name, inp):        # run_tool (novakit/hands/screen_run.py) wraps this with the screen-task checks
        try:
            w = getattr(self, "wiring", None)
            no = w.refuses(name, inp) if w else None        # guide mode never acts, whatever the model writes
            if no:
                return no
            if name == "draw":
                return w.drawer.run(inp.get("lines") or [], turn=self.user_turns,
                                    in_app=bool(inp.get("in_app"))) if w else "Drawing is not available."
            if name == "show_answer":
                return w.drawer.answer(str(inp.get("text") or ""), str(inp.get("at") or ""), turn=self.user_turns,
                                       guide=w.guide_active()) if w else "Drawing is not available."
            if name == "see":
                out = self.fast.see(str(inp.get("app") or ""), str(inp.get("find") or ""))
                if not inp.get("find"):
                    self.last_view = out
                return out + self.on_other_monitors(str(inp.get("app") or "")) if isinstance(out, str) else out
            if name == "guide":
                return self.run_guide(inp)
            if name == "act":
                out = self.run_act(inp)
                imgs, self.fast.extra_images = list(self.fast.extra_images or []), []
                shot = self._after_position_act(inp, out)
                if shot:
                    if isinstance(out, str):
                        out = out + shot[0]
                    imgs.append(shot[1])
                return [{"type": "text", "text": out}, *imgs] if imgs and isinstance(out, str) else out
            if name in ("hover", "inspect", "copy_region"):
                return handswire.run_tool(self, name, inp)
            if name == "schedule":
                return self.run_schedule_tool(inp)
            if name == "spotlight":
                q = str(inp.get("query") or "")
                if inp.get("open"):
                    if not self.turn_from_user:
                        return f"Refused: this turn did not come from {user_profile.name()}. Ask them first."
                    top = (spotlight.find(q) or [None])[0]
                    why = safety.opening.open_path_ok(top["path"], top.get("kind", "")) if top and safety.ok else (
                        None if top else "")
                    if why is None and top and not safety.ok:
                        why = "the safety check could not load"
                    if why:
                        return f"Not opened: {why}.\n" + spotlight.run(q, False)
                return spotlight.run(q, bool(inp.get("open")))
            if name == "recent_activity":
                a = getattr(self, "activity", None)
                return a.recent(max(1, min(int(inp.get("minutes") or 30), 240)), 40) if a else "Not available."
            if name == "fix_hearing":
                if inp.get("remove"):
                    return self.hearing.remove(str(inp.get("heard") or ""))
                return self.hearing.add(str(inp.get("heard") or ""), str(inp.get("meant") or ""))
            if name == "look":
                n = int(inp.get("display") or 0)
                if n:
                    self.computer.target(n)
                d = self.computer.display
                w, h = self.computer.size
                shot = image_block(self.computer.screenshot())
                out = [{"type": "text", "text": f"Monitor {d['index']} ({w}x{h} pixels)." + handswire.after_look(self)
                        + self._front_app_elsewhere(d.get("index"))}, shot]
                for other, jpeg in ([] if n else self.other_monitors()):
                    out += [{"type": "text", "text": f"Monitor {other}, to see only: to act there, look with display {other} first."},
                            image_block(jpeg)]
                return out
            if name == "take_screenshot":
                d = int(inp.get("display") or 0) or self.computer.display["index"]
                return pictures.take(str(inp.get("app") or "").strip(), d)
            if name == "open_app":
                return self._open_app(str(inp.get("name", "")).strip())
            if name == "open_url":
                if not self.turn_from_user:
                    return f"Refused: this turn did not come from {user_profile.name()}. Ask them first."
                if not safety.ok:
                    return "Not opened: the safety check could not load."
                # Bare domains get https://; http, https, mailto and app links (x-apple.systempreferences:,
                # slack:, zoommtg: ...) keep their scheme; files, scripts and passwords in links are refused.
                url, why = safety.opening.open_link(str(inp.get("url", "")))
                if why:
                    return f"Not opened: {why}."
                return self._open_link(url)
            if name in ("open_url", "send_draft", "draft_email") or (
                    name == "browser" and inp.get("action") == "open"):
                if not self.turn_from_user:
                    return f"Refused: this turn did not come from {user_profile.name()}. Ask them first."
            if name in mail_tools.NAMES:
                return mail_tools.run(self, name, inp)
            if name == "agents":
                return agents_bridge.run_tool(self, inp) if agents_bridge else "Not available."
            if name == "skill_packs":
                return packs_mod.run_tool(self, inp)
            if name == "think_hard":
                return think_mod.think_hard(self, inp)
            if name == "meeting":
                return meeting_mod.run_tool(getattr(self, "meetings", None), inp)
            if name == "ask_agent":
                return delegate_tool.run_tool(self, inp, front=computer.front_window) if delegate_tool else (
                    "No coding agent can be asked right now. Do it another way: web search, or on screen.")
            if name == "agent_action":
                return delegate_tool.run_action_tool(self, inp) if delegate_tool else (
                    "Claude Code cannot be asked right now. Do it another way, or on screen.")
            if name == "memory_page":
                return wiki_mod.run_tool(self.wiki, inp)
            if name in MEMORY_TOOL_NAMES:
                out = run_memory_tool(name, inp, self.memory, self.skills, self.store, getattr(self, "session_id", None))
                if name == "forget" and str(out).startswith("Forgotten") and hasattr(self, "_sys_lock"):
                    with self._sys_lock:       # what was forgotten leaves the prompt now, not at the next conversation
                        self._system_cache = self._system_late = None
                        self._system_gen += 1
                return out
            if name == "update_settings":
                if not self.turn_from_user and touches_safety(inp.get("changes")):
                    return f"Refused: safety settings change only when {user_profile.name()} asks, in their own words."
                out = run_settings_tool(name, inp, self.settings)
                if self.nova and self.nova.proactive:
                    self.nova.proactive.poke()
                if getattr(self, "wiring", None):
                    self.wiring.settings_changed()          # drawing.* and companion.* reach the companion now
                return out
            if name == "tasks":
                return self.run_tasks_tool(inp)
            if name == "timer":
                return self.run_timer_tool(inp)
            if name == "morning_brief":
                if not (self.nova and self.nova.proactive and self.nova.proactive.has_connector()):
                    return f"Nothing is connected to you that a brief could be made of. {mailcal.ON_SCREEN}"
                n = self.nova.proactive.run_brief_now(deliver=False)
                if not n:
                    return "Could not prepare the brief."
                return f"Say this brief, in your own voice: {n.get('spoken')}"
            if name == "check_now":
                if not (self.nova and self.nova.proactive and self.nova.proactive.has_connector()):
                    return f"Nothing is connected to you that could be checked. {mailcal.ON_SCREEN}"
                r = self.nova.proactive.run_check_now(deliver=False)
                items = [f"{x.get('title')}: {x.get('body')}" for x in (r.get("notices") or [])]
                bad = "; ".join(f"{k}: {v}" for k, v in (r.get("not_read") or {}).items())
                more = self.nova.proactive.look_now()
                return (f"Checked {r.get('new_items', 0)} new items. " + (" | ".join(items) if items else
                        f"Nothing in what could be read needs {user_profile.name()} right now. {r.get('reason') or ''}")
                        + (f" COULD NOT BE READ: {bad}. Say so, never that it is empty or clear. {mailcal.ON_SCREEN}" if bad else "")
                        + (f" Now also reading {', '.join(more)}: that takes about a minute and is told by itself when it "
                           "is there. Say so in a few words." if more else ""))
            if name == "browser":
                out = chrome(inp.get("action", ""), inp.get("query", ""), inp.get("url", ""))
                if inp.get("action") in ("switch_tab", "open", "back", "forward", "reload") and not out.startswith(("Could", "No ")):
                    time.sleep(0.25 if inp.get("action") == "switch_tab" else 0.8)
                    return out + "\n" + self.fast.see()
                return out
            if name == "show_window":
                return self.nova.open_window(inp.get("section") or "thread") if self.nova else "Not available."
            if name == "go_to_sleep":
                try:
                    self.sleep_minutes = min(max(0.0, float(inp.get("minutes") or 0)), 24 * 60.0)
                except (TypeError, ValueError):
                    self.sleep_minutes = 0.0
                self.sleep_requested = True
                self.sleep_reminders = bool(inp.get("reminders"))
                return (f"You sleep now{f', for {self.sleep_minutes:g} minutes' if self.sleep_minutes else ''}. When words of theirs reach you "
                        "again, you are awake.")
            if name == "listening":
                return self.run_listening_tool(inp)
            if name == "voice_id":
                return self.nova.voice_tool(str(inp.get("do") or "")) if self.nova else "Not available."
            if name == "get_to_know":
                return first_talk.brief(self.nova.first_facts(), began=False) if self.nova else "Not available."
            if name == "mac":
                return self.run_mac_tool(inp)
            if name == "go_ahead":
                if not self.turn_from_user:
                    return f"Refused: only {user_profile.name()} can say to go ahead, in their own words."
                self.give_go_ahead(inp.get("job"))
                return "Go ahead given: nothing in this job waits for a yes now (passwords still do). Carry on with it."
            if name == "shell":
                return self.run_shell_tool(inp)
            if name == "point":
                return pointer_mod.run_point_tool(self, inp, user_profile.name())
            if name in ("web_search", "google_search", "search"):
                # The provider's own search is off or not there (a setting, a provider without one, a used-up
                # search quota): the model sometimes calls it anyway. Say so plainly instead of "unknown tool".
                return NO_SEARCH
            return f"Unknown tool {name}."
        except Exception as e:
            return f"Error: {e}"
