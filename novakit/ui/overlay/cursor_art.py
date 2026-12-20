"""What the companion's cursor looks like, as Core Animation layers: Nova's arrow with its little face, the label
pill, the trail, the click ripple, the typing caret, and the cursor's own marks (Guide's step box, circle and arrow)."""
from __future__ import annotations

import math

import Quartz
from AppKit import NSAttributedString, NSFontAttributeName
from Quartz import CAGradientLayer, CALayer, CAShapeLayer, CATextLayer

from novakit.ui.overlay import accessibility, geometry, paint
from novakit.ui.overlay.paint import anim, cg_path, scaled

TRAIL_DOTS = 7


def rgba(r, g, b, a=1.0):
    return Quartz.CGColorCreateGenericRGB(r / 255.0, g / 255.0, b / 255.0, a)


LAV = rgba(157, 140, 251)
LAV_GLOW = rgba(159, 134, 255)
INK = rgba(139, 120, 246)
WHITE = rgba(255, 255, 255)
STAR = rgba(255, 226, 122)
LABEL_FONT = paint.font(12.0)


# ---- the arrow ------------------------------------------------------------------------------------------------
# Tip at (0, 0), pointing up-left. A chunky arrowhead with soft corners, a little face and a twinkling star: Nova
# in cursor form.
ARROW = [(0.0, 0.0), (0.0, 21.0), (5.6, 16.4), (9.2, 24.2), (12.6, 22.7), (9.1, 15.2), (16.0, 15.0)]


def make_cursor(scale):
    """(cursor, art): the layer that is moved and faded, and the art inside it, which tilts and squashes around
    the tip."""
    cursor = scaled(CALayer.layer(), scale)
    cursor.setBounds_(((0, 0), (0, 0)))
    cursor.setAnchorPoint_((0, 0))
    art = scaled(CALayer.layer(), scale)
    art.setBounds_(((0, 0), (0, 0)))
    art.setAnchorPoint_((0, 0))
    cursor.addSublayer_(art)
    shape = cg_path(ARROW, closed=True)
    for part in (_glow(shape, scale), _rim(shape, scale), _body(shape, scale), _shine(scale), _face(scale), _star(scale)):
        art.addSublayer_(part)
    return cursor, art


def _glow(shape, scale):
    glow = scaled(CAShapeLayer.layer(), scale)
    glow.setPath_(shape)
    glow.setFillColor_(LAV)
    glow.setStrokeColor_(LAV)
    glow.setLineWidth_(5.0)
    glow.setLineJoin_("round")
    glow.setShadowColor_(LAV_GLOW)
    glow.setShadowOpacity_(0.95)
    glow.setShadowRadius_(9.0)
    glow.setShadowOffset_((0, 0))
    glow.setOpacity_(0.55)
    return glow


def _rim(shape, scale):
    """The white rim under the body: it rounds every corner."""
    rim = scaled(CAShapeLayer.layer(), scale)
    rim.setPath_(shape)
    rim.setFillColor_(WHITE)
    rim.setStrokeColor_(WHITE)
    rim.setLineWidth_(4.2)
    rim.setLineJoin_("round")
    rim.setShadowColor_(rgba(40, 20, 110))
    rim.setShadowOpacity_(0.38)
    rim.setShadowRadius_(2.5)
    rim.setShadowOffset_((0, 1.5))
    return rim


def _body(shape, scale):
    body = scaled(CAGradientLayer.layer(), scale)
    body.setFrame_(((-2, -2), (20, 28)))
    body.setColors_([rgba(251, 248, 255), rgba(206, 194, 255), rgba(150, 132, 250), rgba(112, 92, 232)])
    body.setLocations_([0.0, 0.25, 0.65, 1.0])
    body.setStartPoint_((0.1, 0.0))
    body.setEndPoint_((0.75, 1.0))
    mask = scaled(CAShapeLayer.layer(), scale)
    mask.setPath_(shape)
    mask.setFillColor_(WHITE)
    mask.setStrokeColor_(WHITE)
    mask.setLineWidth_(1.6)
    mask.setLineJoin_("round")
    mask.setPosition_((2, 2))
    mask.setAnchorPoint_((0, 0))
    body.setMask_(mask)
    return body


