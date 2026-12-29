"""Drawing on the user's screen: shapes, ink, notes, pointing and the written answer card.

A port of Freefall's src/freefall/draw.py (the line grammar, limits, anti-spoofing and the budget) and the
client half of DrawOverlay.swift (element and window following, password fields, user events), adapted to
Nova: the model calls the `draw` tool with lines, coordinates are pixels of the last `look` screenshot
(like click_xy), and element ids are the ones from `see` (e12, w7), written #e12 or e12.

    box X Y W H ["label"]        box #ID ["label"]           (highlight = box)
    circle X Y R ["label"]       circle #ID ["label"]
    ellipse X Y W H ["label"]    ellipse #ID ["label"]
    line X1 Y1 X2 Y2             arrow X1 Y1 X2 Y2 ["label"]  arrow #ID ["label"]
    stroke X1 Y1 X2 Y2 ...       (a smoothed freehand path, 2-48 points)
    step K X Y ["label"]         step K #ID ["label"]         (numbered badge 1-99)
    label X Y "text"             label #ID "text"             (a short tag)
    card X Y "text"              card #ID "text"              (a glass note, \\n for lines)
    text X Y "text"              (plain text with a halo)
    pen X Y DX DY [DX DY ...]    marker X Y DX DY [...]       (ink drawn at a pace, relative moves)
    point X Y ["label"]          point #ID ["label"]          (the companion flies there; X Y snaps to the
                                                               smallest element under it)
    erase @id | erase X Y W H    clear
    answer "markdown"            answer #ID "..." | answer X Y "..."   (the written answer card)

Options after the geometry and text, in any order: @id (or id=name), color=red or color=#RRGGBB[AA] (a bare
colour name works too), keep, icon=star.fill (labels, cards, steps, answers), width=N (1-24), speed=N|slow|
normal|fast (ink), straight (arrows).

Nothing here posts input except Drawer.in_app (drawing inside an app with the mouse), which only builds act
steps and hands them to the act callable: the hands run them through the same safety checks as any step.
"""
from __future__ import annotations

import math
import threading
import time
from typing import Any

from novakit.hands import actgrammar
from novakit.safety import redact
from novakit.settings import drawing as drawing_settings
from novakit.ui.overlay import drawkit as K
from novakit.ui.overlay import drawkit_cards as KC
from novakit.hands.draw_screen import LiveScreen
from novakit.hands.draw_grammar import Bad, Cmd, DrawBudget, element_ref, feedback_line, mouse_steps, parse, path_pixels


GUIDE_MARKS = 6              # Guide: the written answer, then at most 6 marks
POINT_HOLD = 6.0             # BuddyModel.guideInkSeconds: a point stays this long
MAX_TYPE_CHARS = 2000        # what Insert may type (commands.MAX_TYPE_CHARS)
MAX_APP_STROKES = 6          # drawing in an app with the mouse (commands.MAX_STROKES_PER_TURN)
MAX_APP_POINTS = 40


