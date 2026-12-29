"""The model's drawings as Core Animation layers: shapes, labels, steps, the line from a card to its subject and the
close button. The same code draws the live overlay and the offscreen draw-shots."""
from __future__ import annotations

import math

import Quartz
from AppKit import NSGraphicsContext, NSImage
from Foundation import NSMakeRect
from Quartz import CAKeyframeAnimation, CALayer, CAShapeLayer

from novakit.ui.overlay import accessibility, paint
from novakit.ui.overlay import drawkit as K
from novakit.ui.overlay import drawkit_cards as KC
from novakit.ui.overlay.paint import BLACK, WHITE, anim, cg, scaled


def color_of(spec):
    return K.rgba(spec.get("color")) or K.DEFAULT_INK


# ---- symbols, the Nova mark and label pills -------------------------------------------------------------
def symbol_image(name, size=14.0, tint=WHITE, scale=2.0):
    """An SF Symbol drawn in one colour into a bitmap (CGImage): works live and in offscreen renders,
    which ignore layer masks."""
    try:
        img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)
        if img is None:
            return None
        sw, sh = img.size().width, img.size().height
        k = size / max(sw, sh, 1.0)
        pw, ph = max(1, int(round(sw * k * scale))), max(1, int(round(sh * k * scale)))
        cs = Quartz.CGColorSpaceCreateDeviceRGB()
        ctx = Quartz.CGBitmapContextCreate(None, pw, ph, 8, 0, cs, Quartz.kCGImageAlphaPremultipliedLast)
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithCGContext_flipped_(ctx, False))
        img.drawInRect_(NSMakeRect(0, 0, pw, ph))
        NSGraphicsContext.restoreGraphicsState()
        Quartz.CGContextSetBlendMode(ctx, Quartz.kCGBlendModeSourceIn)    # keep the shape, take the tint
        Quartz.CGContextSetRGBFillColor(ctx, *tint)
        Quartz.CGContextFillRect(ctx, ((0, 0), (pw, ph)))
        return Quartz.CGBitmapContextCreateImage(ctx)
    except Exception:
        return None


def icon_layer(name, x, y, size, tint, scale):
    img = symbol_image(name, size, tint, scale)
    if img is None:
        return None
    layer = scaled(CALayer.layer(), scale)
    layer.setFrame_(((x, y), (size, size)))
    layer.setContents_(img)
    layer.setContentsGravity_("resizeAspect")
    return layer


def nova_mark(cx, cy, disc, ink, scale):
    """The Nova mark: a small disc with an "N", the same on every drawn word, so no drawn word passes for
    the system's or another app's."""
    d = K.MARK
    mark = scaled(CALayer.layer(), scale)
    mark.setFrame_(((cx - d / 2, cy - d / 2), (d, d)))
    mark.setCornerRadius_(d / 2)
    mark.setBackgroundColor_(cg(disc))
    mark.addSublayer_(paint.text_layer("N", 9.5, ink, scale, paint.HEAVY, 0, 0.5, d, d, "center"))
    return mark


def label_pill(text, icon, anchor, color, scale):
    """A label pill: its top centre at anchor (local points)."""
    x, y, w, h = KC.label_rect(text, icon, anchor, paint.measure)
    contrast = accessibility.increase_contrast()
    g = scaled(CALayer.layer(), scale)
    g.setFrame_(((x, y), (w, h)))
    bg = scaled(CAShapeLayer.layer(), scale)
    path = Quartz.CGPathCreateWithRoundedRect(((0, 0), (w, h)), h / 2, h / 2, None)
    bg.setPath_(path)
    bg.setFillColor_(cg(color, 1.0))
    bg.setStrokeColor_(cg(WHITE, 1.0 if contrast else 0.85))
    bg.setLineWidth_(1.5 if contrast else 1.0)
    bg.setShadowColor_(cg(BLACK))
    bg.setShadowOpacity_(0.25)
    bg.setShadowRadius_(4)
    bg.setShadowOffset_((0, -2))
    bg.setShadowPath_(path)
    g.addSublayer_(bg)
    g.addSublayer_(nova_mark(8 + K.MARK / 2, h / 2, WHITE, color, scale))
    tx = 8 + K.MARK_SPAN + 2
    if icon:
        symbol = icon_layer(icon, tx, h / 2 - 7, 14, WHITE, scale)
        if symbol is not None:
            g.addSublayer_(symbol)
        tx += 18
    tw, th = paint.measure(text, 12.5, 280)
    g.addSublayer_(paint.text_layer(text, 12.5, WHITE, scale, x=tx, y=(h - th) / 2 - 0.5, w=tw + 2, h=th + 1))
    return g