def _shine(scale):
    shine = scaled(CAShapeLayer.layer(), scale)
    shine.setPath_(cg_path([(2.0, 4.5), (2.0, 11.0)]))
    shine.setStrokeColor_(rgba(255, 255, 255, 0.85))
    shine.setLineWidth_(1.6)
    shine.setLineCap_("round")
    return shine


def _face(scale):
    """Two eyes and two rosy cheeks."""
    face = scaled(CALayer.layer(), scale)

    def spot(at, size, radius, color):
        s = scaled(CALayer.layer(), scale)
        s.setBounds_(((0, 0), size))
        s.setPosition_(at)
        s.setCornerRadius_(radius)
        s.setBackgroundColor_(color)
        face.addSublayer_(s)

    for at in ((4.2, 11.6), (8.3, 12.0)):
        spot(at, (2.4, 3.0), 1.2, rgba(36, 26, 90))
    for at in ((2.6, 14.6), (10.2, 14.9)):
        spot(at, (2.6, 1.6), 0.8, rgba(255, 140, 182, 0.75))
    return face


def _star(scale):
    k = 3.6
    p = Quartz.CGPathCreateMutable()
    Quartz.CGPathMoveToPoint(p, None, 0, -k)
    for (cx, cy), (x, y) in (((0.25 * k, -0.25 * k), (k, 0)), ((0.25 * k, 0.25 * k), (0, k)),
                             ((-0.25 * k, 0.25 * k), (-k, 0)), ((-0.25 * k, -0.25 * k), (0, -k))):
        Quartz.CGPathAddQuadCurveToPoint(p, None, cx, cy, x, y)
    star = scaled(CAShapeLayer.layer(), scale)
    star.setPath_(p)
    star.setFillColor_(STAR)
    star.setStrokeColor_(rgba(255, 246, 207))
    star.setLineWidth_(0.5)
    star.setPosition_((15.5, 5.0))
    star.setShadowColor_(STAR)
    star.setShadowOpacity_(0.9)
    star.setShadowRadius_(3.0)
    star.setShadowOffset_((0, 0))
    star.addAnimation_forKey_(paint.endless("transform.scale", 0.75, 1.15, 0.7), "twinkle")
    star.addAnimation_forKey_(paint.endless("transform.rotation.z", 0.0, math.pi / 2, 2.8), "spin")
    return star


# ---- around the arrow -------------------------------------------------------------------------------------
def make_label(text, scale):
    """Dark rounded pill with a lavender dot: the companion's own label. Returns (layer, w, h)."""
    size = NSAttributedString.alloc().initWithString_attributes_(text, {NSFontAttributeName: LABEL_FONT}).size()
    tw, th = math.ceil(size.width), math.ceil(size.height)
    h = 24.0
    w = tw + 30.0
    contrast = accessibility.increase_contrast()
    solid = accessibility.reduce_transparency() or contrast
    pill = scaled(CALayer.layer(), scale)
    pill.setAnchorPoint_((0, 0))
    pill.setBounds_(((0, 0), (w, h)))
    pill.setBackgroundColor_(rgba(30, 24, 62, 1.0 if solid else 0.90))
    pill.setCornerRadius_(h / 2)
    pill.setBorderWidth_(1.0)
    pill.setBorderColor_(rgba(255, 255, 255, 0.5 if contrast else 0.18))
    pill.setShadowColor_(rgba(20, 10, 60))
    pill.setShadowOpacity_(0.35)
    pill.setShadowRadius_(6.0)
    pill.setShadowOffset_((0, 2))
    pill.setShadowPath_(Quartz.CGPathCreateWithRoundedRect(((0, 0), (w, h)), h / 2, h / 2, None))
    dot = scaled(CAGradientLayer.layer(), scale)
    dot.setFrame_(((10.0, h / 2 - 3.5), (7.0, 7.0)))
    dot.setCornerRadius_(3.5)
    dot.setColors_([rgba(212, 200, 255), LAV])
    dot.setStartPoint_((0, 0))
    dot.setEndPoint_((1, 1))
    pill.addSublayer_(dot)
    words = scaled(CATextLayer.layer(), scale)
    words.setString_(text)
    words.setFont_(LABEL_FONT)
    words.setFontSize_(12.0)
    words.setForegroundColor_(rgba(246, 243, 255))
    words.setAlignmentMode_("left")
    words.setTruncationMode_("end")
    words.setFrame_(((22.0, (h - th) / 2 - 0.5), (tw + 2, th + 1)))
    pill.addSublayer_(words)
    return pill, w, h


