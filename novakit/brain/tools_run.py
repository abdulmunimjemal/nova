"""Running the tools that do the work themselves: timers, listening, shell, documents, the Mac, schedules and tasks."""
import subprocess
import time
from datetime import datetime
from novakit.assistant import todo as todo_mod
from novakit.app import instant
from novakit.hands import shell as shell_mod
from novakit.hands import docs as docs_mod
from novakit.agent import policy
from novakit.core.log import log
from novakit.safety import redact
from novakit.voice.listen import listen_mode
from novakit.safety import loaded as safety
from novakit.core import user as user_profile


TASK_NOTE_CHARS = 300      # one progress line on a task
TASK_NOTES_KEPT = 30       # the newest lines of a task's details and notes are kept


class ToolsRun:
    """Running the tools that do the work themselves: timers, listening, shell, documents, the Mac, schedules and tasks."""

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
                v = self._safety("shell", step, {"task": self.task_words(), "from_user": True,
                                                   "cwd": str(inp.get("folder") or "")})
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

    def run_document_tool(self, inp):
        """A document read or written directly (novakit/hands/docs.py). A write goes through the same safety check and
        spoken yes as a step on the screen: outside the home folder, or into a file they did not name, it asks."""
        if str(inp.get("do") or "") == "read" or not safety.ok:
            return docs_mod.run(inp)
        mode = self._open_mode()
        if mode == "guide":
            return "Refused: guide mode never acts. Tell the user what you would change instead."
        if mode == "dry_run":
            return f"Dry run: would {inp.get('do')} {inp.get('path')}"
        step = {"do": str(inp.get("do") or ""), "path": str(inp.get("path") or "")}
        key = safety.approvals.action_key("document", step)
        self._yes_once = bool(self._take_yes([key]))
        try:
            v = self._safety("document", step, {"task": self.task_words(), "from_user": True})
        finally:
            self._yes_once = False
        if v.get("verdict") == "block":
            return f"Refused: {v.get('reason') or 'blocked by the safety rules'}."
        if v.get("verdict") == "ask":
            self._ask_yes(key, v.get("reason") or "it changes a file")
            return (f"Needs a spoken yes from {user_profile.name()}: {v.get('reason')}. Ask out loud in one short question "
                    "that names the file. A clear yes in their next words, within a minute, approves this one change: then "
                    "make exactly the same call again. Anything else, silence or a stop means no.")
        log(f"  [document] {step['do']} {step['path']}")
        return docs_mod.run(inp)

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
        if policy.refused(self, "schedule", inp):
            return policy.refused(self, "schedule", inp)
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
        if action in ("note", "show"):
            tid = int(inp.get("id") or 0)
            t = self.store.get_task(tid) if tid else None
            if t is None:
                return f"There is no task {tid}."
            if action == "show":
                return (f"{t['id']}. [{t.get('status')}] {t.get('title')}"
                        + (f", reminder {todo_mod.say_when(todo_mod.to_dt(t.get('due_at')))}" if t.get("due_at") else "")
                        + (f"\n{t['details']}" if t.get("details") else "\nNo notes yet."))
            line = " ".join(str(inp.get("note") or "").split())[:TASK_NOTE_CHARS]
            if not line:
                return "A note needs its text."
            lines = [x for x in str(t.get("details") or "").splitlines() if x.strip()]
            lines = (lines + [f"{datetime.now():%Y-%m-%d %H:%M}: {line}"])[-TASK_NOTES_KEPT:]
            self.store.update_task(tid, details="\n".join(lines))
            return f"Noted on task {tid}."
        status = inp.get("status") or None
        rows = self.store.list_tasks(status) if status else [
            t for t in self.store.list_tasks() if t.get("status") != "done"]
        if not rows:
            return "No tasks."
        return "\n".join(f"{t['id']}. [{t.get('status')}] {t.get('title')}" for t in rows[:30])
