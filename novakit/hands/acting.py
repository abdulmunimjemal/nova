"""BrainHandsMixin: the brain's hands. act steps, the pointer lane, guide mode, recordings, blocks of
computer actions, and the screen and where-now tools."""

import json
import re
import threading
import time
from novakit.brain.decide import decide as decide_mod
from novakit.hands import computer
from novakit.hands import pointer as pointer_mod  # the pointer lane: a grounding model clicks a described target
from novakit.safety import loaded as safety
from novakit.hands import axread
from novakit.hands import axtable
from novakit.hands import webpage
from novakit.core.log import log
from novakit.hands.displays import screenshot_jpeg
from novakit.core import user as user_profile
from novakit.hands import actgrammar
from novakit.hands import wire as handswire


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
        inp = actgrammar.with_then(inp)
        if not self.turn_from_user:
            return f"Refused: this turn did not come from {user_profile.name()}."
        no = self.wiring.refuses("act", inp) if getattr(self, "wiring", None) else None
        if no:
            return no                                   # guide mode never acts
        handswire.wire(self)                      # hands settings, kill switch, look image (novakit/hands/wire.py)
        for st in (inp.get("steps") if isinstance(inp.get("steps"), list) else []):
            if isinstance(st, dict):
                st.pop("approved", None)          # only a spoken yes approves, never the model
        raw = inp.get("steps") if isinstance(inp.get("steps"), list) else []
        lined = [st for st in raw if isinstance(st, dict) and str(st.get("do") or "") == "draw"
                 and st.get("lines") and not st.get("strokes")]
        if lined:                                 # the draw tool's lines written inside act: they used to vanish
            w = getattr(self, "wiring", None)
            if len(lined) == len(raw) and w is not None and getattr(w, "drawer", None) is not None:
                lines = [str(x) for st in lined for x in (st.get("lines") if isinstance(st.get("lines"), list)
                                                          else [st.get("lines")])]
                return w.drawer.run(lines, turn=self.user_turns, in_app=True)
            return ("Nothing ran: a draw step in act takes id and strokes: [[[x,y],[x,y],...], ...] with points as "
                    "fractions of that element (0,0 top-left, 1,1 bottom-right), for example {do: draw, id: w3, "
                    "strokes: [[[0.05,0.05],[0.95,0.95]], [[0.95,0.05],[0.05,0.95]]]}. Lines like 'stroke x y x y' "
                    "go to the draw tool with in_app true. Send the batch again.")
        steps, bad = actgrammar.normalize(inp.get("steps") or [])   # lenient verbs, fields and plain lines
        if bad:
            return "Nothing ran: " + "; ".join(bad) + ". Fix those steps and send the batch again."
        if not steps:
            return "steps must be a list of step objects or command lines."
        for st in steps:
            if isinstance(st, dict):
                st.pop("approved", None)          # only a spoken yes approves, never the model
        keys = [safety.approvals.step_key(st) if safety.ok and isinstance(st, dict) else "" for st in steps]
        yes = self._take_yes([k for k in keys if k])
        if yes:
            steps[keys.index(yes)]["approved"] = True      # that one step, once
        cut = ""
        if safety.ok:
            steps, cut = safety.drawing.limit_strokes(steps)
            draws = [st for st in steps if isinstance(st, dict) and str(st.get("do") or "") in ("draw", "drag")
                     and not st.get("approved")]
            if draws:
                try:
                    found = self._describe_ids([str(st.get("id") or "") for st in draws] +
                                               [str(st.get("to") or "") for st in draws if st.get("to")])
                except Exception:
                    found = {}
                for st in draws:
                    el = found.get(str(st.get("to") or "")) if st.get("to") else found.get(str(st.get("id") or ""))
                    why = safety.drawing.signature_step(st, el)
                    if why:                       # signing always asks, even with confirmations off
                        self._ask_yes(safety.approvals.step_key(st), why)
                        return (f"Needs a spoken yes from {user_profile.name()}: {why}. Nothing ran. Ask whether they want you to "
                                f"sign for them; only after a clear yes, call act again with the same steps.")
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
            if cut and isinstance(out, str):
                out = out.replace("\n\nNow:\n", f"; {cut}\n\nNow:\n", 1) if "\n\nNow:\n" in out else f"{out}\n{cut}"
            if isinstance(out, str) and out.startswith("Stopped"):
                self.drop_approval("the task stopped")
            if isinstance(out, str) and "\n\nNow:\n" in out:
                self.last_view = out.split("\n\nNow:\n", 1)[1]
            if isinstance(out, str) and (out.startswith("Stopped") or re.search(
                    r"could not|CHECK FAILED|instead of what I typed|refused", out.split("Now:")[0], re.I)):
                self.rec_failed = True
            return out
        except computer.NeedsApproval as e:
            step = getattr(e, "step", None)
            i = safety.approvals.match_step(steps, step) if safety.ok else None
            if i is not None:
                step = steps[i]                   # the step as the model wrote it: the same step again matches
            key = safety.approvals.step_key(step) if safety.ok and i is not None else ""
            if not key:
                return (f"Needs a spoken yes from {user_profile.name()}: {e}. That step cannot be approved as it is; do it "
                        "another way or ask them to do it.")
            self._ask_yes(key, str(e))
            shown = json.dumps({k: v for k, v in step.items() if k != "approved"}, ensure_ascii=False)[:300]
            return (f"Needs a spoken yes from {user_profile.name()}: {e}. The steps before it in this call already ran; this one "
                    f"did not: {shown}. Ask in one short question. A clear yes in their next words, within a minute, "
                    "approves this one step once: then call act again starting with exactly that step. Anything "
                    "else, silence or a stop means no.")
        except computer.ActionError as e:
            return str(e)

    def run_guide(self, inp):
        a = str(inp.get("action") or "start")
        if a == "stop":
            return self.guide.stop().get("result") if self.guide else "No guide is running."
        if a == "status":
            return json.dumps(self.guide.status()) if self.guide else "No guide is running."
        self.guide_turn = self.user_turns          # the rest of this request only shows (guide.refuses)
        w = getattr(self, "wiring", None)
        if a in ("show", "zoom"):
            return (w.show(inp) if a == "show" else w.zoom(inp)) if w else "Drawing is not available."
        if self.guide is None:
            return "Guide mode is not available."
        steps = inp.get("steps") or []
        if isinstance(steps, str):
            try:
                steps = json.loads(steps)
            except ValueError:
                return "steps must be a list."
        return self.guide.start(steps, str(inp.get("done_say") or "That's it."))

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
        text = f"Task: {rec.request}\nThe assistant's closing reply: {self._last_reply_text()[:800]}"
        view = self.last_view or None

        def learn():
            got = decide_mod.ask(self.decider, [decide_mod.one_action(), decide_mod.gives_up()], text=text, log=log)
            p = {a.name: a.probability for a in got or []}
            if p.get("one_action") is None or p["one_action"] < 0.5 or p.get("gives_up") is None or p["gives_up"] >= 0.5:
                return          # an answer, a long task or a failed try: replaying its clicks would only say "Done."
            try:
                if rec.finish(True, final_view=view):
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
            if b.name not in ("screenshot", "zoom", "cursor_position", "wait") and not self.turn_from_user:
                raise computer.ActionError(f"Refused: this turn did not come from {user_profile.name()}.")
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
            out.append(computer._image_block(self.computer.screenshot()))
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
