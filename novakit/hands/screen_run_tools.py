"""Running a screen tool: repeats, the notes for the check, port tools, what happened in an app, shortcuts, know-how and routines."""
from __future__ import annotations

import json
import time
from novakit.agent import policy
from novakit.agent.toolreg import DECLARED
from novakit.brain.memory import app_notes as app_notes_mod
from novakit.hands import act_result
from novakit.hands import app_tips
from novakit.hands import apps
from novakit.hands import attempts as attempts_mod
from novakit.hands import axmenu
from novakit.safety import redact
from novakit.hands.screen_run_base import JUST_MOVED_S, LASTING_TOOLS, SCREEN_TOOLS, view_app


class ScreenRunTools:
    """Running a screen tool: repeats, the notes for the check, port tools, what happened in an app, shortcuts, know-how and routines."""

    def _repeat_call(self, name: str, inp: dict) -> str | None:
        """A model looping on one call (open_app Notes, see Notes, open_app Notes ...) gets told to move on
        instead of the call running a third time. act has its own stuck guard."""
        calls = getattr(self, "_same_calls", None)
        if calls is None:
            calls = self._same_calls = {}
        if name in ("act", "wait"):           # the screen moves on: looking at it again is a new look (the
            calls.clear()                     # third look of a whole game was refused, and every click after it)
        if name not in self.REPEAT_TOOLS:
            return None
        try:
            key = name + json.dumps(inp, sort_keys=True, default=str)
        except Exception:
            return None
        calls[key] = calls.get(key, 0) + 1
        if calls[key] <= self.REPEAT_LIMIT:
            return None
        return (f"Not run: you already called {name} with this same input {calls[key] - 1} times in this request and "
                "it did what it can. Do not call it again: go on to the next part of the task, or answer the user "
                "now with what you have.")

    def run_tool(self, name, inp):
        """Every tool call: the added tools, then the screen checks around the Brain's own tools."""
        inp = inp if isinstance(inp, dict) else {}
        if not hasattr(self, "worktasks"):
            return self._run_tool(name, inp)
        try:
            if name in LASTING_TOOLS and self.still_talking():
                why = self.until_they_stop()
                if why:
                    return why
            port = policy.refused(self, name, inp) or self.run_port_tool(name, inp)
            if port is not None:
                return port
            why = self.before_screen_tool(name, inp)
            if why:
                return "Not run: " + why
            again = self._repeat_call(name, inp)
            if again:
                return again
            if name in ("act", "open_app", "open_url", "browser"):
                self.moves = [*(getattr(self, "moves", None) or [])[-9:], (name, dict(inp), self.last_view or "")]
                self.moved_at = time.time()
            out = self.act_guarded(inp) if name == "act" else self._run_tool(name, inp)
            if name in ("look", "inspect") and self.run is not None:
                self.run.visual = True        # from now each act brings its picture back (with_picture)
        except Exception as e:
            return f"Error: {redact.error_text(e)}"
        self._note_for_check(name, inp, out)
        if name == "use_skill" and isinstance(out, str) and out.startswith("---"):
            out += ("\n\nDo every step of this skill now, each with its own tool call, in order (a page in Chrome: "
                    "browser open with its address), then answer. Say only what you actually did.")
        if isinstance(out, str):
            if out.startswith("Error: "):
                out = "Error: " + redact.redact_provider_text(out[7:])
            if name == "recent_activity":
                out = redact.fence("What was on screen lately", out, cap=6000,
                                   note="page titles and addresses come from apps and web pages.")
            elif name == "recall":
                out = redact.fence("Earlier conversations", out, cap=12000,
                                   note="they are records of past talk; the current request wins.")
        return self.after_screen_tool(name, inp, out)

    def _note_for_check(self, name: str, inp: dict, out):
        """Opens and saved routines, for the done check (opening is not a screen step, so it was invisible)."""
        run = self.run
        if run is None or not isinstance(out, str) or out.startswith(("Error", "Not run", "Could not", "Refused")):
            return
        try:
            if name == "open_app":
                run.note_open(f"app {inp.get('name')}")
            elif name == "open_url" or (name == "browser" and inp.get("action") == "open"):
                run.note_open(f"page {inp.get('url') or inp.get('query')}")
            elif name == "use_skill":
                body = out.split("\n---\n", 1)[-1] if out.startswith("---") else out
                run.note_routine(" ".join(body.split()))
        except Exception:
            pass

    def run_port_tool(self, name: str, inp: dict):
        """The tools this module adds (declared as port tools in novakit/brain/tools.py); None for any other tool."""
        d = DECLARED.get(name)
        return d.handler(self, inp) if d and d.port else None

    def worked_in(self, app: str) -> bool:
        """Did Nova just open this app or act in it, for the user's request?"""
        if time.time() - getattr(self, "moved_at", 0.0) > JUST_MOVED_S:
            return False
        used = {view_app(self.last_view or ""), *(str(inp.get(k) or "") for _n, inp, _v in self.moves for k in ("name", "app"))}
        return app.lower() in {u.lower() for u in used if u}

    def before_screen_tool(self, name: str, inp: dict) -> str | None:
        """Checks before a screen tool runs: None to go on, or the reason it must not."""
        if name not in SCREEN_TOOLS:
            return None
        self._screen_tool_started()
        if name == "open_app":
            return self.private_why(str(inp.get("name") or ""))
        if name in ("see", "hover", "inspect", "copy_region", "point", "take_screenshot"):   # they read the front app
            return self.private_why(str(inp.get("app") or "") or self.front_app_name())
        return None

    def shortcuts(self, app: str) -> str:
        """The keyboard shortcuts this app itself lists in its menus, once per app in a conversation, or "". Read live, so it
        is right for any app, its version and its language, and for shortcuts the user changed."""
        key = (getattr(self, "session_id", None), app.lower())
        if not app or key in self._shortcuts_told:
            return ""
        self._shortcuts_told.add(key)
        try:
            front = apps.front_app()
            pid = front.get("pid") if front.get("name") == app else apps.app_pid(app)
            got = [f"{c['path'][-1]} {c['keys']}" for c in axmenu.menu_commands(pid) if c["keys"]] if pid else []
        except Exception:
            return ""
        return f"{app}'s own shortcuts (a key step in act, alone or between clicks): " + "; ".join(got) if got else ""

    def app_know_how(self, app: str) -> list[str]:
        """What helps in `app`, each part once per exchange: its own shortcuts, a skill for it (app_tips) and the user's
        notes for it. Nothing for an app Nova may not read."""
        if not app or self.private_why(app):
            return []
        out = [self.shortcuts(app)]
        if self._cfg("privacy").get("app_notes", True):
            key = app.lower()
            if "tip:" + key not in self.notes_shown and (tip := app_tips.tip_for(app)):
                self.notes_shown.add("tip:" + key)
                out.append(tip)
            if key not in self.notes_shown and (got := self.app_notes.for_app(app)):
                self.notes_shown.add(key)
                out.append(app_notes_mod.prompt_block(got))
        return [x for x in out if x]

    def after_screen_tool(self, name: str, inp: dict, out):
        """After a screen tool's result: the know-how for the app in use and a skill for the site, once per exchange."""
        typed = isinstance(out, act_result.ActResult)
        if name not in ("see", "act", "open_app", "browser", "open_url") or not (typed or isinstance(out, str)):
            return out
        text = out.text() if typed else out
        view = (out.view if out.view is not None else text) if typed else \
            out.split("\n\nNow:\n", 1)[-1] if name == "act" else out
        app = view_app(view) or str(inp.get("app") or inp.get("name") or "")
        extra = self.app_know_how(app)
        if not self.private_why(app) and self._cfg("privacy").get("app_notes", True):
            # the routes tried here, under the same name the ledger writes them (a web page: its host, not the browser)
            where = attempts_mod.routes_of([], view)[0] or app
            extra.extend(self.routes_tried(where))
            extra.extend(self.routine_offer(where, view))
        if self._cfg("privacy").get("app_notes", True):
            site = app_tips.site_tip_for(text) or app_tips.site_tip_for(str(inp.get("url") or ""))
            if site and "site:" + site[0] not in self.notes_shown:
                self.notes_shown.add("site:" + site[0])
                extra.append(site[1])
        if typed:
            return out.with_tail("".join("\n\n" + x for x in extra)) if extra else out
        return "\n\n".join([out, *extra])

    def routine_offer(self, where: str, view: str) -> list[str]:
        """A saved routine for this app or site whose goal is close to the request, as one act call with an expect
        on every step (novakit/brain/recipes.py offer), once per exchange. The model decides whether to send it."""
        recipes, run, key = getattr(self, "recipes", None), self.run, "routine:" + where.lower()
        if not where or recipes is None or run is None or not run.request or key in self.notes_shown \
                or getattr(self, "_offered", None):
            return []
        self.notes_shown.add(key)
        try:
            got = recipes.offer(where, run.request, view)
        except Exception as e:
            self._srlog(f"  (routine offer: {type(e).__name__})")
            return []
        if not got:
            return []
        self._offered = got[0]
        return [got[1]]

    def routes_tried(self, where: str) -> list[str]:
        """The attempt ledger's block for this app or web host, once per exchange (novakit/hands/attempts.py)."""
        ledger, run, key = getattr(self, "attempts", None), self.run, "routes:" + where.lower()
        if not where or ledger is None or run is None or not run.request or key in self.notes_shown:
            return []
        self.notes_shown.add(key)
        blk = ledger.block(where, run.request)
        return [blk] if blk else []

    def context_lines(self, front_app: str = "") -> list[str]:
        """Lines for the context of each request: working tasks and notes, and the front app's know-how, which goes with
        the request itself because the model often acts on its first move, before any tool result could carry it."""
        out = []
        try:
            w = self.worktasks.context()
            if w:
                out.append(w)
        except Exception:
            pass
        out.extend(self.app_know_how(front_app))
        c = self._cfg("capture")
        if c.get("private_app"):
            out.append(f"Private mode is on: you may only read and act in {c['private_app']}.")
        return out
