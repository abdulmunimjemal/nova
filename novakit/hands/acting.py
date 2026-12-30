"""BrainHandsMixin: the brain's hands. act steps, the pointer lane, guide mode, recordings, blocks of
computer actions, and the screen and where-now tools."""

import json
import threading
import time
from novakit.brain.decide import decide as decide_mod
from novakit.agent import policy
from novakit.hands import act_result
from novakit.hands import reflex
from novakit.hands import computer
from novakit.hands import displays
from novakit.hands import pointer as pointer_mod  # the pointer lane: a grounding model clicks a described target
from novakit.safety import loaded as safety
from novakit.hands import axread
from novakit.hands import axtable
from novakit.hands import webpage
from novakit.core.log import log
from novakit.hands.displays import screenshot_jpeg
from novakit.core import user as user_profile
from novakit.hands import actgrammar
from novakit.hands import actgrammar_space as AGS
from novakit.hands import wire as handswire


def step_line(st: dict) -> str:
    """One recorded step in words, for the fast model's judgment of what keeping it would keep."""
    target = (st.get("target") or {}).get("label") or st.get("path") or ""
    what = "a secret field" if st.get("secret") else repr(st["text"]) if "text" in st else ""
    return " ".join(x for x in (str(st.get("do") or ""), repr(target) if target else "", what) if x)