# ---- strokes ------------------------------------------------------------------------------------------
def shape_path(spec, place, ox, oy):
    """The stroked path (local points) of a shape, as Freefall's DrawItem.path."""
    shape = spec["shape"]
    x, y, w, h = place["rect"]
    if shape in ("box", "highlight"):
        r = min(8.0, min(w, h) / 3)
        return Quartz.CGPathCreateWithRoundedRect(((x + ox, y + oy), (w, h)), r, r, None)
    if shape in ("circle", "ellipse"):
        return paint.cg_path([(a + ox, b + oy) for a, b in K.path_points(spec, place)], closed=True)
    pts = [(a + ox, b + oy) for a, b in place["points"]]
    if len(pts) < 2:
        return None
    p = Quartz.CGPathCreateMutable()
    Quartz.CGPathMoveToPoint(p, None, *pts[0])
    if shape == "line":
        Quartz.CGPathAddLineToPoint(p, None, *pts[-1])
    elif shape == "arrow":
        c = K.arrow_control(pts[0], pts[-1], bool(spec.get("straight")))
        if c:
            Quartz.CGPathAddQuadCurveToPoint(p, None, c[0], c[1], *pts[-1])
        else:
            Quartz.CGPathAddLineToPoint(p, None, *pts[-1])
    else:
        for c1, c2, end in K.smooth_segments(pts):
            Quartz.CGPathAddCurveToPoint(p, None, c1[0], c1[1], c2[0], c2[1], end[0], end[1])
    return p


def stroke_layer(path, color, width, scale, alpha=1.0, glow=False):
    s = scaled(CAShapeLayer.layer(), scale)
    s.setPath_(path)
    s.setFillColor_(None)
    s.setStrokeColor_(cg(color, color[3] * alpha))
    s.setLineWidth_(width)
    s.setLineCap_("round")
    s.setLineJoin_("round")
    if glow:
        s.setShadowColor_(cg(color))
        s.setShadowOpacity_(0.55)
        s.setShadowRadius_(5)
        s.setShadowOffset_((0, 0))
    return s


# ---- one drawing ----------------------------------------------------------------------------------------
def item_layer(item, vrect, scale, animate):
    """Every layer of one drawing on one display (vrect, global points). Pure in its inputs, so the live
    overlay and the offscreen draw-shots show the same thing."""
    return _ItemLayers(item, vrect, scale, animate).build()


