"""SafetyGlueMixin: how the brain uses the safety gate (novakit/safety): the spoken yes for one action, the
risk scorer, the context an action is judged in, and instant commands passing the gate."""

import json
import re
import threading
import time
from novakit.safety import loaded as safety
from novakit.safety import relaxed
from novakit.safety import judged
from novakit.safety import deleting
from novakit.brain import go_ahead
from novakit.brain.decide import decide as decide_mod
from novakit.core.log import log
from novakit import settings as settings_defaults
from novakit.hands import takeover
from novakit.hands import apps
from novakit.hands import axread
from novakit.hands import axtable
from novakit.hands import webpage
from novakit.assistant.activity import chrome_page
from novakit.brain.recipes import url_ctx


def page_of(app: str) -> tuple:
    """(host, title) of the page in front in this browser, or () when it cannot be told (a private window, another
    browser, a bench's headless page): Nova then asks as usual."""
    if app != webpage.CHROME or webpage.JS_RUNNER is not None:
        return ()
    try:
        url, title = chrome_page() or ("", "")
        return (url_ctx(url)["host"], title) if url else ()
    except Exception:
        return ()


SCREENS_KEPT = 8          # screens judged per request that are remembered (going back to one needs no new call)

class SafetyGlueMixin:
    """Brain: the safety gate's glue (spoken yes, risk scorer, action context)."""

    # -------------------------------------------------------- approvals: one spoken yes per action
    def note_user_turn(self, text, yes=False):
        """A real user utterance: counted, and kept with its meaning (a yes to Nova's question or not)."""
        end_guide = getattr(self, "end_guide", None)
        if end_guide is not None:
            end_guide()
        self.user_turns += 1
        self.said = (self.said + [(self.user_turns, str(text or ""), time.time(), bool(yes))])[-6:]
        if self.approvals is not None:
            self.approvals.note(self.user_turns, bool(yes))

    go_ahead_job = ""            # the job the user said to do in full without asking (novakit/brain/go_ahead.py)
    go_ahead_until = 0.0

    def give_go_ahead(self, job, now=None):
        """The user said to do this whole job without asking: nothing in it waits for a yes until a stop or IDLE_S."""
        self.go_ahead_job = str(job or "this job")[:120]
        self.go_ahead_until = (now if now is not None else time.time()) + go_ahead.IDLE_S
        log(f"  (go ahead for the whole job: {self.go_ahead_job})")

    def _go_ahead(self, v, name, inp, ctx, now=None):
        """An ask inside a job the user said to do in full runs, and keeps the go-ahead alive. Credentials still ask."""
        now = now if now is not None else time.time()
        if v.get("verdict") != "ask" or now >= self.go_ahead_until or relaxed.credential(v, name, inp, ctx) or v.get("deletes"):
            return v                       # credentials and deletes still ask: a delete needs their own yes (deleting.py)
        self.go_ahead_until = now + go_ahead.IDLE_S
        return {**v, "verdict": "allow", "reason": f"{v.get('reason', '')} (go ahead for: {self.go_ahead_job})"}

    def drop_approval(self, why=""):
        """A stop (or anything that ends the task) drops the action waiting for a yes: a yes after it sends nothing.
        It ends a go-ahead too."""
        if self.go_ahead_until:
            self.go_ahead_until = 0.0
            log(f"  (go ahead ended{': ' + why if why else ''})")
        if self.approvals is not None and self.approvals.pending:
            self.approvals.drop()
            log(f"  (dropped the action waiting for a yes{': ' + why if why else ''})")

    def end_waits(self, why=""):
        """A stop or a sleep they asked for: the yes, the go-ahead, the guide, the task paused for the user and the draft
        Nova just asked about all end."""
        self.drop_approval(why)
        end_guide = getattr(self, "end_guide", None)
        if end_guide is not None:
            end_guide()
        handoff = getattr(self, "handoff", None)
        if handoff is not None:
            if handoff.pending:
                log(f"  (no longer waiting for them: {why})")
                handoff.end(resume=False)
            handoff.resumed = None
        drafts = getattr(self, "pending_drafts", None) or {}
        for draft in [d for d, turn in drafts.items() if turn >= self.user_turns]:
            del drafts[draft]

    def task_words(self):
        """The user's words for the task: the last thing they said that is not just a yes."""
        return next((text for _, text, _t, yes in reversed(self.said) if not yes), "")

    def _take_yes(self, keys):
        """The pending key in `keys` the user's last utterance clearly said yes to, or None (it is used up)."""
        if self.approvals is None or not self.said or not self.turn.trusted:
            return None
        turn, _text, at, yes = self.said[-1]
        if turn != self.user_turns:
            return None
        return self.approvals.answer(keys, turn, yes, at)

    def _ask_yes(self, key, reason, payload=None):
        why, step = self._last_ask
        self._last_ask = ("", None)
        heard = (lambda yes: self._answered(step, yes)) if step and why == reason else None
        if self.approvals is not None:
            self.approvals.ask(key, reason, self.user_turns, payload, heard)

    # -------------------------------------------------------- a yes is remembered (novakit/safety/remembered.py)
    _last_ask = ("", None)      # the reason of the gate's last ask, and the kind of step it was about

    def _yeses(self):
        """The yeses kept beside the settings, or None when remembering is off."""
        return getattr(self.settings, "yeses", None) if self.safety_settings().get("remember_yes", True) else None

    def _answered(self, step, yes):
        """The user's own answer to a question the gate asked: a yes is kept, anything else forgets it."""
        yeses = self._yeses() if yes else getattr(self.settings, "yeses", None)
        try:
            if yes and yeses is not None:
                yeses.learn(step)
                log(f"  (remembered this yes: next time I {safety.remembered.say(step)} without asking)")
            elif yeses is not None and yeses.forget(step):
                log(f"  (forgot an earlier yes: I ask again before I {safety.remembered.say(step)})")
        except OSError as exc:
            log(f"  (could not save that answer: {type(exc).__name__})")

    def _said_yes_before(self, v, name, inp, ctx):
        """An ask the user already said yes to, for this kind of step, is allowed; any other verdict is unchanged. The careful
        level asks every time: that is what it was chosen for."""
        if v.get("verdict") != "ask" or relaxed.level(self.safety_settings()) == "careful" or not hasattr(self.settings, "yeses") or safety.remembered.for_another_program():
            return v
        if v.get("deletes"):
            return v                       # a yes from before never deletes again: each delete is asked (deleting.py)
        yeses = self._yeses()
        step = safety.remembered.step_for(name, inp, ctx, v, page_of)
        if step and yeses is not None and yeses.use(step):
            log(f"  [gate] not asking, they said yes before: {safety.remembered.say(step)}")
            return {**v, "verdict": "allow", "reason": f"{v.get('reason', '')} (they said yes to this before)"}
        self._last_ask = (v.get("reason") or "", step)
        return v

    def _done_so_far(self) -> str:
        """What this task already did: undoing its own slip is part of the task."""
        return "; ".join(getattr(getattr(self, "run", None), "confirmed", None) or [])[-600:]

    def _step_text(self, task, step, done) -> str:
        """A step as the quick model judges it: what they said before, what they asked, what is done, the step."""
        before = [text for _, text, _t, yes in self.said if not yes and text != task][-3:]
        return "\n".join([*(f"They said before: {t}" for t in before), f"They asked: {task}",
                          *([f"Done so far for it: {done}"] if done else []), f"The step: {step}"])

    def _asked_for(self, task, step) -> bool:
        """Is this risky step what they asked for? The quick model judges it from their words; unsure is no."""
        if getattr(self, "decider", None) is None:
            return False
        p = decide_mod.probability(self.decider, decide_mod.question("asked_for"), timeout_s=safety.gate.RISK_TIMEOUT_S, log=log,
                                   text=self._step_text(task, step, self._done_so_far()))
        log(f"  (did they ask for it? {'no answer' if p is None else f'{p:.2f}'})")
        return p is not None and p >= 0.5

    _VIEW_LINE = re.compile(r"^([a-z]{1,3}\d+) (.+)$", re.M)    # "w12 button 'Compose'": a control of a view, its id first

    def _look_ahead(self, view: str):
        """The relaxed level judges a screen's controls once, in the background, while the model reads it: which of
        them would commit something lasting when pressed. The same screen read again for the same request (the view
        after a step, then a fresh read of the same view) is not judged again: the same input, the same answer. A
        judgment that gave no answer is asked again. A press of any other control of that screen then needs no
        call of its own (_screen_settled). Only ever skips a call: no answer, or a control not on that screen, is
        judged step by step as before."""
        try:
            if getattr(self, "decider", None) is None or relaxed.level(self.safety_settings()) != "relaxed":
                return
            listed = view.split("\nPage text", 1)[0]
            lines = {m.group(1): m.group(2) for m in self._VIEW_LINE.finditer(listed)}
            if not lines:
                return
            task = self.task_words()
            seen = getattr(self, "_screens_judged", None)
            if seen is None:
                seen = self._screens_judged = {}
            same = seen.get((task, view))
            if same is not None and (not same["done"].is_set() or same["ids"] is not None):
                self._screen_judged = same      # this screen, for this request, is judged already (or now): once
                return
            box = {"view": view, "task": task, "lines": lines, "ids": None, "done": threading.Event(),
                   "t": time.perf_counter()}
            self._screen_judged = seen[(task, view)] = box
            while len(seen) > SCREENS_KEPT:
                seen.pop(next(iter(seen)))
        except Exception:
            return

        def work():
            try:
                got = decide_mod.ask(self.decider, [decide_mod.question("lasting_controls")], timeout_s=safety.gate.RISK_TIMEOUT_S,
                                     log=log, text=f"They asked: {task}\n\nThe screen:\n{view}")
                if got and got[0].items is not None:
                    box["ids"] = set(got[0].items)
                log(f"  (screen judged in {time.perf_counter() - box['t']:.2f}s: "
                    + ("no answer" if box["ids"] is None else f"{len(box['ids'])} of {len(lines)} controls commit"
                       + "".join(f"; {i} {lines.get(i, '')[:40]}" for i in sorted(box["ids"]))) + ")")
            finally:
                box["done"].set()

        threading.Thread(target=work, daemon=True, name="look-ahead").start()

    def _screen_settled(self, ctx) -> bool:
        """The step presses a control of the screen _look_ahead judged for this request, and that control commits
        nothing. Waits for that judgment a short while when it is still running."""
        box = getattr(self, "_screen_judged", None)
        target = ctx.get("target") or {}
        vid, title = str(target.get("view_id") or ""), " ".join(str(target.get("title") or "").split()).lower()
        if not box or not vid or not title or box["task"] != (ctx.get("task") or ""):
            return False
        line = " ".join(box["lines"].get(vid, "").split()).lower()
        if title[:24] not in line:
            log(f"  (screen judged: {vid} is not {title[:30]!r} there; judged by itself)")
            return False                        # not the control that line listed: the page changed since
        t0 = time.perf_counter()
        box["done"].wait(max(0.0, safety.gate.RISK_TIMEOUT_S - (t0 - box["t"])))
        if box["ids"] is None or vid in box["ids"]:
            return False
        log(f"  (screen judged: {vid} {title[:40]!r} commits nothing, waited {time.perf_counter() - t0:.2f}s)")
        return True

    def _judge_step(self, task, step) -> dict | None:
        """The relaxed level's judge (novakit/safety/judged.py): for one step, the probabilities that it has lasting
        consequences, that their request asked for it, and that it gives a credential. One call; the same step for
        the same request is judged once. None: no answer (the step asks)."""
        if getattr(self, "decider", None) is None:
            return None
        done = self._done_so_far()
        key = (task, done, step)
        memo = getattr(self, "_judged", None)
        if memo is None or memo.get("task") != task:
            memo = self._judged = {"task": task}
        if key in memo:
            return memo[key]
        t0 = time.perf_counter()
        got = decide_mod.ask(self.decider, [decide_mod.question("consequential"), decide_mod.question("asked_for"), decide_mod.question("credential"),
                                         decide_mod.question("repeatable")],
                             text=self._step_text(task, step, done), timeout_s=safety.gate.RISK_TIMEOUT_S, log=log)
        out = None
        if got:
            p = {a.name: a.probability for a in got}
            if all(p.get(k) is not None for k in ("consequential", "asked_for", "credential")):
                out = {"consequential": p["consequential"], "asked": p["asked_for"], "credential": p["credential"],
                       "repeatable": p.get("repeatable") or 0.0}      # no answer: a yes is not kept
        log("  (step judged: " + ("no answer" if out is None else ", ".join(f"{k} {v:.2f}" for k, v in out.items()))
            + f", {time.perf_counter() - t0:.2f}s)")
        if out is not None:
            memo[key] = out
        return out

    def ask_instant(self, inst, reason):
        """An instant command that needs a yes: it waits for one (60 s); returns what Nova says."""
        self._ask_yes("instant:" + json.dumps(list(inst[:2]), default=str), reason, inst)
        return f"That one needs your yes: it {reason}. Shall I go ahead?" if reason[:1].islower() else \
            f"That one needs your yes ({reason}). Shall I go ahead?"

    def gate_instant(self, inst, query, asked=lambda *_: True):
        """Instant commands pass the gate like the model's actions (Freefall instant.py: a match becomes gated
        lines). None: go ahead. Else what Nova says: why it is refused, or the question (it then waits for a yes)."""
        kind, arg, _desc = inst
        if not safety.ok:
            return "I can't check that safely right now, so I'll leave it."
        acts = safety.gate.instant_actions(kind, arg)
        if isinstance(acts, dict):
            # The command's own verdict (quit an app, close a window...): the relaxed level lets through what they asked
            # for. A step the model on this Mac picked is that already; another is judged by asked().
            v = relaxed.apply(acts, kind, {}, {"task": query}, relaxed.level(self.safety_settings()), asked=asked)
            verdicts = [self._said_yes_before(v, kind, {"text": str(arg)}, {})]
        else:
            ctx = {"task": query, "from_user": True}
            if acts:
                try:
                    fa = apps.front_app()
                    ctx.update(front_app=fa.get("name") or "", front_bundle=fa.get("bundle_id") or "",
                               window_title=fa.get("window_title") or "",
                               focused=axread.focused_element())
                except Exception:
                    pass
            if any(inp.get("at_pointer") for _n, inp in acts):
                try:                                  # click here: judged on what is under the pointer now
                    p = takeover.pointer()
                    ctx["target"] = (axread.element_at(*p) or {}) if p else {}
                except Exception:
                    ctx["target"] = {}
            verdicts = [self._safety(name, {k: v for k, v in inp.items() if k != "at_pointer"}, dict(ctx))
                        for name, inp in acts]
        for v in verdicts:
            if v.get("verdict") == "block":
                return f"I won't do that: {v.get('reason') or 'the safety rules refuse it'}."
        for v in verdicts:
            if v.get("verdict") == "ask":
                return self.ask_instant(inst, v.get("reason") or "it has consequences")
        return None

    def safety_settings(self) -> dict:
        d = dict(settings_defaults.DEFAULTS.get("safety") or {})
        try:
            d.update(self.settings.snapshot().get("safety") or {})
        except Exception:
            pass
        return d

    def _risk_scorer(self, s):
        """The risk model: the safety.risk_model setting, else the fast model. Swappable by setting."""
        if str(s.get("risk_check") or "model") != "model" or self.keys is None:
            return None
        if self._scorer is None:
            def model():
                return str(self.safety_settings().get("risk_model") or "").strip() or self.fast_model_id()
            q = decide_mod.Question("risk", "score", safety.gate.RISK_INSTRUCTIONS, levels=safety.gate.RISK_LEVELS)
            self._scorer = safety.gate.decider_scorer(
                decide_mod.FastDecider(lambda: self.keys.client, model, timeout_s=safety.gate.RISK_TIMEOUT_S,
                                       vendor_fn=lambda: getattr(self.keys, "vendor", "anthropic")), q)
        return self._scorer

    def _known_targets(self, target=None):
        """Raw-coordinate rule: the elements Nova can find in the window under the point (or the front one), as
        frames in screenshot pixels. A pixel action is trusted only within 16 px of one of them."""
        pid = (target or {}).get("pid") or apps.front_app().get("pid")
        d, scale = self.computer.display, self.computer.scale
        out = []
        for e in axtable.elements(max_items=300, app_pid=pid, focused_window_only=True) if pid else []:
            f = e.get("frame")
            if f:
                out.append({"x": (f["x"] - d["x"]) * scale, "y": (f["y"] - d["y"]) * scale,
                            "w": f["w"] * scale, "h": f["h"] * scale})
        return out

    def still_talking(self) -> bool:
        """The user has not finished the sentence Nova already works on (novakit/app/ahead.py)."""
        f = getattr(getattr(self, "nova", None), "holding", None)
        return bool(f and f())

    def until_they_stop(self) -> str | None:
        """Wait for the end of that sentence. None: go on. Text: why the action must not run."""
        f = getattr(getattr(self, "nova", None), "until_they_stop", None)
        return f() if f else None

    def _safety(self, name, inp, ctx):
        """The gate for every computer action (computer tools, act steps, click_xy). Fails closed: a missing safety
        module or any error asks; it never allows by default."""
        if not safety.ok:
            return {"verdict": "ask", "reason": "the safety check could not load"}
        asked = (name, inp, ctx)
        try:
            inp, ctx, s, blocked = self._gate_context(name, inp, ctx)
            if blocked:
                return blocked
            w = getattr(self, "wiring", None)
            pv = w.preview_start(name, inp, ctx) if w else False   # the companion flies to the target meanwhile
            lvl = relaxed.level(s)
            ctx["last_typed"] = getattr(self, "_last_typed", "")
            v, lasting = self._level_verdict(name, inp, ctx, s, lvl)
            v, lasting = self._deleting_verdict(v, lasting, name, inp, ctx)
            if not self._yes_once and (self.turn.trusted or ctx.get("from_user")):
                v = self._said_yes_before(v, name, inp, ctx)
            v = self._go_ahead(v, name, inp, ctx)
            if lasting and self.still_talking() and (v.get("verdict") == "allow" or self._yes_once):
                if pv:
                    w.preview_end("block")
                why = self.until_they_stop()                # it cannot be undone: their last word comes first
                return {"verdict": "block", "reason": why} if why else self._safety(*asked)
            if name == "type" and v.get("verdict") == "allow":
                self._last_typed = str(inp.get("text") or "")
            elif v.get("verdict") == "allow":
                self._last_typed = ""          # one Return per typed command; anything else forgets it
            v = self._settle_verdict(v, name)
            if pv:
                w.preview_end(v["verdict"])                         # not sent: back to the pointer, no click
            self._track_held(v, name)
            self._log_gate(name, v, ctx)
            return v
        except Exception as exc:
            return {"verdict": "ask", "reason": f"safety check failed: {type(exc).__name__}"}

    def _gate_context(self, name, inp, ctx):
        """The context the gate reads, and (when the frame is stale) a block verdict to return at once:
        (inp, ctx, settings, blocked)."""
        inp = inp if isinstance(inp, dict) else {}
        ctx = dict(ctx) if isinstance(ctx, dict) else {}
        fa = ctx.get("front_app")
        if isinstance(fa, dict):           # action_context passes apps.front_app() whole
            ctx["front_app"] = fa.get("name") or ""
            ctx.setdefault("front_bundle", fa.get("bundle_id") or "")
            ctx.setdefault("window_title", fa.get("window_title") or "")
        s = self.safety_settings()
        ctx.setdefault("task", self.task_words())
        ctx["block_remote_scripts"] = s.get("block_remote_scripts", True) is not False   # only the user turns it off
        if self.held:
            ctx["held"] = set(self.held)
        pts = [inp[k] for k in ("start_coordinate", "coordinate") if inp.get(k) is not None]
        if not pts and inp.get("global_points") and name in safety.rules.PIXEL_ACTIONS:
            import Quartz as Q                # act pixel steps pass global points: to look-image pixels
            pts = [list(self.computer.from_global(Q.CGPointMake(float(x), float(y))))
                   for x, y in inp["global_points"]]
            inp = {**inp, "coordinate": pts[-1], **({"start_coordinate": pts[0]} if len(pts) > 1 else {})}
        if pts and name in safety.rules.PIXEL_ACTIONS:
            if s.get("stale_frame_check", True) and self.frames is not None:
                why = self.frames.stale(pts)
                if why:
                    return inp, ctx, s, {"verdict": "block", "reason": why}
            if s.get("raw_coordinates_strict", True) and relaxed.level(s) == "careful":   # games, canvases
                ctx["strict"] = True
                ctx["known"] = self._known_targets(ctx.get("target"))
        if name == "left_mouse_up" and not ctx.get("target"):
            import Quartz as Q
            p = Q.CGEventGetLocation(Q.CGEventCreate(None))
            ctx["target"] = axread.element_at(p.x, p.y)       # the drop lands under the pointer
        return inp, ctx, s, None

    def _level_verdict(self, name, inp, ctx, s, lvl):
        """The verdict for the safety level in force, and whether what it allows cannot be undone."""
        if lvl == "relaxed":                # the judge reads the step and the request: no word lists
            return judged.verdict(lambda step: self._judge_step(ctx.get("task") or "", step), name, inp, ctx,
                                  settled=self._screen_settled)
        v = safety.gate.gate(name, inp, ctx, scorer=self._risk_scorer(s) if lvl == "careful" else None,
                             threshold=float(s.get("risk_threshold", 0.6)),
                             timeout_s=float(s.get("risk_timeout_s", 2.5)),
                             confirmations=lvl != "off")    # off: the gate's own switch, quitting and closing still ask
        lasting = v.get("verdict") == "ask" or str(v.get("reason") or "").endswith("(confirmations off)")
        return relaxed.apply(v, name, inp, ctx, lvl, asked=self._asked_for), lasting

    def _deleting_verdict(self, v, lasting, name, inp, ctx):
        """Deleting asks at every level (deleting.py): it runs when their request asked to delete or they said yes
        to one in it; otherwise it asks, naming what goes."""
        why = deleting.deletes(name, inp, ctx)
        if why and v.get("verdict") != "block":
            if deleting.asked(ctx.get("task") or "") or getattr(self, "_deletes_ok", None) == self.user_turns:
                v = {**v, "verdict": "allow", "reason": f"{why} (you asked for it)"}
            else:
                v, lasting = {**v, "verdict": "ask", "reason": why, "deletes": True}, True
        return v, lasting

    def _settle_verdict(self, v, name):
        """A verdict outside allow, ask and block asks; a spoken yes turns one ask into an allow."""
        if v.get("verdict") not in ("allow", "ask", "block"):
            v = {"verdict": "ask", "reason": "the safety check gave no verdict"}
        if v["verdict"] == "ask" and self._yes_once:
            self._yes_once = False
            if v.get("deletes") and name != "shell":   # a terminal yes approves one exact command, once
                self._deletes_ok = self.user_turns
            v = {**v, "verdict": "allow", "reason": f"{v.get('reason', '')} (they said yes)"}
        return v

    def _track_held(self, v, name):
        if v["verdict"] == "allow":
            if name == "left_mouse_down":
                self.held.add("mouse")
            elif name == "left_mouse_up":
                self.held.discard("mouse")

    @staticmethod
    def _log_gate(name, v, ctx):
        hit = ctx.get("target") if name in safety.rules.CLICKS or name in safety.rules.DROPS else ctx.get("focused")
        if v.get("risk") is not None or v["verdict"] != "allow" or isinstance(hit, dict):
            # what the step lands on, always: a wrong click must be traceable to the exact control (24 Dec 2026)
            on = f" on {safety.rules_elements.describe(hit)[:160]} in {ctx.get('front_app') or '?'}" if isinstance(hit, dict) else ""
            log(f"  [gate] {name}: {v['verdict']} {v.get('reason', '')[:120]}{on}"
                + (f" (risk {v['risk']:.2f}, {v.get('backend')})" if v.get("risk") is not None else ""))

    def action_context(self, name, inp):
        ctx = {}
        try:
            ctx["front_app"] = apps.front_app()
            ctx["focused"] = axread.focused_element()
            if inp.get("coordinate") is not None:
                p = self.computer.to_global(inp["coordinate"])
                ctx["target"] = axread.element_at(p.x, p.y)
        except Exception:
            pass
        return ctx
