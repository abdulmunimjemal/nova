"""The companion's own pills and bubble: the stop pill while Nova acts, the confirmation pill with its countdown, the
bubble with what was heard or said, and the short notice. The views, and where they go every frame."""
from __future__ import annotations

import math

import objc
from AppKit import NSBezierPath, NSColor, NSFont
from Foundation import NSMakeRect

from novakit.ui.overlay import accessibility, companion_io, paint
from novakit.ui.overlay import drawkit as K
from novakit.ui.overlay import drawkit_cards as KC
from novakit.ui.overlay.paint import TEXT, TEXT2, now, ns, styled, tap

PILL_GAP = 34.0        # pills sit this far below the cursor's tip
NOTICE_SECONDS = 4.0   # BuddyModel.stateReset
HOLD = (1.0, 0.75, 0.25, 1.0)     # the waiting colour of the countdown ring


def _digits(size, weight):
    return NSFont.monospacedDigitSystemFontOfSize_weight_(size, weight)


# ---- views ----------------------------------------------------------------------------------------------
class PillView(paint.FlippedView):
    """The stop pill (state dot, word, stop button) or the confirmation pill (countdown ring, summary,
    "in N s", Cancel, Now). Made by stop_pill() and confirm_pill()."""

    def drawRect_(self, _r):
        paint.fill_glass(paint.capsule(self.bounds()))
        if self.kind == "stop":
            self._draw_stop()
        else:
            self._draw_confirm()

    @objc.python_method
    def _draw_stop(self):
        h = self.bounds().size.height
        ns(K.DEFAULT_INK).setFill()
        NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(10, h / 2 - 3, 6, 6)).fill()
        styled(self.text, paint.font(12.5), ns(TEXT)).drawAtPoint_((22, (h - 16) / 2))

    @objc.python_method
    def _draw_confirm(self):
        h = self.bounds().size.height
        seconds = str(int(math.ceil(self.remaining)))
        cx, cy, r = 6 + 11, h / 2, 9.5
        ring = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx - r, cy - r, 2 * r, 2 * r))
        (ns(HOLD, 0.2) if self.hovering else NSColor.colorWithWhite_alpha_(1, 0.15)).setStroke()
        ring.setLineWidth_(2.2)
        ring.stroke()
        left = max(0.0, min(1.0, self.remaining / max(0.001, self.total)))
        arc = NSBezierPath.bezierPath()
        arc.appendBezierPathWithArcWithCenter_radius_startAngle_endAngle_clockwise_(
            (cx, cy), r, -90, -90 + 360 * left, False)
        ns(HOLD).setStroke()
        arc.setLineWidth_(2.2)
        arc.setLineCapStyle_(1)
        arc.stroke()
        count = styled(seconds, _digits(10.5, paint.BOLD), ns(TEXT))
        count.drawAtPoint_((cx - count.size().width / 2, cy - count.size().height / 2))
        x = 6 + 22 + 8
        summary = styled(self.summary, paint.font(12.5), ns(TEXT))
        summary.drawAtPoint_((x, (h - 16) / 2))
        x += summary.size().width + 6
        styled(f"in {seconds} s", _digits(11.5, paint.REGULAR), ns(TEXT2)).drawAtPoint_((x, (h - 15) / 2))

    def isAccessibilityElement(self):
        return True

    def accessibilityRole(self):
        return "AXGroup"

    def accessibilityLabel(self):
        if self.kind == "stop":
            return "Nova, " + self.text
        return f"Nova wants to {self.summary.lower()} in {int(math.ceil(self.remaining))} seconds"


def stop_pill(text, on_stop):
    w = 22 + paint.measure(text, 12.5, 1000)[0] + 8 + 18 + 6
    v = PillView.alloc().initWithFrame_(NSMakeRect(0, 0, w, 26))
    v.kind, v.text = "stop", text
    v.stop_button = tap("■", "Stop task", on_stop, w - 24, 4, 18, 18)
    v.addSubview_(v.stop_button)
    return v


def confirm_pill(summary, total, on_cancel, on_now):
    text_w = paint.measure(summary, 12.5, 1000)[0]
    count_w = paint.measure("in 10 s", 11.5, 1000)[0]
    cancel_w = paint.measure("Cancel", 11.5, 1000)[0] + 18
    now_w = paint.measure("Now", 11.5, 1000)[0] + 18
    w = 6 + 22 + 8 + text_w + 6 + count_w + 10 + cancel_w + 4 + now_w + 6
    v = PillView.alloc().initWithFrame_(NSMakeRect(0, 0, w, 34))
    v.kind, v.summary, v.total, v.remaining, v.hovering = "confirm", summary, total, total, False
    v.buttons = (tap("Cancel", "Cancel", on_cancel, w - 6 - now_w - 4 - cancel_w, 6),
                 tap("Now", "Do it now", on_now, w - 6 - now_w, 6, filled=False, color=K.DEFAULT_INK))
    for button in v.buttons:
        v.addSubview_(button)
    return v