class BrainHandsMixin:
    """Brain: act steps, pointer, guide mode, recordings, computer actions, the screen tools."""

    def _pointer_lane(self, description):
        """FastHands' pointer_lane hook: where the grounding model (novakit/hands/pointer.py) sees `description`, as a global
        point (gx, gy), or None. None at once while pointer.grounder is off (the default). It only looks: the
        click that follows is an act step and passes the safety gate like any other."""
        try:
            p = pointer_mod.from_settings(self.settings.get())
        except Exception as e:
            log(f"  (pointer lane not usable: {type(e).__name__})")
            return None
        if p is None:
            return None
        frames = pointer_mod.ScreenFrames(self.computer.screenshot, getattr(p, "images", None))
        pt = None
        if hasattr(p, "locate"):                    # one vision model: one click line on a fresh frame
            frame = frames.newest()
            pt = p.locate(str(description), frame) if frame is not None else None
        else:                                       # a dexter server: take its first press, send nothing
            seen = []

            def dispatch(line):
                try:
                    act = pointer_mod.line_to_action(line)
                except ValueError:
                    return False
                if act and act[0] != "scroll" and act[1].get("coordinate"):
                    seen.append(tuple(act[1]["coordinate"]))
                    return False                    # stop the lane here: the act step does the click
                return True
            p.point(str(description), frames=frames, dispatch=dispatch, stop_after_press=True)
            pt = seen[0] if seen else None
        if not pt:
            return None
        g = self.computer.to_global([pt[0], pt[1]])
        return float(g.x), float(g.y)

    def _describe_ids(self, ids):
        """What act step targets really are, read from the app or page (never the model's word)."""
        out = {}
        web = [i for i in ids if str(i).startswith("w")]
        if web:
            for i, d in (webpage.web_describe(web) or {}).items():
                d = dict(d)
                if d.get("description") and not d.get("dialog"):
                    d["dialog"], d["description"] = d["description"], ""     # web dialog text arrives there
                out[i] = d
        for i in ids:
            if i and not str(i).startswith("w"):
                got = axtable.lookup(str(i))
                if got:
                    out[i] = axread.describe(got[0])
        return out

    def run_act(self, inp):
        inp = AGS.with_then(inp)
        no = self.wiring.refuses("act", inp) if getattr(self, "wiring", None) else None
        if no:
            return act_result.note("refused", no)       # guide mode never acts
        handswire.wire(self)                      # hands settings, kill switch, look image (novakit/hands/wire.py)
        raw = inp.get("steps") if isinstance(inp.get("steps"), list) else []
        lined = [st for st in raw if isinstance(st, dict) and str(st.get("do") or "") == "draw"
                 and st.get("lines") and not st.get("strokes")]
        if lined:                                 # the draw tool's lines written inside act: they used to vanish
            return _draw_lines_in_act(getattr(self, "wiring", None), self.user_turns, raw, lined)
        steps, bad = actgrammar.normalize(inp.get("steps") or [])   # lenient verbs, fields and plain lines
        if bad:
            return act_result.note("not_run", "Nothing ran: " + "; ".join(bad) + ". Fix those steps and send the batch again.")
        if not steps:
            return act_result.note("not_run", "steps must be a list of step objects or command lines.")
        for st in steps:
            st.pop("approved", None)              # only a spoken yes approves, never the model
        keys = [safety.approvals.step_key(st) if safety.ok else "" for st in steps]
        yes = self._take_yes([k for k in keys if k])
        if yes:
            steps[keys.index(yes)]["approved"] = True      # that one step, once
        cut = ""
        if safety.ok:
            steps, cut = safety.drawing.limit_strokes(steps)
            asked = _signing_asked(steps, lambda ids: self._describe_ids(ids), lambda key, why: self._ask_yes(key, why))
            if asked:
                return asked
        self.overlay.state("acting")
        if self.guide is not None:
            self.guide.stop()
        try:
            if self.rec is not None and self.last_view:
                for st in steps:
                    if isinstance(st, dict):
                        try:
                            self.rec.step(str(inp.get("app") or ""), None, self.last_view, st)
                        except Exception:
                            self.rec = None
                            break
            out = self.fast.act(steps, app=str(inp.get("app") or ""))
            repeats = getattr(self, "_repeats", None) or reflex.Repeats()
            self._repeats = repeats
            said = repeats.note(steps, not out.failed)      # call after call on one quick click: react exists
            if said:
                out = out.with_line(said)
            if cut:
                out = out.with_cut(cut)
            if out.status == "stopped":
                self.drop_approval("the task stopped")
            if out.view is not None:
                self.last_view = out.view
            if out.failed:
                self.rec_failed = True
            return out
        except computer.NeedsApproval as e:
            return _needs_yes(e, steps, lambda key, why: self._ask_yes(key, why))
        except computer.ActionError as e:
            return act_result.note("failed", str(e))

    def run_guide(self, inp):
        a = str(inp.get("action") or "start")
        if a == "stop":
            return self.guide.stop().get("result") if self.guide else "No guide is running."
        if a == "status":
            return json.dumps(self.guide.status()) if self.guide else "No guide is running."
        w = getattr(self, "wiring", None)
        if a == "zoom":                            # only a look: it does not start guide mode
            return w.zoom(inp) if w else "Drawing is not available."
        if a == "show":
            return self._guiding(w.show(inp) if w else "Drawing is not available.")
        if self.guide is None:
            return "Guide mode is not available."
        steps = inp.get("steps") or []
        if isinstance(steps, str):
            try:
                steps = json.loads(steps)
            except ValueError:
                return "steps must be a list."
        done_say = str(inp["done_say"]) if "done_say" in inp else "That's it."
        return self._guiding(self.guide.start(steps, done_say, quiet=bool(inp.get("quiet"))))

    def _guiding(self, out: str) -> str:
        """Something is shown: the rest of this request only shows (guide.refuses). A show that failed leaves acting free."""
        if not str(out).startswith(("Error", "Nothing", "Drawing is not", "Refused")):
            self.guide_turn = self.user_turns
        return out

    def end_guide(self) -> None:
        """A new request (or a stop) ends guide mode, and a guide still walking them through steps."""
        self.guide_turn = None
        guide = getattr(self, "guide", None)
        status = getattr(guide, "status", None)
        if status is not None and status().get("running"):
            guide.stop()

    def _last_reply_text(self) -> str:
        """The text of the model's last reply in this conversation (empty when there is none)."""
        for m in reversed(getattr(self, "history", None) or []):
            if not isinstance(m, dict) or m.get("role") != "assistant":
                continue
            c = m.get("content")
            if isinstance(c, str):
                return c
            return " ".join(str(b.get("text") or "") for b in c or [] if isinstance(b, dict) and b.get("type") == "text")
        return ""

    def start_recording(self, request):
        self.rec_failed = False
        self.moves = []                           # (tool, input, the view before it) of this request
        try:
            self.rec = self.recipes.recorder(request)
        except Exception:
            self.rec = None

    def finish_recording(self, ok):
        """Keep the steps as a recipe when the task worked and can be replayed. The fast model judges that after the
        reply, on its own thread, so nobody waits for it; without its word nothing is kept. Returns the thread."""
        rec, self.rec = self.rec, None
        if rec is None or not rec.steps or not ok or self.rec_failed:
            return None
        text = (f"Task: {rec.request}\nSteps: " + "; ".join(map(step_line, rec.steps))[:800]
                + f"\nThe assistant's closing reply: {self._last_reply_text()[:800]}")
        view = self.last_view or None

        def learn():
            got = decide_mod.ask(self.decider, [decide_mod.question("one_action"), decide_mod.question("gives_up"), decide_mod.question("keeps_secret"),
                                                decide_mod.question("lasting_task")], text=text, log=log)
            p = {a.name: a.probability for a in got or []}
            if any(p.get(k) is None for k in ("one_action", "gives_up", "keeps_secret", "lasting_task")):
                return          # without the model's word nothing is kept
            if p["one_action"] < 0.5 or p["gives_up"] >= 0.5:
                return          # an answer, a long task or a failed try: replaying its clicks would only say "Done."
            if p["keeps_secret"] >= 0.5:
                return          # a routine that would keep a secret of theirs: never kept, whatever the words
            lasting = p["lasting_task"] >= 0.5    # sends, pays or deletes: the commit is left to them
            try:
                if rec.finish(True, final_view=view, lasting=lasting):
                    log("  (learned this task: next time it replays instantly)")
            except Exception:
                pass
        t = threading.Thread(target=learn, daemon=True, name="nova-learn")
        t.start()
        return t

    def run_block(self, b, state: dict, interrupt):
        """Run one computer action now (called while the model is still streaming the rest)."""
        if b.id in state["done"]:
            return
        inp = b.input if isinstance(b.input, dict) else {}
        res = {"type": "tool_result", "tool_use_id": b.id, "toolset_name": "computer"}
        state["done"][b.id] = res
        if state["failed"] or interrupt.is_set():
            res.update(is_error=True, content="Not executed: an earlier computer action in this turn failed."
                       if state["failed"] else f"Not executed: {user_profile.name()} interrupted.")
            state["failed"] = True
            return
        log(f"  [do] {b.name} {json.dumps(inp)[:100]}")
        state["last"] = b.name
        try:
            if not policy.POLICY.allows_effect("read" if b.name in policy.COMPUTER_READS else "act", self.turn):
                raise computer.ActionError(policy.refusal())
            key = safety.approvals.action_key(b.name, inp) if safety.ok else ""
            # A clear spoken yes to exactly this action covers its ask, once; blocks still hold.
            self._yes_once = bool(key and self._take_yes([key]))
            try:
                out = self.computer.run(b.name, inp, ctx_fn=lambda: self.action_context(b.name, inp))
            finally:
                self._yes_once = False
            res["content"] = out if isinstance(out, list) else [{"type": "text", "text": out}]
        except computer.NeedsApproval as e:
            if safety.ok:
                self._ask_yes(safety.approvals.action_key(b.name, inp), str(e))
            res.update(is_error=True, content=f"Needs a spoken yes from {user_profile.name()}: {e}. Ask out loud in one "
                                              "short question. A clear yes in their next words, within a minute, "
                                              "approves this one action once: then repeat exactly this action. "
                                              "Anything else, silence or a stop means no.")
            state["failed"] = True
        except Exception as e:
            res.update(is_error=True, content=str(e) or type(e).__name__)
            state["failed"] = True

    @staticmethod
    def new_batch():
        return {"done": {}, "failed": False, "last": None}

    def run_computer(self, blocks, interrupt, state=None) -> list:
        """Results for a batch, in order; runs any block the stream did not already run."""
        state = state or self.new_batch()
        for b in blocks:
            self.run_block(b, state, interrupt)
        results = [state["done"][b.id] for b in blocks]
        # Fresh screenshot after a batch that changed something, saving the model a round trip.
        if results and not state["failed"] and blocks[-1].name not in ("screenshot", "zoom", "cursor_position"):
            time.sleep(0.3)
            try:
                last = results[-1]
                content = last["content"] if isinstance(last["content"], list) else [{"type": "text", "text": last["content"]}]
                last["content"] = content + self.where_now()
            except Exception:
                pass
        return results

    def where_now(self, always_shot=True) -> list:
        """Follow the front window to its monitor and describe it, plus a screenshot of that monitor."""
        fw = computer.front_window()
        note = ""
        if fw.get("display_id") and fw["display_id"] != self.computer.display["id"]:
            self.computer.target_display_id(fw["display_id"])
            w, h = self.computer.size
            note = (f" The front window is on monitor {self.computer.display['index']}, so the computer tools now act "
                    f"there ({w}x{h} screenshot pixels); use coordinates from this new screenshot.")
        text = f"Front app: {fw.get('app', '?')}" + (f", window {fw['title']!r}" if fw.get("title") else "") + "." + note
        out = [{"type": "text", "text": text}]
        if always_shot:
            out.append(displays.image_block(self.computer.screenshot()))
        return out

    def screen(self, display_index=None) -> bytes | None:
        """A fresh look, in the computer tools' pixel space (the monitor they act on)."""
        try:
            if display_index:
                self.computer.target(display_index)
            return self.computer.screenshot()
        except Exception:
            pass
        jpeg = screenshot_jpeg(display_index=display_index)
        if jpeg:
            return jpeg
        return screenshot_jpeg()