class _ItemLayers:
    def __init__(self, item, vrect, scale, animate):
        self.item, self.vrect, self.scale = item, vrect, scale
        self.spec, self.place = item["spec"], item["place"]
        self.ox, self.oy = -vrect[0], -vrect[1]
        self.color = color_of(self.spec)
        self.draw_time = item["draw_time"]
        self.delay = max(0.0, item["start"] - paint.now()) if animate else 0.0
        self.animate = animate and not accessibility.reduce_motion()
        self.group = scaled(CALayer.layer(), scale)
        self.group.setFrame_(((0, 0), (vrect[2], vrect[3])))

    def build(self):
        shape = self.spec["shape"]
        if shape == "step":
            self._step()
        elif shape == "label":
            self.group.addSublayer_(self._pill(self.spec.get("text") or "", self.spec.get("icon"), self.place["anchor"]))
        elif shape == "text":
            self._text()
        elif shape in K.PATHS:
            path = shape_path(self.spec, self.place, self.ox, self.oy)
            if path is None:
                return self.group
            self._path(path)
        if self.animate:
            self.group.addAnimation_forKey_(anim("opacity", 0.0, 1.0, K.FADE_IN, self.delay), "fadein")
        return self.group

    def _local(self, p):
        return (p[0] + self.ox, p[1] + self.oy)

    def _pill(self, text, icon, at):
        return label_pill(text, icon, self._local(at), self.color, self.scale)

    def _appear(self, layer, dur, delay):
        """Fade a part in, delay seconds after the drawing starts."""
        if self.animate:
            layer.addAnimation_forKey_(anim("opacity", 0.0, 1.0, dur, self.delay + delay), "in")

    def _step(self):
        """A numbered badge, with a label beside it."""
        spec, dt = self.spec, self.draw_time
        ax, ay = self._local(self.place["anchor"])
        d = K.BADGE
        badge = scaled(CALayer.layer(), self.scale)
        badge.setFrame_(((ax - d / 2, ay - d / 2), (d, d)))
        badge.setCornerRadius_(d / 2)
        badge.setBackgroundColor_(cg(self.color, 1.0))
        badge.setBorderColor_(cg(WHITE))
        badge.setBorderWidth_(2)
        badge.setShadowColor_(cg(BLACK))
        badge.setShadowOpacity_(0.3)
        badge.setShadowRadius_(4)
        badge.setShadowOffset_((0, -2))
        badge.addSublayer_(paint.text_layer(str(int(spec.get("step") or 1)), 13, WHITE, self.scale, paint.BOLD,
                                            0, (d - 17) / 2, d, 18, "center"))
        if self.animate:
            pop = CAKeyframeAnimation.animationWithKeyPath_("transform.scale")
            pop.setValues_([0.6, 1.08, 1.0])
            pop.setKeyTimes_([0.0, 0.7, 1.0])
            pop.setDuration_(dt)
            pop.setBeginTime_(paint.now() + self.delay)
            pop.setFillMode_("both")
            badge.addAnimation_forKey_(pop, "pop")
        self.group.addSublayer_(badge)
        if spec.get("text"):
            at = KC.label_anchor(self.item, self.vrect, paint.measure)
            if spec.get("icon"):
                at = (at[0] + 9, at[1])
            label = self._pill(spec["text"], spec.get("icon"), at)
            self._appear(label, dt * 0.5, dt * 0.5)
            self.group.addSublayer_(label)

    def _text(self):
        """Words on their own, after the Nova mark."""
        text = self.spec.get("text") or ""
        ax, ay = self._local(self.place["anchor"])
        self.group.addSublayer_(nova_mark(ax + K.MARK / 2, ay, self.color, WHITE, self.scale))
        tw, th = paint.measure(text, 15.0, 1000.0)
        words = paint.text_layer(text, 15, self.color, self.scale, x=ax + K.MARK_SPAN, y=ay - th / 2, w=tw + 2, h=th + 1)
        words.setShadowColor_(cg(BLACK))
        words.setShadowOpacity_(0.55)
        words.setShadowRadius_(2)
        words.setShadowOffset_((0, 0))
        self.group.addSublayer_(words)

    def _path(self, path):
        """A stroked shape: its lines, a box's light fill, an arrow's head, then the label."""
        spec, dt = self.spec, self.draw_time
        shape = spec["shape"]
        width = K.line_width(spec)
        ink = shape in ("stroke", "pen", "marker")
        for line in self._lines(path, width):
            if self.animate:
                line.addAnimation_forKey_(anim("strokeEnd", 0.0, 1.0, dt, self.delay, paint.LINEAR if ink else paint.EASE_OUT),
                                          "draw")
            self.group.addSublayer_(line)
        if shape in ("box", "highlight"):
            fill = scaled(CAShapeLayer.layer(), self.scale)
            fill.setPath_(path)
            fill.setFillColor_(cg(self.color, 0.08))
            self._appear(fill, 0.15, dt)
            self.group.insertSublayer_atIndex_(fill, 0)
        if shape == "arrow" and len(self.place["points"]) >= 2:
            head = self._arrow_head(width)
            self._appear(head, dt * 0.2, dt * 0.8)
            self.group.addSublayer_(head)
        if spec.get("text"):
            label = self._pill(spec["text"], None, KC.label_anchor(self.item, self.vrect, paint.measure))
            self._appear(label, dt * 0.4, dt * 0.6)
            self.group.addSublayer_(label)

    def _lines(self, path, width):
        if self.spec["shape"] == "marker":
            return [stroke_layer(path, self.color, width, self.scale, 0.38)]
        lines = [stroke_layer(path, self.color, width + 5, self.scale, 0.0, glow=True),      # soft glow
                 stroke_layer(path, BLACK, width + 2.5, self.scale, 0.28),                   # halo for light pages
                 stroke_layer(path, self.color, width, self.scale)]
        if accessibility.increase_contrast():
            lines.insert(2, stroke_layer(path, BLACK, width + 4, self.scale, 0.5))
        return lines

    def _arrow_head(self, width):
        a, b = self._local(self.place["points"][0]), self._local(self.place["points"][-1])
        c = K.arrow_control(a, b, bool(self.spec.get("straight")))
        left, right = K.head_corners(b, K.head_angle(a, b, c), K.head_size(width))
        head = scaled(CAShapeLayer.layer(), self.scale)
        head.setPath_(paint.cg_path([b, left, right], closed=True))
        head.setFillColor_(cg(self.color))
        head.setStrokeColor_(cg(BLACK, 0.28))
        head.setLineWidth_(2.5)
        head.setLineJoin_("round")
        return head