class BubbleView(paint.FlippedView):
    """The transcript (as heard, with a caret) or Nova's reply (typed on), with a tail toward the cursor."""

    def drawRect_(self, _r):
        b = self.bounds()
        tail = 8.0
        body = NSMakeRect(tail if self.tail_left else 0, 0, b.size.width - tail, b.size.height)
        path = paint.rounded(body, min(14, b.size.height / 2))
        cy = b.size.height / 2
        base, point = (tail + 1, 0) if self.tail_left else (b.size.width - tail - 1, b.size.width)
        tip = NSBezierPath.bezierPath()
        tip.moveToPoint_((base, cy - 5))
        tip.lineToPoint_((point, cy))
        tip.lineToPoint_((base, cy + 5))
        path.appendBezierPath_(tip)
        glass = paint.glass()
        ns(glass, glass[3] * self.alpha).setFill()
        path.fill()
        heard = self.style == "transcript"
        s = styled(self.shown + (" ▏" if heard else ""), paint.font(13, paint.REGULAR),
                   ns(TEXT2 if heard else TEXT, self.alpha))
        s.drawWithRect_options_(NSMakeRect(body.origin.x + 12, 8, body.size.width - 24, b.size.height - 12), 1)

    def isAccessibilityElement(self):
        return False


def bubble_view(text, style):
    tw, th = paint.measure(text + " ▏", 13, 216)
    size = (min(240.0, tw + 24 + 8 + 2), min(th, 4 * 17) + 16)
    v = BubbleView.alloc().initWithFrame_(NSMakeRect(0, 0, *size))
    v.style = style
    return v


class NoticeView(paint.FlippedView):
    def drawRect_(self, _r):
        b = self.bounds()
        glass = paint.glass()
        ns(glass, glass[3] * self.alpha).setFill()
        paint.capsule(b).fill()
        styled(self.text, paint.font(12.5), ns(TEXT, self.alpha)).drawAtPoint_((12, (b.size.height - 16) / 2))

    def isAccessibilityElement(self):
        return True

    def accessibilityRole(self):
        return "AXStaticText"

    def accessibilityLabel(self):
        return self.text


def notice_view(text):
    v = NoticeView.alloc().initWithFrame_(NSMakeRect(0, 0, paint.measure(text, 12.5, 1000)[0] + 24, 26))
    v.text = text
    return v


# ---- what is up, and where --------------------------------------------------------------------------------
def _remove(shown):
    if shown is not None and shown["view"] is not None:
        shown["view"].removeFromSuperview()