# ------------------------------------------------------------------ the drawer
class Drawer:
    """Checks draw lines, resolves them to global points and sends them to the companion; follows elements
    and windows 8 times a second; turns the companion's events into feedback lines for the model."""

    def __init__(self, companion=None, settings=None, mapper=None, screen=None, act=None, type_text=None,
                 guide_active=None, forward=None, clock=time.monotonic, own_pids=None, start_tracker=True):
        self.companion = companion
        self.settings = settings or (lambda: {})      # callable -> the settings dict (drawing, companion)
        self.settings_store = None                     # Settings, for the companion menu's pause (set by the wiring)
        self.mapper = mapper
        self.screen = screen or LiveScreen()
        self.act = act                                 # callable(steps) -> str: the hands (in-app drawing)
        self.type_text = type_text                     # callable(text, approved) -> str: Insert, gated
        self.guide_active = guide_active or (lambda: False)
        self.forward = forward or (lambda ev: None)    # companion events Nova itself handles (stop, confirm)
        self.clock = clock
        self.own_pids = own_pids or (lambda: ())
        self.budget = DrawBudget()
        self._turn = None
        self._lock = threading.RLock()
        self._feedback: list[str] = []
        self._tracked: dict[str, dict] = {}            # drawing id -> {handle|window, until, ...}
        self._seq = 0
        self._pending_insert: dict[str, str] = {}
        self._tracker = None
        self._start_tracker = start_tracker
        self._last_sync = None

    # ---- settings and the companion ----------------------------------------------------------------
    def _settings(self) -> dict:
        try:
            return self.settings() or {}
        except Exception:
            return {}

    def enabled(self) -> bool:
        return bool((self._settings().get("drawing") or {}).get("enabled", True))

    def sync_settings(self) -> None:
        """Tell the companion what the settings say (on start and after every change)."""
        msg = drawing_settings.companion_message(self._settings())
        if msg != self._last_sync:
            self._last_sync = msg
            self._send(msg)

    def _send(self, msg: dict) -> None:
        if self.companion is None:
            return
        try:
            self.companion.send(msg)
        except Exception:
            pass

    def _notice(self, text: str) -> None:
        self._send({"cmd": "notice", "text": KC.fit(text)})

    # ---- feedback -----------------------------------------------------------------------------------
    def take_feedback(self) -> list[str]:
        with self._lock:
            out, self._feedback = self._feedback, []
        return out

    def _note(self, line: str) -> None:
        with self._lock:
            if line not in self._feedback:
                self._feedback.append(line)

    # ---- the tool ---------------------------------------------------------------------------------------
    def run(self, lines, *, guide: bool = False, turn=None, in_app: bool = False) -> str:
        """Run draw lines. Returns one result line per drawing line, plus earlier drawing events."""
        if isinstance(lines, str):
            lines = lines.splitlines()
        lines = [str(x) for x in (lines or []) if str(x).strip()]
        if not lines:
            return "Nothing to draw: give one or more lines."
        if turn is not None and turn != self._turn:
            self._turn = turn
            self.budget.new_turn()
        self.sync_settings()
        if in_app:
            return self.in_app(lines, guide=guide)
        out = [f"[drawing event] {f}" for f in self.take_feedback()]
        size = self._size()
        marks = 0
        for line in lines:
            cmd = parse(line, size)
            if cmd is None:
                out.append(f"{line[:60]!r}: not a drawing line, ignored")
                continue
            if isinstance(cmd, Bad):
                out.append(f"{line[:60]!r} refused: {cmd.reason}")
                continue
            if guide and cmd.verb not in ("answer", "clear", "erase"):
                marks += 1
                if marks > GUIDE_MARKS:
                    out.append(f"{cmd.raw[:60]} skipped: at most {GUIDE_MARKS} marks with a guide answer")
                    continue
            try:
                out.append(self._one(cmd))
            except Exception as e:  # a reader failed: never raise into the model's turn
                self.budget.release(cmd)
                out.append(f"{cmd.raw[:60]} failed: {type(e).__name__}")
        return "\n".join(out)

    def answer(self, text: str, at: str = "", turn=None, guide: bool = False) -> str:
        """The written answer card: answer "text" (at: an element id or "X Y" pixels to place it beside)."""
        at = str(at or "").strip()
        where = f"#{at.lstrip('#')} " if element_ref(at.lstrip("#")) else (f"{at} " if at else "")
        return self.run(["answer " + where + actgrammar.quote(str(text or ""))], turn=turn, guide=guide)

    def _one(self, cmd: Cmd) -> str:
        a, verb = cmd.args, cmd.verb
        if verb == "point":
            return self._point(cmd)
        if verb == "clear":
            self._send({"cmd": "clear_drawings"})
            self._forget_all()
            return "cleared"
        if verb == "erase":
            self.budget.check(cmd, self.clock())
            if "w" not in a:
                self._send({"cmd": "erase", "name": a["id"]})
                return f"erased @{a['id']}"
            self._send({"cmd": "erase", "rect": self._rect_px(a["x"], a["y"], a["w"], a["h"])})
            return "erased drawings there"
        if not self.enabled():
            return f"{cmd.raw[:60]} refused: draw_paused: the user turned drawing off; answer in words"
        why = self.budget.check(cmd, self.clock())
        if why:
            return f"{cmd.raw[:60]} refused: {why}"
        got = self._spec(cmd)
        if isinstance(got, str):
            self.budget.release(cmd)
            return f"{cmd.raw[:60]} refused: {got}"
        spec, handle, el = got
        place = K.place(spec, element=el, bounds=self.screen.display_bounds(*self._centre(spec, el)))
        if KC.covers(place, spec["shape"], self.screen.secure_fields()):
            self.budget.release(cmd)
            return f"{cmd.raw[:60]} refused: it would cover a password field"
        keep, follow = bool(a.get("keep")), ""
        if handle is not None:
            self._track(spec["id"], handle=handle, frame=el, keep=keep)
            follow = " (follows the element)"
        elif place is not None:
            window = self.screen.window_at(*place["anchor"], exclude_pids=tuple(self.own_pids()))
            if window:
                spec["window"] = window[0]
                self._track(spec["id"], window=window[0], origin=window[1], keep=keep)
                follow = " (moves with its window)"
        self._send({"cmd": "draw", "spec": spec})
        name = f" @{a['id']}" if a.get("id") else ""
        life = "kept until erased" if keep or verb == "answer" else f"fades after {K.LIFE:.0f} s"
        return f"{KC.done_words(spec)}{name}: {life}{follow}"

    def _point(self, cmd: Cmd) -> str:
        a = cmd.args
        label = a.get("label")
        if "el" in a:
            got = self._element(a["el"])
            if got is None:
                return f"point #{a['el']} refused: {a['el']} is not on screen now; see again"
            (x, y, w, h), where = got[1], f"#{a['el']}"
        else:
            gx, gy = self._g(a["x"], a["y"])
            (x, y, w, h), where = (gx, gy, 0, 0), f"{a['x']},{a['y']}"
            snap = self.screen.snap(gx, gy)
            if snap:
                f = snap["frame"]
                x, y, w, h = f["x"], f["y"], f["w"], f["h"]
                label = label or snap["name"] or None
                where += f" (snapped to {snap['name']!r})" if snap["name"] else " (snapped to the element there)"
        self._send({"cmd": "point", "x": round(x + w / 2, 2), "y": round(y + h / 2, 2), "label": label,
                    "hold": POINT_HOLD})
        return f"pointed at {where}" + (f' "{label}"' if label else "")

    # ---- geometry ---------------------------------------------------------------------------------------
    def _new_id(self) -> str:
        with self._lock:
            self._seq += 1
            return f"d{self._seq}"

    def _size(self):
        return self.mapper.size() if self.mapper else (None, None)

    def _g(self, x, y):
        return self.mapper.to_global(x, y) if self.mapper else (float(x), float(y))

    def _len(self, v, axis="x"):
        return self.mapper.length(v, axis) if self.mapper else float(v)

    def _rect_px(self, x, y, w, h):
        gx, gy = self._g(x, y)
        return [round(gx, 2), round(gy, 2), round(self._len(w, "x"), 2), round(self._len(h, "y"), 2)]

    def _element(self, el_id: str):
        """(lasting handle, (x, y, w, h) in global points) of a see element on screen now, or None."""
        h = self.screen.resolve(el_id)
        f = self.screen.frame(h) if h is not None else False
        return (h, (f["x"], f["y"], f["w"], f["h"])) if f else None

    @staticmethod
    def _centre(spec, el):
        if el:
            return el[0] + el[2] / 2, el[1] + el[3] / 2
        n = spec.get("nums") or []
        return (n[0], n[1]) if len(n) >= 2 else (0.0, 0.0)

    def _spec(self, cmd: Cmd):
        """(spec in global points, element handle or None, element frame or None), or why it cannot be drawn."""
        a, verb = cmd.args, cmd.verb
        spec: dict[str, Any] = {"id": self._new_id(), "shape": verb, "name": a.get("id"), "nums": []}
        spec.update({k: a[k] for k in ("color", "icon", "width", "speed", "keep", "straight") if a.get(k)})
        if verb == "step":
            spec["step"] = a["n"]
        text = a.get("text") or a.get("label")
        if text:
            spec["text"] = text
        if "el" in a:
            got = self._element(a["el"])
            if got is None:
                return f"{a['el']} is not on screen now; see again"
            handle, el = got
            spec["el"] = dict(zip("xywh", el))
            return spec, handle, el
        if verb in ("box", "highlight", "ellipse"):
            spec["nums"] = self._rect_px(a["x"], a["y"], a["w"], a["h"])
        elif verb == "circle":
            gx, gy = self._g(a["x"], a["y"])
            spec["nums"] = [round(gx, 2), round(gy, 2), round(self._len(a["r"]), 2)]
        elif verb in ("line", "arrow"):
            spec["nums"] = [round(v, 2) for v in (*self._g(a["x1"], a["y1"]), *self._g(a["x2"], a["y2"]))]
        elif verb in ("stroke", "pen", "marker"):
            pts = [self._g(x, y) for x, y in path_pixels(cmd)]
            if verb != "stroke" and K.polyline_length(pts) < 1:
                return f"{verb} needs a path longer than one pixel"
            spec["nums"] = [round(v, 2) for p in pts for v in p]
        elif "x" in a:
            spec["nums"] = [round(v, 2) for v in self._g(a["x"], a["y"])]
        return spec, None, None

    # ---- following elements and windows (DrawOverlayController.track / apply) ----------------------------------
    def _track(self, did, *, handle=None, frame=None, window=None, origin=None, keep=False):
        until = math.inf if keep else self.clock() + K.SHAPE_DRAW_TIME + K.LIFE + K.FADE_OUT + 1.0
        with self._lock:
            self._tracked[did] = {"handle": handle, "frame": frame, "window": window, "origin": origin,
                                  "until": until, "moved_at": None}
        if self._start_tracker and (self._tracker is None or not self._tracker.is_alive()):
            self._tracker = threading.Thread(target=self._track_loop, name="nova-draw-track", daemon=True)
            self._tracker.start()

    def _track_loop(self):
        while True:
            time.sleep(K.TRACK_EVERY)
            with self._lock:
                if not self._tracked:
                    self._tracker = None
                    return
            try:
                self.track_once()
            except Exception:
                pass

    def _untrack(self, did) -> None:
        with self._lock:
            self._tracked.pop(did, None)

    def _gone(self, did) -> None:
        """Its element or window went away: the drawing goes too."""
        self._send({"cmd": "dismiss", "id": did, "by": "client"})
        self._untrack(did)
        self._note(feedback_line("dismissed", None, "client"))

    def _forget_all(self) -> None:
        """Every drawing is gone (cleared or drawing paused): nothing kept, nothing followed."""
        self.budget.cleared()
        with self._lock:
            self._tracked.clear()

    def track_once(self):
        """One pass: move drawings whose element or window moved, drop the ones whose went away, and report
        moves once they settled (one feedback line, not one per tick)."""
        now = self.clock()
        with self._lock:
            items = list(self._tracked.items())
        settled = False
        for did, t in items:
            if now > t["until"]:
                self._untrack(did)
                continue
            if t["handle"] is not None:
                f = self.screen.frame(t["handle"])
                if f is False:
                    self._gone(did)
                    continue
                if f is None:
                    continue                 # scrolled out of view for now
                nf = (f["x"], f["y"], f["w"], f["h"])
                if t["frame"] is None or any(abs(p - q) > 1 for p, q in zip(nf, t["frame"])):
                    t["frame"], t["moved_at"] = nf, now
                    self._send({"cmd": "move", "id": did, "el": dict(zip("xywh", nf))})
            elif t["window"] is not None:
                o = self.screen.window_origin(t["window"])
                if o is None:
                    self._gone(did)
                    continue
                dx, dy = o[0] - t["origin"][0], o[1] - t["origin"][1]
                if abs(dx) > 0.5 or abs(dy) > 0.5:
                    t["origin"], t["moved_at"] = o, now
                    self._send({"cmd": "shift", "id": did, "dx": round(dx, 2), "dy": round(dy, 2)})
            if t["moved_at"] is not None and now - t["moved_at"] >= K.SETTLE:
                t["moved_at"] = None
                settled = True
        if settled:
            self._note(feedback_line("moved"))

    # ---- events from the companion ------------------------------------------------------------------------------
    def on_event(self, ev: dict) -> None:
        """Called on the companion's reader thread."""
        kind = ev.get("event")
        if kind == "draw":
            what, by = ev.get("kind"), ev.get("by", "user")
            names = [n for n in ev.get("names") or [] if isinstance(n, str)]
            for i in ev.get("ids") or []:
                self._untrack(i)
            if what == "cleared":
                self._forget_all()
                self._note(feedback_line("cleared", by=by))
            elif what == "dismissed":
                self.budget.dismissed(names)
                if by == "user":
                    self._note(feedback_line("dismissed", names, by))
            elif what in ("paused", "resumed"):
                self._set_enabled(what == "resumed")
                if what == "paused":
                    self._forget_all()
                self._note(feedback_line(what))
            return
        if kind == "insert":
            self.insert(str(ev.get("text") or ""))
            return
        if kind == "confirm" and str(ev.get("id") or "").startswith("insert-"):
            text = self._pending_insert.pop(str(ev["id"]), None)
            if text is not None and ev.get("approved"):
                self.insert(text, approved=True)
            return
        self.forward(ev)

    def _set_enabled(self, on: bool) -> None:
        if self.settings_store is not None:
            try:
                self.settings_store.update({"drawing.enabled": on}, source="companion menu")
            except Exception:
                pass

    def esc(self) -> None:
        """Esc once: every drawing goes (Freefall ClientSession). The companion also watches Esc itself."""
        self._send({"cmd": "clear_drawings", "by": "user"})

    # ---- Insert from the answer card ---------------------------------------------------------------------------
    def insert(self, text: str, approved: bool = False) -> str:
        """Type an answer into the focused field, through the hands and their safety check. A step the check
        wants a yes for shows a confirmation pill; its Now runs it again, approved. Guide mode never acts, so
        Insert is refused there (as in Freefall). The companion shows the outcome in the hands' own words."""
        clean = redact.insert_text(text)
        if not clean or len(clean) > MAX_TYPE_CHARS:
            out = "Insert refused: empty or too long."
        elif self.guide_active():
            out = "Insert refused: guide mode never acts."
        elif self.type_text is None:
            out = "Insert is not available."
        else:
            try:
                out = str(self.type_text(clean, approved) or "") or "Insert ran."
            except Exception as e:
                if type(e).__name__ != "NeedsApproval":
                    out = f"Insert did not run: {e}"
                else:
                    cid = f"insert-{self._new_id()}"
                    self._pending_insert[cid] = clean
                    self._send({"cmd": "confirm", "id": cid, "summary": KC.fit("Type the answer: " + str(e), 60)})
                    return f"Insert waits for a yes: {e}"
        self._notice(out)
        return out

    # ---- drawing inside an app with the mouse ----------------------------------------------------------------------
    def in_app(self, lines, guide: bool = False) -> str:
        """stroke, pen, marker and line lines drawn IN the app (a canvas, paint program, whiteboard) by the hands:
        hold the mouse at the first point, move along the path, release. At most 6 strokes and 40 points per
        stroke in one call. Guide mode never acts."""
        if guide or self.guide_active():
            return "Refused: guide mode never acts. Draw on the overlay instead, and let the user do it."
        if self.act is None:
            return "Drawing in an app is not available."
        size = self._size()
        steps, out, strokes = [], [], 0
        for line in lines:
            cmd = parse(line, size)
            if not isinstance(cmd, Cmd):
                out.append(f"{line[:60]!r} refused: {cmd.reason if isinstance(cmd, Bad) else 'not a drawing line'}")
                continue
            pts = path_pixels(cmd)
            if pts is None:
                out.append(f"{cmd.raw[:60]} refused: in the app only line, stroke, pen and marker draw")
                continue
            if strokes >= MAX_APP_STROKES:
                out.append(f"{cmd.raw[:60]} skipped: at most {MAX_APP_STROKES} strokes at once; draw the rest next")
                continue
            if len(pts) > MAX_APP_POINTS:
                out.append(f"{cmd.raw[:60]} skipped: at most {MAX_APP_POINTS} points in one stroke")
                continue
            strokes += 1
            steps += mouse_steps(pts)
        if not steps:
            return "\n".join(out) or "Nothing to draw."
        return "\n".join(out + [str(self.act(steps))])