# ---- around a drawing -----------------------------------------------------------------------------------
def connector_layer(item, card, vrect, scale):
    """A thin dashed line from a card to what it is about."""
    place = item["place"]
    ox, oy = -vrect[0], -vrect[1]
    target = place["rect"] if item.get("on_element") else (place["anchor"][0], place["anchor"][1], 0, 0)
    target_centre = (target[0] + target[2] / 2, target[1] + target[3] / 2)
    frm = K.edge_point(card, target_centre, (card[0] + card[2] / 2, card[1] + card[3] / 2))
    to = K.edge_point(K.inset(target, -4, -4), frm, target_centre)
    if math.hypot(to[0] - frm[0], to[1] - frm[1]) <= 12:
        return None
    color = color_of(item["spec"])
    line = stroke_layer(paint.cg_path([(frm[0] + ox, frm[1] + oy), (to[0] + ox, to[1] + oy)]), color, 1.5, scale, 0.8)
    line.setLineDashPattern_([4, 4])
    g = scaled(CALayer.layer(), scale)
    g.setFrame_(((0, 0), (vrect[2], vrect[3])))
    g.addSublayer_(line)
    dot = scaled(CALayer.layer(), scale)
    dot.setFrame_(((to[0] + ox - 3, to[1] + oy - 3), (6, 6)))
    dot.setCornerRadius_(3)
    dot.setBackgroundColor_(cg(color))
    g.addSublayer_(dot)
    return g


def close_layer(r, vrect, scale):
    """The round close button, at r (global points)."""
    x, y, w, h = r[0] - vrect[0], r[1] - vrect[1], r[2], r[3]
    disc = scaled(CAShapeLayer.layer(), scale)
    disc.setPath_(Quartz.CGPathCreateWithEllipseInRect(((x, y), (w, h)), None))
    disc.setFillColor_(cg((0.98, 0.98, 0.99, 0.95)))
    disc.setStrokeColor_(cg(BLACK, 0.15))
    disc.setLineWidth_(0.5)
    disc.setShadowColor_(cg(BLACK))
    disc.setShadowOpacity_(0.3)
    disc.setShadowRadius_(3)
    disc.setShadowOffset_((0, -1))
    i = 5.5
    p = Quartz.CGPathCreateMutable()
    Quartz.CGPathMoveToPoint(p, None, x + i, y + i)
    Quartz.CGPathAddLineToPoint(p, None, x + w - i, y + h - i)
    Quartz.CGPathMoveToPoint(p, None, x + w - i, y + i)
    Quartz.CGPathAddLineToPoint(p, None, x + i, y + h - i)
    cross = scaled(CAShapeLayer.layer(), scale)
    cross.setPath_(p)
    cross.setStrokeColor_(cg(BLACK, 0.8))
    cross.setLineWidth_(1.6)
    cross.setLineCap_("round")
    disc.addSublayer_(cross)
    return disc