def make_trail(scale):
    """The dots behind a flying cursor, the biggest first, all hidden."""
    dots = []
    for i in range(TRAIL_DOTS):
        size = 7.0 - 5.0 * i / max(1, TRAIL_DOTS - 1)
        dot = scaled(CALayer.layer(), scale)
        dot.setBounds_(((0, 0), (size, size)))
        dot.setCornerRadius_(size / 2)
        dot.setBackgroundColor_(rgba(184, 168, 255))
        dot.setOpacity_(0)
        dots.append(dot)
    return dots


def ripple_rings(at, scale):
    """The two rings of a click at this local point, already growing and fading."""
    size = 30.0
    rings = []
    for fill, color, width, delay in ((rgba(157, 140, 251, 0.18), INK, 2.4, 0.0), (None, LAV, 1.6, 0.09)):
        ring = scaled(CAShapeLayer.layer(), scale)
        ring.setBounds_(((0, 0), (size, size)))
        ring.setPosition_(at)
        ring.setPath_(Quartz.CGPathCreateWithEllipseInRect(((0, 0), (size, size)), None))
        ring.setFillColor_(fill)
        ring.setStrokeColor_(color)
        ring.setLineWidth_(width)
        ring.setShadowColor_(LAV_GLOW)
        ring.setShadowOpacity_(0.8)
        ring.setShadowRadius_(4.0)
        ring.setShadowOffset_((0, 0))
        ring.setOpacity_(0)
        ring.addAnimation_forKey_(anim("transform.scale", 0.25, 1.5, 0.5, delay=delay), "grow")
        ring.addAnimation_forKey_(anim("opacity", 0.95, 0.0, 0.5, delay=delay, timing=paint.EASE_IN), "fade")
        rings.append(ring)
    return rings


def make_caret(scale):
    """The glowing caret where Nova types."""
    caret = scaled(CALayer.layer(), scale)
    caret.setBounds_(((0, 0), (3.0, 20.0)))
    caret.setCornerRadius_(1.5)
    caret.setBackgroundColor_(INK)
    caret.setShadowColor_(LAV_GLOW)
    caret.setShadowOpacity_(1.0)
    caret.setShadowRadius_(6.0)
    caret.setShadowOffset_((0, 0))
    if not accessibility.reduce_motion():
        caret.addAnimation_forKey_(paint.endless("opacity", 1.0, 0.25, 0.42), "blink")
    return caret


# ---- the cursor's own marks ---------------------------------------------------------------------------------
def mark_layer(msg, vrect, scale, animate):
    """A step box, circle or arrow (the checked command) on the display with rect vrect; None when it is not near it."""
    x, y, w, h = _mark_bounds(msg)
    sx, sy, sw, sh = vrect
    pad = 120
    if x > sx + sw + pad or x + w < sx - pad or y > sy + sh + pad or y + h < sy - pad:
        return None
    g = scaled(CALayer.layer(), scale)
    g.setFrame_(((0, 0), (sw, sh)))
    draw = {"highlight": _mark_box, "circle": _mark_circle, "arrow": _mark_arrow}[msg["cmd"]]
    for layer in draw(msg, -sx, -sy, scale, animate and not accessibility.reduce_motion()):
        g.addSublayer_(layer)
    return g