# ------------------------------------------------------------------ tool definitions (the model's view)
DRAW_TOOL_DESC = (
    "Mark up the user's screen with an overlay: shown, never clicked; nothing in the app changes. One drawing "
    "per line. X Y numbers are in the same space as click_xy (pixels of the last look screenshot); #ID is an element id from see (e12, w7) and the drawing "
    "then follows the element. Lines: box X Y W H \"label\" | box #ID \"label\"; circle X Y R; ellipse X Y W H; "
    "arrow X1 Y1 X2 Y2 \"label\" | arrow #ID; line X1 Y1 X2 Y2; stroke X1 Y1 X2 Y2 ...; step K X Y \"label\" | "
    "step K #ID (numbered badge); label X Y \"text\"; card X Y \"text\" (a note, \\n for lines); text X Y \"text\"; "
    "pen X Y DX DY ... (ink drawn at a pace; marker is a wide highlighter); point X Y \"label\" | point #ID "
    "(the companion flies there; X Y snaps to the element under it); erase @id | erase X Y W H; clear; "
    "answer \"markdown\" (the written answer card). Options at the end: @id (the same @id redraws it in a new "
    "place), color=red or #RRGGBB, keep (stays until erased; else it fades after 6 s), width=N, "
    "speed=slow|fast, straight, icon=star.fill. Labels 1-5 words. Just before a step the user should see "
    "coming (sending, deleting, a hard-to-find control), box or arrow its target with a 1-3 word label, then "
    "act. Never ask for a password or code in a drawing. in_app true draws line, stroke and pen paths INSIDE "
    "the app with the mouse (a canvas, paint program, whiteboard): pick the app's pen or brush first; at most "
    "6 strokes and 40 points per stroke at once; never draw a signature or initials unless the user clearly "
    "confirmed they want you to sign for them. Your own drawings (outlines, arrows, numbered badges, labels and "
    "cards marked with Nova's N, and the answer card) may appear in later screenshots so you can check them; they are "
    "not part of the app: never click them or read them as app content. You can draw: never reply that you cannot."
)
DRAW_TOOL = {
    "name": "draw", "description": DRAW_TOOL_DESC, "strict": False, "eager_input_streaming": True,
    "input_schema": {"type": "object", "properties": {
        "lines": {"type": "array", "items": {"type": "string"}, "description": "Draw lines, one per item."},
        "in_app": {"type": "boolean", "description": "Draw inside the app with the mouse instead of the overlay."}},
        "required": ["lines"], "additionalProperties": False},
}
ANSWER_TOOL = {
    "name": "show_answer",
    "description": (
        "Show a written answer card on screen (Markdown: ## headings, 1. steps, - lists, `code`, **bold**; up to "
        "4000 characters). Use it when the user asks a question whose answer is worth reading, not only hearing: "
        "steps, settings, values, shortcuts, code. Say a short version out loud. The card has Copy and Insert "
        "(types it into the field the user is in, after the safety check) and stays until closed. at: an element "
        "id from see, or 'X Y' pixels of the last look, to place it beside; empty for the top-right corner. Never "
        "ask for a password or code in it."),
    "strict": False, "eager_input_streaming": True,
    "input_schema": {"type": "object", "properties": {
        "text": {"type": "string"}, "at": {"type": "string"}}, "required": ["text"], "additionalProperties": False},
}
