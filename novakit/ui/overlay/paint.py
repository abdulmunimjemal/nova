"""The small pieces all of the companion's layers and views are built from: colours, type, animations, and the base
views (a top-left view and a capsule button)."""
from __future__ import annotations

import math
from contextlib import contextmanager

import objc
import Quartz
from AppKit import (
    NSAttributedString, NSBezierPath, NSColor, NSFont, NSFontAttributeName, NSForegroundColorAttributeName, NSView,
)
from Foundation import NSMakeRect, NSMakeSize
from Quartz import CABasicAnimation, CAMediaTimingFunction, CATextLayer, CATransaction

from novakit.ui.overlay import accessibility, companion_io

try:
    from AppKit import NSFontWeightBold, NSFontWeightHeavy, NSFontWeightMedium, NSFontWeightSemibold
except ImportError:  # pragma: no cover
    NSFontWeightSemibold, NSFontWeightBold, NSFontWeightHeavy, NSFontWeightMedium = 0.3, 0.4, 0.56, 0.23

REGULAR, MEDIUM, SEMIBOLD = 0.0, NSFontWeightMedium, NSFontWeightSemibold
BOLD, HEAVY = NSFontWeightBold, NSFontWeightHeavy

# Colours are (red, green, blue, alpha), 0 to 1. cg() and ns() turn them into what layers and views take.
WHITE = (1.0, 1.0, 1.0, 1.0)
BLACK = (0.0, 0.0, 0.0, 1.0)
GLASS = (30 / 255, 24 / 255, 62 / 255, 0.94)     # Nova's dark lavender glass
TEXT = (246 / 255, 243 / 255, 1.0, 1.0)
TEXT2 = (205 / 255, 198 / 255, 240 / 255, 1.0)   # quieter text

EASE_IN = CAMediaTimingFunction.functionWithName_("easeIn")
EASE_OUT = CAMediaTimingFunction.functionWithName_("easeOut")
EASE_IN_OUT = CAMediaTimingFunction.functionWithName_("easeInEaseOut")
LINEAR = CAMediaTimingFunction.functionWithName_("linear")


def now():
    """The clock layers animate on."""
    return Quartz.CACurrentMediaTime()


# ---- colours ------------------------------------------------------------------------------------------
def cg(color, alpha=None):
    r, g, b, a = color
    return Quartz.CGColorCreateGenericRGB(r, g, b, a if alpha is None else alpha)


def ns(color, alpha=None):
    r, g, b, a = color
    return NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, a if alpha is None else alpha)


def glass():
    """The card and pill background: solid when the user asked for less transparency or more contrast."""
    solid = accessibility.reduce_transparency() or accessibility.increase_contrast()
    return (GLASS[0], GLASS[1], GLASS[2], 1.0 if solid else GLASS[3])


# ---- type ---------------------------------------------------------------------------------------------
def font(size, weight=SEMIBOLD):
    return NSFont.systemFontOfSize_weight_(size, weight)


def styled(text, font_, color):
    """Text in one font and one NSColor, ready to draw."""
    return NSAttributedString.alloc().initWithString_attributes_(
        text, {NSFontAttributeName: font_, NSForegroundColorAttributeName: color})


def measure(text, size=12.5, width=1000.0):
    """drawkit's measure: real text size (labels semibold, card and answer text regular)."""
    weight = SEMIBOLD if size >= 15 or width >= 280 else REGULAR
    s = NSAttributedString.alloc().initWithString_attributes_(str(text), {NSFontAttributeName: font(size, weight)})
    r = s.boundingRectWithSize_options_(NSMakeSize(width, 4000), 1 | 2)  # line fragment origin + font leading
    return (math.ceil(r.size.width), math.ceil(r.size.height))


# ---- layers -------------------------------------------------------------------------------------------
def scaled(layer, scale):
    layer.setContentsScale_(scale)
    return layer