def _mark_bounds(m):
    if m["cmd"] == "highlight":
        return m["x"], m["y"], m["w"], m["h"]
    if m["cmd"] == "circle":
        return m["x"] - m["r"], m["y"] - m["r"], 2 * m["r"], 2 * m["r"]
    return (min(m["x0"], m["x1"]), min(m["y0"], m["y1"]), abs(m["x1"] - m["x0"]), abs(m["y1"] - m["y0"]))


def _mark_stroke(path, width, scale):
    s = scaled(CAShapeLayer.layer(), scale)
    s.setPath_(path)
    s.setFillColor_(None)
    s.setStrokeColor_(INK)
    s.setLineWidth_(width + (1.0 if accessibility.increase_contrast() else 0.0))
    s.setLineCap_("round")
    s.setLineJoin_("round")
    s.setShadowColor_(LAV_GLOW)
    s.setShadowOpacity_(0.9)
    s.setShadowRadius_(6.0)
    s.setShadowOffset_((0, 0))
    return s


def _mark_box(m, ox, oy, scale, animate):
    pad = 4.0
    x, y = m["x"] + ox - pad, m["y"] + oy - pad
    w, h = m["w"] + 2 * pad, m["h"] + 2 * pad
    radius = min(10.0, h / 2, w / 2)
    path = Quartz.CGPathCreateWithRoundedRect(((x, y), (w, h)), radius, radius, None)
    fill = scaled(CAShapeLayer.layer(), scale)
    fill.setPath_(path)
    fill.setFillColor_(rgba(157, 140, 251, 0.16))
    edge = _mark_stroke(path, 2.5, scale)
    if animate:
        edge.addAnimation_forKey_(anim("strokeEnd", 0.0, 1.0, 0.32), "draw")
        fill.addAnimation_forKey_(anim("opacity", 0.0, 1.0, 0.25), "in")
        edge.addAnimation_forKey_(paint.endless("shadowRadius", 4.0, 10.0, 0.9, delay=0.35), "pulse")
    return fill, edge


def _mark_circle(m, ox, oy, scale, animate):
    pts = [(x + ox, y + oy) for x, y in geometry.circle_points(m["x"], m["y"], m["r"] + 6.0)]
    loop = _mark_stroke(cg_path(pts), 3.0, scale)
    if animate:
        loop.addAnimation_forKey_(anim("strokeEnd", 0.0, 1.0, 0.38, timing=paint.EASE_IN_OUT), "draw")
    return (loop,)


def _mark_arrow(m, ox, oy, scale, animate):
    x0, y0, x1, y1 = m["x0"], m["y0"], m["x1"], m["y1"]
    (cx, cy), angle = geometry.arrow_geometry(x0, y0, x1, y1)
    size = 13.0
    ex, ey = x1 - math.cos(angle) * size * 0.55, y1 - math.sin(angle) * size * 0.55
    p = Quartz.CGPathCreateMutable()
    Quartz.CGPathMoveToPoint(p, None, x0 + ox, y0 + oy)
    Quartz.CGPathAddQuadCurveToPoint(p, None, cx + ox, cy + oy, ex + ox, ey + oy)
    shaft = _mark_stroke(p, 3.2, scale)
    head = scaled(CAShapeLayer.layer(), scale)
    head.setPath_(cg_path([
        (x1 + ox, y1 + oy),
        (x1 + ox - math.cos(angle - 0.45) * size, y1 + oy - math.sin(angle - 0.45) * size),
        (x1 + ox - math.cos(angle + 0.45) * size, y1 + oy - math.sin(angle + 0.45) * size),
    ], closed=True))
    head.setFillColor_(INK)
    head.setStrokeColor_(INK)
    head.setLineWidth_(2.0)
    head.setLineJoin_("round")
    if animate:
        shaft.addAnimation_forKey_(anim("strokeEnd", 0.0, 1.0, 0.3), "draw")
        head.addAnimation_forKey_(anim("opacity", 0.0, 1.0, 0.1, delay=0.24), "in")
    return shaft, head