class Chrome:
    """The views are made when they are first placed, so a change of displays only drops them."""

    def __init__(self, screens, cfg, cursor):
        self.screens, self.cfg, self.cursor = screens, cfg, cursor
        self.status = ""
        self.status_text = None
        self.stop_view = None
        self.confirm = None          # {"id", "summary", "total", "start", "paused_for", "hover_start", "view"}
        self.bubble = None           # {"text", "style", "start", "view"}
        self.notice = None           # {"text", "until", "view"}

    # ---- commands ---------------------------------------------------------------------------------------
    def set_status(self, state, text):
        was = self.status
        self.status = state
        self.status_text = text
        if state != "acting" or (self.stop_view is not None and self.stop_view.text != (text or "Working")):
            self._drop_stop()
        if state == "acting" and was != "acting" and self.cursor.tip is None:
            x, y = self.screens.pointer()
            self.cursor.tip = (x + K.REST_OFFSET[0], y + K.REST_OFFSET[1])

    def _drop_stop(self):
        if self.stop_view is not None:
            self.stop_view.removeFromSuperview()
            self.stop_view = None

    def show_confirm(self, msg):
        self.drop_confirm()
        total = KC.confirm_wait(msg.get("seconds"), self.cfg["confirm_seconds"])
        self.confirm = {"id": msg["id"], "summary": msg["summary"], "total": total, "start": now(),
                        "paused_for": 0.0, "hover_start": None, "view": None}
        self.cursor.hold_until = None
        accessibility.announce(f"Nova wants to {msg['summary'].lower()}. {int(total)} seconds to answer.", high=True)

    def drop_confirm(self, answer=None, timeout=False):
        """Take the confirmation away; an answer (True or False) is sent to Nova."""
        c, self.confirm = self.confirm, None
        _remove(c)
        if c is not None and answer is not None:
            companion_io.emit({"event": "confirm", "id": c["id"], "approved": bool(answer), "timeout": timeout})

    def show_bubble(self, msg, t):
        if self.cfg["bubbles"]:
            self.drop_bubble()
            self.bubble = {"text": msg["text"], "style": msg["style"], "start": t, "view": None}

    def drop_bubble(self):
        _remove(self.bubble)
        self.bubble = None

    def show_notice(self, msg, t):
        self._drop_notice()
        self.notice = {"text": msg["text"], "until": t + NOTICE_SECONDS, "view": None}
        accessibility.announce("Nova: " + msg["text"])

    def _drop_notice(self):
        _remove(self.notice)
        self.notice = None

    def rebuilt(self):
        """The displays changed: the views went with the old windows."""
        self.stop_view = None
        for shown in (self.confirm, self.bubble, self.notice):
            if shown:
                shown["view"] = None

    def busy(self):
        """Nova is acting, or waits for an answer."""
        return self.status == "acting" or self.confirm is not None

    def active(self):
        return bool(self.busy() or self.notice or self.bubble)

    # ---- every frame ----------------------------------------------------------------------------------------
    def place(self, t, pointer):
        """Pills under the cursor (or the pointer), the bubble beside it, the notice below them."""
        cursor = self.cursor
        if cursor.tip is not None and cursor.opacity > 0.05:
            anchor = cursor.tip
        else:
            anchor = (pointer[0] + K.REST_OFFSET[0], pointer[1] + K.REST_OFFSET[1])
        k = self.screens.index_at(*anchor)
        if k is None:
            return
        v = self.screens.views[k]
        x, y = anchor[0] - 8, anchor[1] + PILL_GAP
        pill = None
        if self.confirm is not None:
            pill = self._place_confirm(v, x, y, t, pointer)
        elif self.status == "acting":
            pill = self._place_stop(v, x, y)
        if pill is not None:
            y = pill[1] + pill[3] + 8
        if self.notice is not None:
            self._place_notice(v, x, y, t)
        if self.bubble is not None:
            self._place_bubble(v, anchor, t)
        mouse = pill is not None and K.contains(pill, pointer)
        for n, other in enumerate(self.screens.views):
            other.set_mouse(mouse and n == k)

    @staticmethod
    def _put(view, v, x, y):
        """Move a view to this global point, kept on the display v. Returns its global rect."""
        sx, sy, sw, sh = v.rect
        w, h = view.frame().size.width, view.frame().size.height
        x = min(max(x, sx + 6), sx + sw - w - 6)
        y = min(max(y, sy + 6), sy + sh - h - 6)
        if view.superview() is not v.chrome:
            if view.superview() is not None:
                view.removeFromSuperview()
            v.chrome.addSubview_(view)
        view.setFrameOrigin_((x - sx, y - sy))
        return (x, y, w, h)

    def _place_confirm(self, v, x, y, t, pointer):
        c = self.confirm
        if c["view"] is None:
            if self.stop_view is not None:
                self.stop_view.setHidden_(True)
            c["view"] = confirm_pill(c["summary"], c["total"], lambda: self.drop_confirm(answer=False),
                                     lambda: self.drop_confirm(answer=True))
        view = c["view"]
        rect = self._put(view, v, x, y)
        inside = K.contains(rect, pointer)
        KC.confirm_hover(c, inside, t)
        view.remaining = KC.confirm_remaining(c, t)
        view.hovering = inside
        view.setNeedsDisplay_(True)
        if view.remaining <= 0:
            self.drop_confirm(answer=False, timeout=True)     # time-out means no
        return rect

    def _place_stop(self, v, x, y):
        if self.stop_view is None:
            self.stop_view = stop_pill(self.status_text or "Working", lambda: companion_io.emit({"event": "stop"}))
        self.stop_view.setHidden_(False)
        return self._put(self.stop_view, v, x, y)

    def _place_notice(self, v, x, y, t):
        n = self.notice
        if n["view"] is None:
            n["view"] = notice_view(n["text"])
        left = n["until"] - t
        n["view"].alpha = max(0.0, min(1.0, left / 0.45))
        n["view"].setNeedsDisplay_(True)
        self._put(n["view"], v, x, y)
        if left <= 0:
            self._drop_notice()

    def _place_bubble(self, v, anchor, t):
        text, style, start = self.bubble["text"], self.bubble["style"], self.bubble["start"]
        if KC.bubble_expired(text, style, start, t) or self.cursor.opacity < 0.05:
            self.drop_bubble()
            return
        if self.bubble["view"] is None:
            self.bubble["view"] = bubble_view(text, style)
        view = self.bubble["view"]
        w = view.frame().size.width
        sx, _sy, sw, _sh = v.rect
        right_fits = anchor[0] + 30 + w <= sx + sw - 6
        view.tail_left = right_fits           # beside the cursor: on its right when it fits, else on its left
        view.shown = text[:KC.bubble_visible(text, style, start, t)]
        view.alpha = KC.bubble_opacity(text, style, start, t)
        view.setNeedsDisplay_(True)
        self._put(view, v, anchor[0] + 30 if right_fits else anchor[0] - 12 - w, anchor[1] - 6)
