"""Sample drawings rendered offscreen to PNG files, with the same code the live overlay uses (Freefall's offscreen
draw-shots). Creates no window, shows nothing, posts no input."""
from __future__ import annotations

import os

import Quartz
from AppKit import NSApplication, NSBitmapImageRep
from Quartz import CATextLayer

from novakit.ui.overlay import cards, drawing_layers, messages
from novakit.ui.overlay import drawkit as K

SAMPLE_SHOTS = {
    "shapes": [
        {"id": "d1", "shape": "box", "nums": [60, 60, 220, 90], "text": "Save button", "color": "red"},
        {"id": "d2", "shape": "circle", "nums": [420, 120, 50], "color": "blue"},
        {"id": "d3", "shape": "arrow", "nums": [120, 330, 300, 200], "text": "Start here"},
        {"id": "d4", "shape": "step", "nums": [520, 300], "step": 2, "text": "Then this"},
        {"id": "d5", "shape": "highlight", "nums": [60, 420, 260, 40], "color": "yellow"},
        {"id": "d6", "shape": "pen", "nums": [380, 420, 420, 380, 470, 440, 520, 390, 560, 430], "color": "green"},
        {"id": "d7", "shape": "label", "nums": [640, 80], "text": "Version 2.1", "icon": "star.fill"},
        {"id": "d8", "shape": "text", "nums": [620, 200], "text": "Fill this in last"},
        {"id": "d9", "shape": "line", "nums": [600, 480, 760, 520], "color": "orange", "width": 6},
    ],
    "cards": [
        {"id": "c1", "shape": "card", "nums": [120, 120], "text": "This field takes your work email, not the personal one."},
        {"id": "c2", "shape": "answer", "nums": [], "text": "## Steps\n1. Open **Settings**\n2. Pick `Privacy`\n- Then turn off *tracking*\n\nThat is all."},
    ],
}


def _render_layer(layer, ctx):
    """Render a top-left layer tree into a context already flipped to top-left points. On screen the
    flipped root keeps text and images upright; renderInContext does not, so text and image layers
    are turned upright for the render only."""
    def upright(lay):
        if isinstance(lay, CATextLayer) or (lay.contents() is not None):
            lay.setTransform_(Quartz.CATransform3DMakeScale(1, -1, 1))
        for sub in list(lay.sublayers() or []):
            upright(sub)
    upright(layer)
    layer.renderInContext_(ctx)


def _render_card(item, bounds, ctx):
    r = cards.card_rect(item, bounds)
    view = cards.make_card(item, r, {})
    b = view.bounds()
    rep = view.bitmapImageRepForCachingDisplayInRect_(b)
    view.cacheDisplayInRect_toBitmapImageRep_(b, rep)
    Quartz.CGContextSaveGState(ctx)
    Quartz.CGContextTranslateCTM(ctx, r[0], r[1] + b.size.height)
    Quartz.CGContextScaleCTM(ctx, 1, -1)
    Quartz.CGContextDrawImage(ctx, ((0, 0), (b.size.width, b.size.height)), rep.CGImage())
    Quartz.CGContextRestoreGState(ctx)
    return r


def _render_spec(raw, bounds, scale, ctx):
    spec = messages.clean_spec(raw)
    if spec is None:
        return
    w, h = bounds[2:]
    place = K.place(spec, bounds=bounds) or K.placement((w / 2, h / 2, 0, 0), anchor=(w / 2, h / 2))
    item = K.make_item(spec, place, 0.0, dtime=K.draw_time(spec, place))
    if spec["shape"] not in K.CARDS:
        _render_layer(drawing_layers.item_layer(item, bounds, scale, animate=False), ctx)
        return
    card = _render_card(item, bounds, ctx)
    connector = drawing_layers.connector_layer(item, card, bounds, scale) if spec.get("nums") else None
    if connector is not None:
        _render_layer(connector, ctx)


def draw_shots(out_dir, size=(900, 600), scale=2.0, shots=None):
    """One PNG per entry of shots ({name: [spec, ...]}). Returns the paths written."""
    NSApplication.sharedApplication().setActivationPolicy_(2)   # prohibited: no Dock icon, no windows
    os.makedirs(out_dir, exist_ok=True)
    w, h = float(size[0]), float(size[1])
    written = []
    for name, specs in (shots or SAMPLE_SHOTS).items():
        ctx = Quartz.CGBitmapContextCreate(None, int(w * scale), int(h * scale), 8, 0, Quartz.CGColorSpaceCreateDeviceRGB(),
                                           Quartz.kCGImageAlphaPremultipliedLast)
        Quartz.CGContextSetRGBFillColor(ctx, 0.96, 0.96, 0.97, 1.0)      # a light page under the drawings
        Quartz.CGContextFillRect(ctx, ((0, 0), (w * scale, h * scale)))
        Quartz.CGContextTranslateCTM(ctx, 0, h * scale)
        Quartz.CGContextScaleCTM(ctx, scale, -scale)                     # top-left points, like the overlay
        for raw in specs:
            _render_spec(raw, (0.0, 0.0, w, h), scale, ctx)
        path = os.path.join(out_dir, f"{name}.png")
        rep = NSBitmapImageRep.alloc().initWithCGImage_(Quartz.CGBitmapContextCreateImage(ctx))
        rep.representationUsingType_properties_(4, {}).writeToFile_atomically_(path, True)   # 4: PNG
        written.append(path)
    return written
