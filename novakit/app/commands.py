"""CommandsMixin: the steps done at once on this Mac, the road a request takes, and what the user scheduled."""

import re
import threading
import time
from datetime import datetime
from novakit.core import telemetry
from novakit.core import user as user_profile
from novakit.speech.gate import Say, SayKind
from novakit.core.types import Origin, Turn
from novakit.assistant import proactive
from novakit.hands import act_result
from novakit.hands import appnames
from novakit.hands import computer
from novakit.hands.displays import image_block, smaller_jpeg
from novakit.app import instant
from novakit.safety import gate as safety_gate
from novakit.hands import opener                # installed apps by name or translated name ("Rechner"), never a path
from novakit.core.log import log
from novakit.brain import providers
from novakit.brain.providers import runtime_errors
from novakit.hands import wire as handswire
from novakit.hands import app_tips
from novakit.hands import apps
from novakit.hands import ax
from novakit.hands import axmenu
from novakit.hands import axtable
from novakit.brain.decide import direct, handover
from novakit.brain.decide import local as local_mod
from novakit.brain.decide import road as road_mod
from novakit.brain.decide import router as router_mod


def look_words(picks: list[str], n: int = 2) -> list[str]:
    """The first n picks, without one that is part of another ("Bear" in "Little Bear")."""
    out: list[str] = []
    for g in picks:
        if len(out) >= n:
            break
        low = g.lower().replace('"', "")
        if not any(low in o.lower() or o.lower() in low for o in out):
            out.append(g.replace('"', ""))
    return out


GLANCE_W = 1024            # the picture plain conversation gets now and then: about half the tokens of a full one, so
                           # about 0.1 s less before the first word (a picture cost about 0.2 s, 21 Dec 2026); words about
                           # the screen get it whole
PAST_WAIT_S = 0.15         # the most the request waits for the local answer (asked while they talked, it is usually in)
# What act's first line says when a step broke off (fasthands): the quick action did not do what was asked.
_CLOSE_KEYS = re.compile(r"^cmd\+(?:shift\+)?(?:w|q)$", re.I)


def _closes(steps) -> bool:
    return any(isinstance(s, dict) and s.get("do") == "key" and _CLOSE_KEYS.match(str(s.get("keys") or "").strip())
               for s in steps or [])


def _question_up(app: str, wait_s: float = 0.35, elements=None) -> bool:
    """A sheet or dialog is open in the front app (looked for once, after a short wait for it to appear)."""
    time.sleep(wait_s)
    try:
        els = (elements or axtable.elements)(max_items=40, focused_window_only=True)
    except Exception:
        return False
    return any(e.get("layer") in ("sheet", "dialog") for e in els)


def spoken_name(what: str) -> str:
    """A control as a person says it: "On the screen: Button '\u200eMy notes (You)'" -> "My notes (You)". Never the
    role, the quotes or invisible format marks."""
    m = re.search(r"""(['"])(.*)\1""", what.split(": ", 1)[-1])
    return appnames.plain(m.group(2) if m else what.split(": ", 1)[-1])