def _draw_lines_in_act(w, user_turns, raw: list, lined: list):
    """The draw tool's lines written inside act: drawn when they are all there is, else explained."""
    if len(lined) == len(raw) and w is not None and getattr(w, "drawer", None) is not None:
        lines = [str(x) for st in lined for x in (st.get("lines") if isinstance(st.get("lines"), list)
                                                  else [st.get("lines")])]
        return act_result.note("drawn", str(w.drawer.run(lines, turn=user_turns, in_app=True)))
    return act_result.note("not_run", "Nothing ran: a draw step in act takes id and strokes: [[[x,y],[x,y],...], ...] with points as "
            "fractions of that element (0,0 top-left, 1,1 bottom-right), for example {do: draw, id: w3, "
            "strokes: [[[0.05,0.05],[0.95,0.95]], [[0.95,0.05],[0.05,0.95]]]}. Lines like 'stroke x y x y' "
            "go to the draw tool with in_app true. Send the batch again.")


def _signing_asked(steps: list, describe_ids, ask_yes):
    """A draw or drag that would sign for the person always asks (even with confirmations off): the note to
    return, or None when no step does."""
    draws = [st for st in steps if isinstance(st, dict) and str(st.get("do") or "") in ("draw", "drag")
             and not st.get("approved")]
    if draws:
        try:
            found = describe_ids([str(st.get("id") or "") for st in draws] +
                                       [str(st.get("to") or "") for st in draws if st.get("to")])
        except Exception:
            found = {}
        for st in draws:
            el = found.get(str(st.get("to") or "")) if st.get("to") else found.get(str(st.get("id") or ""))
            why = safety.drawing.signature_step(st, el)
            if why:                       # signing always asks, even with confirmations off
                ask_yes(safety.approvals.step_key(st), why)
                return act_result.note("needs_yes", f"Needs a spoken yes from {user_profile.name()}: {why}. Nothing ran. "
                                       "Ask whether they want you to sign for them; only after a clear yes, call "
                                       "act again with the same steps.")
    return None


def _needs_yes(e, steps: list, ask_yes):
    """A step that needs a spoken yes: ask for it and tell the model how to go on."""
    step = getattr(e, "step", None)
    i = safety.approvals.match_step(steps, step) if safety.ok else None
    if i is not None:
        step = steps[i]                   # the step as the model wrote it: the same step again matches
    key = safety.approvals.step_key(step) if safety.ok and i is not None else ""
    if not key:
        return act_result.note("needs_yes", f"Needs a spoken yes from {user_profile.name()}: {e}. That step cannot "
                               "be approved as it is; do it another way or ask them to do it.")
    ask_yes(key, str(e))
    shown = json.dumps({k: v for k, v in step.items() if k != "approved"}, ensure_ascii=False)[:300]
    return act_result.note("needs_yes", f"Needs a spoken yes from {user_profile.name()}: {e}. The steps before it in "
                           f"this call already ran; this one did not: {shown}. Ask in one short question. A clear "
                           "yes in their next words, within a minute, approves this one step once: then call act "
                           "again starting with exactly that step. Anything else, silence or a stop means no.")