def text_layer(text, size, color, scale, weight=SEMIBOLD, x=0.0, y=0.0, w=None, h=None, align="left"):
    layer = scaled(CATextLayer.layer(), scale)
    layer.setString_(text)
    layer.setFont_(font(size, weight))
    layer.setFontSize_(size)
    layer.setForegroundColor_(cg(color))
    layer.setAlignmentMode_(align)
    tw, th = measure(text, size, 2000)
    layer.setFrame_(((x, y), (w if w is not None else tw + 2, h if h is not None else th + 1)))
    return layer


def cg_path(points, closed=False):
    p = Quartz.CGPathCreateMutable()
    for i, (x, y) in enumerate(points):
        (Quartz.CGPathMoveToPoint if i == 0 else Quartz.CGPathAddLineToPoint)(p, None, x, y)
    if closed:
        Quartz.CGPathCloseSubpath(p)
    return p


def anim(key, frm, to, dur, delay=0.0, timing=None, fill=True):
    """fill: hold the first value before the start and the last one after the end."""
    a = CABasicAnimation.animationWithKeyPath_(key)
    a.setFromValue_(frm)
    a.setToValue_(to)
    a.setDuration_(max(0.001, dur))
    if delay:
        a.setBeginTime_(now() + delay)
    a.setTimingFunction_(timing or EASE_OUT)
    if fill:
        a.setFillMode_("both")
        a.setRemovedOnCompletion_(False)
    return a


def endless(key, frm, to, dur, delay=0.0):
    """There and back, for ever."""
    a = anim(key, frm, to, dur, delay=delay, timing=EASE_IN_OUT, fill=False)
    a.setAutoreverses_(True)
    a.setRepeatCount_(1e9)
    return a


@contextmanager
def at_once():
    """Layer changes inside take effect at once, without Core Animation's own fade."""
    CATransaction.begin()
    CATransaction.setDisableActions_(True)
    try:
        yield
    finally:
        CATransaction.commit()


# ---- base views (drawn in drawRect so offscreen renders match the live overlay) -------------------------
def rounded(rect, radius):
    return NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(rect, radius, radius)


def capsule(rect):
    return rounded(rect, rect.size.height / 2)


def fill_glass(path):
    """Fill a card or pill with the dark glass and draw its thin light edge."""
    ns(glass()).setFill()
    path.fill()
    contrast = accessibility.increase_contrast()
    NSColor.colorWithWhite_alpha_(1.0, 0.5 if contrast else 0.18).setStroke()
    path.setLineWidth_(1.0 if contrast else 0.5)
    path.stroke()


class FlippedView(NSView):
    """Top-left coordinates, like everything the companion places."""

    def isFlipped(self):
        return True

    def acceptsFirstMouse_(self, _event):
        return True


class TapView(FlippedView):
    """A small capsule button: plain AppKit drawing and a click, no cell. Accessible as a button. Made by tap()."""

    def drawRect_(self, _r):
        b = self.bounds()
        if self.filled:
            NSColor.colorWithWhite_alpha_(1.0, 0.10).setFill()
            capsule(b).fill()
        s = styled(self.title, font(11.5, MEDIUM), ns(self.color))
        size = s.size()
        s.drawAtPoint_(((b.size.width - size.width) / 2, (b.size.height - size.height) / 2))

    def mouseDown_(self, _event):
        self.press()

    @objc.python_method
    def press(self):
        if self.action:
            try:
                self.action()
            except Exception as exc:
                companion_io.log("tap error", exc)

    def isAccessibilityElement(self):
        return True

    def accessibilityRole(self):
        return "AXButton"

    def accessibilityLabel(self):
        return self.help or self.title

    def accessibilityPerformPress(self):
        self.press()
        return True


def tap(title, help_, action, x, y, w=None, h=22.0, filled=True, color=TEXT):
    tw = measure(title, 11.5, 1000)[0]
    v = TapView.alloc().initWithFrame_(NSMakeRect(x, y, w or tw + 18, h))
    v.title, v.help, v.action, v.filled, v.color = title, help_, action, filled, color
    return v
