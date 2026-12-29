"""The companion's cursor: where its tip is, how it flies, follows and fades, and what it leaves behind (click ripples,
the typing caret, and its own marks: Guide's step box, a circle or an arrow)."""
from __future__ import annotations

import math

import Quartz

from novakit.ui.overlay import accessibility, cursor_art, geometry, paint
from novakit.ui.overlay import drawkit as K
from novakit.ui.overlay import drawkit_cards as KC
from novakit.ui.overlay.paint import now

IDLE_SECONDS = 1.5          # the cursor fades this long after the last command
FADE_IN = 0.08
FADE_OUT = 0.28
FRAME = 1.0 / 60.0
TRAIL_STEP = 0.014
MAX_MARKS = 16
MARK_FADE = 0.35
LAND_BOUNCE = 0.16
ART_SCALE = 1.15            # cursor art size (the arrow is about 28 pt tall)


class Mark:
    """One mark of the cursor's own (never clickable): the checked command, and its layer on each display it touches."""

    def __init__(self, msg, t0):
        self.msg = msg
        self.until = t0 + msg["seconds"]
        self.layers = {}             # id(ScreenView) -> layer
        self.fading = False


class Cursor:
    def __init__(self, screens, cfg):
        self.screens, self.cfg = screens, cfg
        self.tip = None              # (x, y) global, None until first shown
        self.opacity = 0.0
        self.visible_until = 0.0
        self.hold_until = None       # stay put until then, even when following the pointer
        self.flight = None
        self.trace = None            # (points, start, duration): the cursor follows the pen
        self.previewing = False
        self.velocity = (0.0, 0.0)   # while it follows the pointer
        self.land_at = None
        self.label = None
        self.label_side = (1, 1)
        self.marks = []
        self.ripples = []            # (layer, remove_at)
        self.caret = None            # (x, y, until)
        self.caret_layers = {}       # id(ScreenView) -> layer

    # ---- commands ---------------------------------------------------------------------------------------
    def stay_until(self, t):
        self.visible_until = max(self.visible_until, t)

    def flight_time(self):
        return self.flight["dur"] if self.flight else 0.0

    def point(self, msg, t):
        self.fly(msg["x"], msg["y"], msg.get("label"))
        if msg.get("hold"):
            self.hold_until = t + msg["hold"] + self.flight_time()
            self.stay_until(self.hold_until)

    def click(self, msg, t):
        x, y = self.screens.clamp(msg["x"], msg["y"])
        if self.tip is None or self.opacity < 0.05 or math.hypot(self.tip[0] - x, self.tip[1] - y) > 3:
            if self.flight is None or self.flight["e"] != (x, y):
                self.fly(x, y, self.label, self.label_side)
        self._ripple(x, y)
        self.land_at = t + self.flight_time()

    def typing(self, msg, t):
        x, y = self.screens.clamp(msg["x"], msg["y"])
        self.caret = (x, y, t + IDLE_SECONDS)
        self._place_caret()
        tx, ty = x + 5.0, y + 11.0
        if self.tip is None or math.hypot(self.tip[0] - tx, self.tip[1] - ty) > 2:
            self.fly(tx, ty, None)

    def mark(self, msg, t):
        """A step box, circle or arrow, with the cursor pointing at it while it stays."""
        if len(self.marks) >= MAX_MARKS:
            self._remove_mark(self.marks[0])
        mark = Mark(msg, t)
        self.marks.append(mark)
        self._add_mark_layers(mark, animate=True)
        kind, side = msg["cmd"], (1, 1)
        if kind == "highlight":
            tx, ty = msg["x"] + msg["w"] - min(10.0, msg["w"] / 3), msg["y"] + msg["h"] - min(8.0, msg["h"] / 3)
        elif kind == "circle":
            a = math.radians(45)
            tx, ty = msg["x"] + msg["r"] * math.cos(a) * 1.02, msg["y"] + msg["r"] * math.sin(a)
        else:
            tx, ty = msg["x0"], msg["y0"]
            side = geometry.arrow_label_side(msg["x0"], msg["y0"], msg["x1"], msg["y1"])
        self.fly(tx, ty, msg.get("label"), side)
        self.hold_until = mark.until - MARK_FADE
        self.stay_until(self.hold_until)

    def preview(self, msg):
        self.fly(msg["x"], msg["y"], None)
        self.previewing = True

    def cancel_preview(self):
        """The previewed action will not run: back to the pointer, no ripple."""
        if not self.previewing:
            return
        x, y = self.screens.pointer()
        self.fly(x + K.REST_OFFSET[0], y + K.REST_OFFSET[1], None)

    def hide(self, t):
        self.visible_until = 0.0
        self.caret = None
        for mark in self.marks:
            mark.until = min(mark.until, t + MARK_FADE)

    def clear(self):
        """Remove the marks, ripples and caret now."""
        for mark in list(self.marks):
            self._remove_mark(mark)
        for layer, _remove_at in self.ripples:
            layer.removeFromSuperlayer()
        self.ripples = []
        self.caret = None
        self.hold_until = None
        self._place_caret()

    def fly(self, x, y, label, side=(1, 1)):
        x, y = self.screens.clamp(x, y)
        t = now()
        self.previewing = False
        self.hold_until = None
        if self.tip is None or self.opacity < 0.05:
            # Appearing: launch from the user's own pointer, as if handed off.
            start = self.screens.pointer()
            if math.hypot(start[0] - x, start[1] - y) > 1400:
                start = (x + 40.0, y + 40.0)
        else:
            start = self.tip
        if accessibility.reduce_motion():
            self.flight = None
            self.tip = (x, y)
        else:
            self.flight = geometry.plan_flight(start[0], start[1], x, y, t)
            self.flight["dur"] /= KC.speed_factor(self.cfg["speed"])
            self.tip = start
        self.label = label
        self.label_side = side
        self._label_changed()
        self.stay_until(t + self.flight_time() + IDLE_SECONDS)

    def start_trace(self, points, duration):
        """Ink: fly to the start of the pen, then move along it like a hand holding it. Returns when the
        ink starts (seconds from now)."""
        if not points:
            return 0.0
        self.fly(points[0][0], points[0][1], None)
        begin = now() + self.flight_time() + 0.05
        self.trace = (points, begin, duration)
        self.hold_until = begin + duration + 1.5
        self.stay_until(self.hold_until)
        return begin - now()

    # ---- marks, ripples and caret ---------------------------------------------------------------------------
    def _add_mark_layers(self, mark, animate):
        for v in self.screens.views:
            layer = cursor_art.mark_layer(mark.msg, v.rect, v.scale, animate)
            if layer is None:
                continue
            with paint.at_once():
                v.ink.addSublayer_(layer)
            mark.layers[id(v)] = layer

    def _remove_mark(self, mark):
        for layer in mark.layers.values():
            layer.removeFromSuperlayer()
        mark.layers = {}
        if mark in self.marks:
            self.marks.remove(mark)

    def _ripple(self, x, y):
        if accessibility.reduce_motion():
            return
        t = now()
        for v in self.screens.views:
            if not v.near(x, y, 40):
                continue
            for ring in cursor_art.ripple_rings(v.local(x, y), v.scale):
                with paint.at_once():
                    v.fx.addSublayer_(ring)
                self.ripples.append((ring, t + 0.7))

    def _place_caret(self):
        with paint.at_once():
            if self.caret is None:
                for layer in self.caret_layers.values():
                    layer.removeFromSuperlayer()
                self.caret_layers = {}
                return
            x, y, _until = self.caret
            for v in self.screens.views:
                key = id(v)
                if not v.near(x, y, 20):
                    if key in self.caret_layers:
                        self.caret_layers.pop(key).removeFromSuperlayer()
                    continue
                if key not in self.caret_layers:
                    self.caret_layers[key] = cursor_art.make_caret(v.scale)
                    v.fx.addSublayer_(self.caret_layers[key])
                self.caret_layers[key].setPosition_(v.local(x, y))

    # ---- every frame ----------------------------------------------------------------------------------------
    def active(self):
        return bool(self.opacity > 0.001 or now() < self.visible_until or self.marks or self.ripples
                    or self.caret is not None or self.flight is not None)

    def step(self, t, dt, pointer, busy):
        """Move and fade for this frame. busy: Nova is acting or waits for an answer, so the cursor stays in
        view and does not follow the pointer. Returns the pose for draw()."""
        tilt, scale, trail = self._move(t, dt, pointer, busy)
        if self.hold_until is not None and t >= self.hold_until:
            self.hold_until = None
            self.velocity = (0.0, 0.0)
        if self.cfg["follow"] or busy:
            self.stay_until(t + IDLE_SECONDS)
        if self.land_at is not None and self.flight is None:
            k = (t - self.land_at) / LAND_BOUNCE
            if 0 <= k < 1 and not accessibility.reduce_motion():
                scale *= 1.0 - 0.12 * math.sin(math.pi * k)
            elif k >= 1:
                self.land_at = None
        want = 1.0 if t < self.visible_until else 0.0
        if want > self.opacity:
            self.opacity = min(want, self.opacity + FRAME / FADE_IN)
        elif want < self.opacity:
            self.opacity = max(want, self.opacity - FRAME / FADE_OUT)
        self._expire(t)
        return tilt, scale, trail

    def _move(self, t, dt, pointer, busy):
        """Along the pen, the flight, or after the pointer: (tilt degrees, scale, trail of (point, opacity))."""
        f, trace = self.flight, self.trace
        if trace is not None and t >= trace[1] and f is None:
            pts, start, dur = trace
            done = t >= start + dur
            self.tip = pts[-1] if done else K.polyline_point(pts, (t - start) / max(dur, 0.01))
            if done:
                self.trace = None
        elif f is not None:
            x, y, tilt, scale = geometry.flight_pose(f, t)
            self.tip = (x, y)
            if geometry.flight_progress(f, t) < 1.0:
                return tilt, scale, self._trail(f, t)
            self.tip = f["e"]
            self.flight = None
            self.land_at = t
            return tilt, scale, []
        elif (self.cfg["follow"] and not busy and not self.previewing
              and not (self.hold_until is not None and t < self.hold_until)):
            rest = (pointer[0] + K.REST_OFFSET[0], pointer[1] + K.REST_OFFSET[1])
            if accessibility.reduce_motion():
                self.tip, self.velocity = rest, (0.0, 0.0)
            else:
                self.tip, self.velocity = KC.follow_step(self.tip or rest, self.velocity, pointer, dt)
        return 0.0, 1.0, []

    @staticmethod
    def _trail(f, t):
        trail = []
        for i in range(1, cursor_art.TRAIL_DOTS + 1):
            back = t - i * TRAIL_STEP
            if back <= f["t0"]:
                break
            at = geometry.bezier(f, geometry.ease_out(geometry.flight_progress(f, back)))
            trail.append((at, 0.5 * (1 - (i - 1) / cursor_art.TRAIL_DOTS)))
        return trail

    def _expire(self, t):
        """Fade out and remove the marks, ripples and caret whose time is over."""
        for mark in list(self.marks):
            if not mark.fading and t >= mark.until - MARK_FADE:
                mark.fading = True
                for layer in mark.layers.values():
                    layer.addAnimation_forKey_(paint.anim("opacity", 1.0, 0.0, MARK_FADE, timing=paint.EASE_IN_OUT), "out")
            if t >= mark.until:
                self._remove_mark(mark)
        for layer, remove_at in self.ripples:
            if t >= remove_at:
                layer.removeFromSuperlayer()
        self.ripples = [r for r in self.ripples if t < r[1]]
        if self.caret is not None and t >= self.caret[2]:
            self.caret = None
            self._place_caret()

    # ---- drawing --------------------------------------------------------------------------------------------
    def draw(self, pose):
        """Put the cursor, its label and its trail on every display it is near."""
        tilt, scale, trail = pose
        tip = self.tip
        target = self.flight["e"] if self.flight is not None else tip
        with paint.at_once():
            for v in self.screens.views:
                if tip is None or self.opacity <= 0.001 or not v.near(tip[0], tip[1], 120):
                    if v.cursor.opacity() != 0:
                        v.cursor.setOpacity_(0)
                    for dot in v.dots:
                        dot.setOpacity_(0)
                    continue
                v.cursor.setPosition_(v.local(*tip))
                turn = Quartz.CATransform3DMakeRotation(math.radians(tilt), 0, 0, 1)
                v.art.setTransform_(Quartz.CATransform3DScale(turn, scale * ART_SCALE, scale * ART_SCALE, 1))
                v.cursor.setOpacity_(self.opacity)
                self._sync_label(v, target)
                for i, dot in enumerate(v.dots):
                    if i < len(trail):
                        (x, y), opacity = trail[i]
                        dot.setPosition_(v.local(x + 4.0, y + 6.0))
                        dot.setOpacity_(opacity * self.opacity)
                    else:
                        dot.setOpacity_(0)

    def _label_changed(self):
        for v in self.screens.views:
            v.label_key = None

    def _sync_label(self, v, target):
        key = (self.label, target, self.label_side)
        if v.label_key == key:
            return
        v.label_key = key
        if v.label is not None:
            v.label.removeFromSuperlayer()
            v.label = None
        if not self.label:
            return
        pill, w, h = cursor_art.make_label(self.label, v.scale)
        pill.setPosition_(geometry.place_label(target[0], target[1], w, h, self.screens.rect_at(*target), self.label_side))
        pill.addAnimation_forKey_(paint.anim("opacity", 0.0, 1.0, 0.16, delay=0.04), "in")
        v.cursor.addSublayer_(pill)
        v.label = pill

    def rest(self):
        """Nothing is on screen any more: the next flight starts from the pointer again."""
        if self.tip is not None:
            for v in self.screens.views:
                if v.label is not None:
                    v.label.removeFromSuperlayer()
                    v.label = None
                    v.label_key = None
        self.label = None
        self.tip = None

    def rebuilt(self):
        """The displays changed and their windows are new: draw the marks again (the caret comes back with the
        next keystroke)."""
        self._label_changed()
        self.caret_layers = {}
        for mark in self.marks:
            mark.layers = {}
            self._add_mark_layers(mark, animate=False)