class CommandsMixin:
    """Nova: quick steps and scheduled requests."""

    _road: tuple | None = None          # (the words, the question asked about them)
    _step: tuple | None = None          # ((the words, the app in front), the same for the one step)
    screen_shown_at: float = 0.0        # when a picture of the screen last went with a request

    def free_for_work(self, wakes: bool = False) -> bool:
        """Nobody is in a call or dictating, the Mac is in use or at least awake, and Nova was not told to be quiet or to
        sleep (wakes: the user said this one may wake it)."""
        return not self.outbox.quiet_for(Say("", SayKind.SCHEDULE, asked=True, wakes=wakes)) and proactive.screen_is_on()

    def on_schedule(self, item, at, words, kind):
        """Something the user scheduled is due. Runs on the main loop, so never in the middle of a task."""
        now = self.schedules.get(item["id"])
        deferred = item.get("deferred")
        if deferred and not (now and now.get("deferred")):
            return                                         # removed or changed while it waited: it never runs
        if now and now.get("paused") or kind == "again" and not (now and now.get("waiting")):
            if deferred:
                self.schedules.settle(item["id"])
            return                                         # changed or done while it waited
        if deferred:
            item = now
            if self.schedules.too_late(item):
                return self._too_late(item, at)
        log(f"  [schedule {item['id']}] {kind}: {item['title']}")
        if kind == "due" and item.get("do"):
            return self._do_scheduled(item, at)
        text = words or item["title"]
        if kind == "again":
            text = f"Still open: {text}" if not text.endswith("?") else text
        self.outbox.offer(Say(text, SayKind.SCHEDULE, asked=kind == "due", wakes=bool(item.get("wakes")),
                              title=item["title"], context=f"schedule {item['id']}, {item['title']}: {text}"))

    def _do_scheduled(self, item, at):
        """Carry out a scheduled request, as a turn of its own. What they said when they set it up counts as their word for
        it, as with any request: the safety gate judges each step against that."""
        if not self.free_for_work(wakes=bool(item.get("wakes"))):
            item = self.schedules.defer(item, at)
            if all(i["id"] != item["id"] for i, *_ in self._later):
                self._later.append((item, at, "", "due"))
            return
        if item.get("deferred"):
            self.schedules.settle(item["id"])            # before it runs: a restart midway does not run it twice
        self.brain.drop_approval("a scheduled request starts")
        self.brain.turn = Turn(Origin.SCHEDULED)      # their words from when they set it up
        self.brain.note_user_turn(item.get("asked") or item["do"])
        late = (datetime.now() - at).total_seconds() / 60
        self.overlay.state("thinking")
        self.own_turn([*self.context_block(False),
                       {"type": "text", "text": f"[scheduled] Schedule {item['id']}, \"{item['title']}\", due {at:%H:%M}"
                        + (f", {late:.0f} minutes ago" if late >= 5 else "") + user_profile.fill(
                            f". {{User}} asked for this earlier: \"{item.get('asked') or item['do']}\" Do it now, without asking "
                            "whether to: ") + item["do"]}])

    def _too_late(self, item, at):
        self.schedules.settle(item["id"])
        log(f"  [schedule {item['id']}] not done: it could not run for too long after {at:%H:%M}")
        line = f"Not done: {item['title']}, due {at:%H:%M}. I could not run it in time."
        self.outbox.show(Say(line, SayKind.SCHEDULE, title=item["title"], context=f"schedule {item['id']}: {line}"))

    def on_catch_up(self, p):
        """While you were away (novakit/assistant/catchup.py): one grouped line about what came due while the Mac
        slept or Nova was off, and every item in the model's context, so the user decides what happens to each."""
        self.outbox.offer(self._catch_up_say(p))

    def show_catch_up(self, p):
        """Quiet hours: Nova's own missed items are shown, not spoken; they wait for the end of quiet hours or the
        user's next words."""
        say = self._catch_up_say(p)
        if say.text:
            self.outbox.show(say)

    @staticmethod
    def _catch_up_say(p) -> Say:
        return Say(p.get("spoken") or "", SayKind.CATCH_UP, asked=bool(p.get("asked")), context=p.get("context") or "")

    def instant_yes(self, yes: bool):
        """The step waiting for a yes, when these words are a clear yes to it within a minute. Any other words drop it:
        it does not run."""
        ap = self.brain.approvals
        p = ap.pending if ap is not None else None
        if not p or not str(p["key"]).startswith("instant:"):
            return None
        got = ap.answer([p["key"]], p["turn"] + 1, yes, time.time())
        if not got:
            ap.drop()
            return None
        return p["payload"]

    def run_instant(self, inst, query, approved=False, heard=False) -> bool:
        """Do it now, with no model call. Returns False to let the model handle it. Instant commands pass the
        safety gate like any action: a blocked one is refused, one that asks waits for a spoken yes
        (approved=True runs it after that yes). heard: the words are logged and archived already."""
        kind, arg, desc = inst
        t0 = time.perf_counter()
        try:
            scripted = providers.is_scripted((self.brain.settings.get().get("provider") or {}).get("name"))
        except Exception:
            scripted = False
        if scripted:
            # The Demo model never acts (Freefall forces a dry run): instant commands only say what they would do.
            self._say_only(query, f"Demo model: I would have {desc}, but nothing moved. Pick a real model in Settings "
                                  "to act.", False)
            return True
        handswire.wire(self.brain)                # kill switch and hands settings, also before any act
        mode = getattr(getattr(self.brain, "fast", None), "mode", "")
        wiring = getattr(self.brain, "wiring", None)
        if mode == "guide" or wiring is not None and wiring.refuses("act", {}):
            return False                          # guide mode never acts: the model shows it
        if mode == "dry_run":
            self._say_only(query, f"Dry run: I would have {desc}, but nothing moved.", heard)
            return True
        c = self.brain.computer
        reply = None
        gated = None if approved else self.brain.gate_instant((kind, arg, desc), query)
        if gated:
            reply, kind = gated, "gated"          # nothing runs: Nova says why, or asks for the yes
            self._gated = True
        self.brain._yes_once = bool(approved)
        try:
            if kind == "gated":
                pass
            elif kind == "scroll":
                c.scroll_front(arg[0], arg[1])
            elif kind == "scroll_page":
                c.scroll_front_pages(arg)
            elif kind == "key":
                c.key(arg)
            elif kind == "open_app":
                r = opener.open_target(arg, activate=True, apps_only=True)
                if not r.get("ok"):
                    return False             # not an app name: the model handles it
                threading.Thread(target=lambda: ax.enable_web_ax(apps.front_app().get("pid") or 0),
                                 daemon=True).start()
            elif kind == "quit_app":
                if not instant.quit_app(arg):
                    return False
            elif kind == "hide_app":
                if not instant.hide_app(arg):
                    return False
            elif kind == "media":
                instant.media_key(arg)
            else:
                return False
        except computer.NeedsApproval as e:
            reply, kind = self.brain.ask_instant((kind, arg, desc), str(e)), "gated"
            self._gated = True
        except Exception as e:
            log(f"  (instant {desc} failed: {e}); handing it to the model")
            return False
        finally:
            self.brain._yes_once = False
        log(("  (" if heard else f"you: {query}   (") + f"instant: {desc} in {(time.perf_counter() - t0) * 1000:.0f} ms)")
        if not heard:
            self.brain.archive("user", query)
        if reply:
            self.overlay.state("speaking")
            self._say(reply)
            self.brain.archive("nova", reply)
        self._remember_instant(query, reply or f"(Done instantly: {desc}.)")
        self.last_active = time.time()
        self.awake_until = time.time() + self.follow_up_s()
        self.listener.show_level = True
        self.overlay.state("listening")
        return True

    def _say_only(self, query: str, reply: str, heard: bool):
        """An instant command that only says what it would do (the Demo model, a dry run)."""
        log(f"you: {query}   (instant, not done)")
        if not heard:
            self.brain.archive("user", query)
        self._say(reply)
        self.brain.archive("nova", reply)
        self.last_active = time.time()
        self.awake_until = time.time() + self.follow_up_s()

    def quiet_for(self, minutes: float | None):
        """Say nothing and answer nothing without the name, the talk key or the command box, for so long (None: until told;
        0: no longer)."""
        self.quiet_until = float("inf") if minutes is None else time.time() + max(0.0, float(minutes)) * 60
        log(f"  (quiet {'until told' if minutes is None else f'for {minutes:g} min' if minutes else 'no longer'})")

    def ask_road(self, text: str):
        """Ask how hard these words are (novakit/brain/decide/road.py), on its own thread: early, when the sentence seems
        over, and again when it is heard, unless the words are the same."""
        cfg = road_mod.config(self.brain.settings)
        key = " ".join(re.findall(r"\w+", (text or "").lower()))
        if cfg["mode"] == "off" or not key:
            self._road = None
        elif self._road is None or self._road[0] != key:
            ask = None
            try:
                d = road_mod.DECIDERS[cfg["by"]](self)
                ask = d.ask_road(text, self.brain.front_app_name()) if d is not None else None
            except Exception as e:                   # whoever judges never stands in the way of the request
                log(f"  (no road: {type(e).__name__}; the usual model takes it)")
            self._road = (key, ask)
        return self._road[1] if self._road else None

    def recall_ahead(self, query: str) -> str:
        """What is known that bears on these words goes with the request (the recall pack, no model call, a few ms), so
        the model answers from it without a lookup of its own first. The local model's answer for these words (asked
        with the road) adds which of them name the thing, and whether they refer to something from before; then lines
        from past conversations come too. Asked again only when the words changed (partial, then final). "" when
        nothing bears on them."""
        try:
            key = " ".join(query.split())
            memo = getattr(self, "_recall_memo", None)
            if memo and memo[0] == key:
                return memo[1]
            ask = self.ask_road(query)
            got = (ask.wait(PAST_WAIT_S) if ask is not None else None) or {}
            p = got.get("past")
            cut = float(((self.brain.settings.get().get("decider") or {}).get("past_cut", 0.5)))
            past = p is not None and p >= cut and cut < 1
            out = self.brain.recall_context(query, look=look_words(got.get("look") or []), past=past)
            self._recall_memo = (key, out)
            return out
        except Exception as e:                       # it never stands in the way of the request
            log(f"  (no recall ahead: {type(e).__name__})")
            return ""

    def screen_ahead(self, query: str, chatting: bool) -> list[dict]:
        """A picture of the screen goes with the request when the local model says the words are about what is on it
        (decider.see_cut, asked in the same pass as the road), or, in plain conversation, when the model has not been
        shown the screen for chat.screen_every_s seconds, so it knows what they are looking at. Through the capture rules
        (private mode, hidden apps); [] when neither, or when capture is not allowed."""
        try:
            s = self.brain.settings.get()
            ask = self.ask_road(query)
            got = ask.wait(PAST_WAIT_S) if ask is not None else None
            p = (got or {}).get("see")
            cut = float((s.get("decider") or {}).get("see_cut", 0.5))
            about = p is not None and p >= cut and cut < 1
            every = float((s.get("chat") or {}).get("screen_every_s", 30))
            since = time.time() - self.screen_shown_at
            if not (about or chatting and every > 0 and since >= every):
                return []
            self.brain.target_attention()           # the monitor they are on, not the front window's
            jpeg = self.brain.computer.screenshot()
            if not about:
                jpeg = smaller_jpeg(jpeg, GLANCE_W)
            self.screen_shown_at = time.time()
            log(f"  (screen sent: {f'about it, p={p:.2f}' if about else f'not seen for {min(since, 3600):.0f} s'})")
            note = ("these words seem to be about it." if about else
                    "so you know what they are looking at; bring it up only if it matters to what they say.")
            return [{"type": "text", "text": user_profile.fill("[The screen in front of {User} right now, ") + note + "]"},
                    image_block(jpeg)]
        except Exception:
            return []

    def ask_step(self, text: str):
        """Ask the model on this Mac for the one step that does all of these words (novakit/brain/decide/direct.py): early, when
        the sentence seems over, and again when it is heard, unless the words and the app in front are the same."""
        try:
            app = self.brain.front_app_name()
            pre = self._pre if self._seen() else {}
            key = (" ".join(re.findall(r"\w+", (text or "").lower())), app, bool(pre))
            if self._step is None or self._step[0] != key:
                learned = [r for r in self.brain.recipes.all() if not r["slots"] and not r.get("fails")]
                self._step = (key, self.decider.ask_step(text, app, pre.get("view") or "", pre.get("commands") or (), learned,
                                                         self._asked_line()))
            return self._step[1]
        except Exception as e:                       # it never stands in the way of the model
            log(f"  (no quick step: {type(e).__name__})")
            return None

    def own_step(self, query: str):
        """("learned", recipe), another step of direct.options, or None: the bigger model takes the request."""
        try:
            return self._own_step(query)
        except Exception as e:                       # it never stands in the way of the model
            log(f"  (no quick step: {type(e).__name__})")
            return None

    def _own_step(self, query: str):
        if providers.is_scripted((self.brain.settings.get().get("provider") or {}).get("name")):
            return None                              # the Demo model never acts
        if self.decider.config()["steps"] != "live":
            return None
        if not self._seen():                         # typed, or said long after the last look
            self._look()
        ask = self.ask_step(query)
        got = ask.wait() if ask is not None else None
        self._picked = None
        if got and got["do"] and self.brain.front_app_name() != ask.app:
            self._look()
            ask = self.ask_step(query)               # another app came to the front meanwhile: decided again on what is there now
            got = ask.wait() if ask is not None else None
        self._step = None                            # the same words again are a new request
        if got:
            self._picked = got
            learned = round(got["over"] + direct.SURE - got["sure"], 1)
            log(f"  (one step: {got['what'] if got['do'] else 'no'}{', to show' if got.get('show', 0) >= direct.SHOW_P else ''}, sure {got['sure']}{f', learned {learned:+}' if learned else ''}, "
                f"{got['ms']} ms)")
        return got["do"] if got else None

    def do_step(self, do: tuple, query: str, beside: bool = False) -> bool:
        """Run what own_step picked. False: it did not work out and the model takes the request. beside: a task is running
        and stays the one that talks, so a step that needs a yes goes to it instead."""
        self._gated = False
        ok = self._run_step(do, query, beside)
        if not ok:
            outcome = "handed"
        elif self._gated:                    # it waits for their yes, or was refused
            outcome = "asked" if self.brain.approvals is not None and self.brain.approvals.pending else "refused"
        else:
            outcome = "shown" if do[0] == "show" else "done"
        telemetry.emit("nova_turn", outcome=outcome, path="guide" if do[0] == "show" else "local_step")
        return ok

    def _run_step(self, do: tuple, query: str, beside: bool) -> bool:
        kind, what = do
        if kind == "show":                  # beside a task, guide mode would disarm it: its model hears the words instead
            return not beside and self.show_control(what, query)
        if kind == "step":
            if beside and safety_gate.instant_actions(*what[:2]) and self.brain.gate_instant(what, query):
                self.brain.drop_approval("a task is running")
                return False
            ok = self.run_instant(what, query, heard=True)
            if ok and not self._gated:
                self._note_did(query, self._picked, own=True)
            return ok
        step = {"do": "click", "id": what} if kind == "click" else {"do": "menu_pick", "path": " > ".join(what)}
        t0 = time.perf_counter()
        try:
            out = self.brain.run_tool("act", {"steps": [step], "app": self.brain.front_app_name()})
        except Exception:
            out = None
        if not (isinstance(out, act_result.ActResult) and out.ok):
            log("  (the quick step did not finish; the model takes it)")
            if isinstance(out, act_result.ActResult) and out.status == "failed" and out.lead == act_result.DONE:
                self._learn(self._picked, good=False)    # tried, and it did not work: not stopped, not waiting for a yes
            return False
        said = out.body.split("\n", 1)[0]
        log(f"  (done on this Mac in {(time.perf_counter() - t0) * 1000:.0f} ms: {said[:114]})")
        self._remember_instant(query, f"(Done instantly: {said[:294]}.)")
        self._note_did(query, self._picked, own=True)
        self.last_active = time.time()
        self.awake_until = time.time() + self.follow_up_s()
        self.overlay.state("listening")
        return True

    def show_control(self, cid: str, query: str) -> bool:
        """Point at a control instead of using it (they asked where it is or how): guide mode draws it, says its name
        and waits for their click. Nothing is clicked. False: the model takes the request."""
        name = spoken_name(str((self._picked or {}).get("what") or ""))
        try:
            out = self.brain.run_guide({"action": "start", "done_say": "", "quiet": True,
                                        "steps": [{"id": cid, "say": name or "Here.", "label": name, "expect": "click"}]})
        except Exception:
            out = "Error"
        if str(out).startswith("Error"):
            log(f"  (could not show it: {str(out)[:120]}; the model takes it)")
            return False
        log(f"  (shown on the screen, not done: {name[:80]})")
        self._remember_instant(query, f"(Shown on the screen: {name[:200]}. Nothing was clicked.)")
        self.last_active = time.time()
        self.awake_until = time.time() + self.follow_up_s()
        return True

    # -------------------------------------------- learning what to do here and what to hand over (novakit/brain/decide/handover.py)
    _picked: dict | None = None          # what the model on this Mac had in mind for the last request, done or not
    _did: dict | None = None             # the last step done, until the next words tell how it went
    _gated = False                       # the last instant command waits for a yes, or was refused

    def _note_did(self, query: str, pick: dict | None, own: bool, what: str = "", recipe: str = ""):
        self._did = {"t": time.time(), "asked": query, "what": what or (pick or {}).get("what") or "", "pick": pick, "own": own,
                     "recipe": recipe}

    def _learn(self, pick: dict | None, good: bool, plain: bool = True):
        if not pick or pick["best"][0] == "learned" or not self.decider.config()["learn"]:
            return
        self.decider.handover.learn(pick["app"], pick["what"], pick["controls"], pick["over"], good, plain)

    def was_wrong(self, query: str) -> str:
        """Do these words say that the last step was not it? Then a line for the bigger model, which puts it right; else "".
        Either way the step counts as experience. Asked only just after a step."""
        did, self._did = self._did, None
        if not did or not did["what"]:
            return ""
        try:
            p = None
            if time.time() - did["t"] <= handover.LISTEN_S:
                ask = self.decider.ask_choice(handover.situation(did["asked"], did["what"], query), handover.QUESTIONS)
                got = ask.wait() if ask is not None else None
                p = handover.wrong(got) if got else None
            bad = p is not None and p >= handover.WRONG_P
            if bad and did["recipe"]:
                self.brain.recipes.was_wrong(did["recipe"])
            if did["own"]:
                if p is not None:
                    self._learn(did["pick"], good=not bad, plain=bad)
            elif not bad:                            # the bigger model did the step this one had in mind, and it was right
                self._learn(did["pick"], good=True)
            if not bad:
                return ""
            log(f"  (that was not it, p={p:.2f}: the bigger model puts it right{' and gets this step next time' if did['own'] else ''})")
            return (f'[For "{did["asked"]}" this was done: {did["what"]}. From their words now, that was not what they wanted. Put it '
                    "right: take it back if it is in the way, then do what they meant.]")
        except Exception as e:                       # learning never stands in the way of the request
            log(f"  (could not learn from the last step: {type(e).__name__})")
            return ""

    def note_model_step(self, query: str):
        """The bigger model finished a request: when its only step was the one this Mac's model had in mind, that is a lesson."""
        try:
            pick, moves = self._picked, list(getattr(self.brain, "moves", None) or [])
            if pick and not pick["do"] and pick["best"][0] != "learned" and \
                    handover.same_step(pick, moves, local_mod.short_line, local_mod.candidates):
                self._note_did(query, pick, own=False)
        except Exception as e:
            log(f"  (could not learn from this request: {type(e).__name__})")

    def near_commands(self) -> str:
        """The front app's own commands that fit the request, for the bigger model: one step each, whatever the screen looks like."""
        got = self._picked or {}
        if not got.get("near") or self.brain.private_why(got["app"]):
            return ""
        return (f"{got['app']}'s own commands nearest to this request, one step each (its keys, or menu_pick with the path): "
                + "; ".join(got["near"]))

    def _seen(self) -> bool:
        """The app in front has been read, not long ago (runtime._on_speech_start)."""
        return bool(self._pre and "commands" in self._pre and time.time() - self._pre["t"] < 40)

    def _look(self):
        self._pre = {"t": time.time(), "thread": None, "view": self._front_view(), "commands": self._menu_commands()}

    def _menu_commands(self) -> list[dict]:
        """What the menus of the app in front offer right now (axmenu.menu_commands), or nothing."""
        try:
            return axmenu.menu_commands(apps.front_app()["pid"])
        except Exception:
            return []

    def route_request(self, query: str, view: str) -> str | None:
        """A request already heard and archived that the decider calls quick goes to the quick router: "done" (it ran and
        was said), "think" (the smart model) or None (the model). Any doubt or failure: None."""
        try:
            return self._route_request(query, view)
        except Exception as e:                       # the router never stands in the way of the model
            log(f"  (router error: {type(e).__name__}; the model takes it)")
            return None

    def _route_request(self, query: str, view: str) -> str | None:
        try:
            cfg = self.brain.settings.get()
        except Exception:
            cfg = {}
        ask = self.ask_road(query)
        got = ask.wait() if ask is not None else None            # not in yet: the model has it already
        if got:
            log(f"  (road: {got['road']}, p={got['p']:.2f}, {got['ms']:.0f} ms)")
        if not got or got["road"] != "quick" or road_mod.config(self.brain.settings)["mode"] != "live" \
                or providers.is_scripted((cfg.get("provider") or {}).get("name")):
            return None
        why = runtime_errors.TRACKER.deferred(str(getattr(self.brain.keys, "vendor", "") or "anthropic"))
        if why is not None:      # the paid model is out of credit or offline: no call that would fail; the turn
            log(f"  (router skipped: {why.code})")      # goes on with the local steps and says the problem once
            return None
        app = self.brain.front_app_name()
        actions = app_tips.actions_for(app, view)
        if not (actions or view):                                # nothing to act on
            return None
        t0 = time.perf_counter()
        r = router_mod.Router(lambda: self.brain.keys.client, self.brain.fast_model_id, log=log,
                              vendor_fn=lambda: getattr(self.brain.keys, "vendor", "anthropic")
                              ).route(query, app, view, actions)
        log(f"  (router: {r['route']} in {r['ms']:.0f} ms)")
        if r["route"] == "think":
            return "think"
        if r["route"] != "act":
            return None
        try:
            out = self.brain.run_tool("act", {"steps": r["steps"], "app": app})
        except Exception:
            out = None
        if not (isinstance(out, act_result.ActResult) and out.ok):   # a step broke off: never say it is done
            log("  (router: the quick action did not finish; the model takes it)")
            return None
        out = out.text()
        if _closes(r["steps"]) and _question_up(app):
            # Closing or quitting raised a question (terminate the running program? save changes?): the window
            # is still there, so the model answers it rather than "Closed" being said.
            log("  (router: closing asked a question; the model takes it)")
            return None
        log(f"  (router: done in {(time.perf_counter() - t0) * 1000:.0f} ms: {out[6:120]})")
        reply = r["say"] if r["say"].endswith(".") else r["say"] + "."
        self.overlay.state("speaking")
        self._say(reply)
        self.brain.archive("nova", reply)
        self._remember_instant(query, f"{reply} ({out[:300]})")
        self.last_active = time.time()
        self.awake_until = time.time() + self.follow_up_s()
        self.overlay.state("listening")
        return "done"

    def _remember_instant(self, query, said):
        """Keep the model informed, append-only: what was asked and what was done."""
        h = self.brain.history
        if not h or h[-1]["role"] == "assistant":
            h.append({"role": "user", "content": [{"type": "text", "text": query}]})
            h.append({"role": "assistant", "content": [{"type": "text", "text": said}]})
