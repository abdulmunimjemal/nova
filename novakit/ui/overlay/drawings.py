"""The model's drawings on screen: adds, moves, fades and removes them, and handles the mouse on them (hover, a click
that dismisses, the right-click menu) and Esc. The rules about drawings are in drawkit.py; this is the live side."""
from __future__ import annotations

import Quartz
from AppKit import NSMenu, NSMenuItem, NSPasteboard, NSPasteboardTypeString
from Foundation import NSObject

from novakit.ui.overlay import accessibility, cards, companion_io, drawing_layers, paint
from novakit.ui.overlay import drawkit as K
from novakit.ui.overlay import drawkit_cards as KC
from novakit.ui.overlay.companion_io import log
from novakit.ui.overlay.paint import anim, now

ESC = 53                             # its key code
LEFT_DOWN, RIGHT_DOWN = 1, 3         # NSEventType
CONTROL_KEY = 1 << 18                # NSEventModifierFlagControl


class Actions(NSObject):
    """Target for menu items: tag -> python callable."""

    def fire_(self, sender):
        fn = self.fns.get(int(sender.tag()))
        if fn:
            try:
                fn()
            except Exception as exc:
                log("menu error", exc)


def _emit(kind, items, by):
    companion_io.emit({"event": "draw", "kind": kind, "ids": [it["id"] for it in items],
                       "names": [it["name"] for it in items if it.get("name")], "by": by})


class Drawings:
    def __init__(self, screens, cfg, cursor):
        self.screens, self.cfg, self.cursor = screens, cfg, cursor
        self.board = K.Board()
        self.layers = {}             # item id -> its layer on each display it touches
        self.card_views = {}         # item id -> NSView
        self.card_frames = {}        # item id -> global rect
        self.connectors = {}         # item id -> layer
        self.fading = set()
        self.hover = None            # the item id under the pointer
        self.close_layer = None      # its close button
        self.esc_down = False
        self.menu_target = Actions.alloc().init()
        self.menu_target.fns = {}

    # ---- commands ---------------------------------------------------------------------------------------
    def add(self, spec):
        if not self.cfg["drawing"]:
            return
        start = now()
        el = spec.get("el")
        rect = (el["x"], el["y"], el["w"], el["h"]) if el else None
        if rect:
            centre = (rect[0] + rect[2] / 2, rect[1] + rect[3] / 2)
        else:
            centre = (spec["nums"][0], spec["nums"][1]) if len(spec["nums"]) >= 2 else self.screens.pointer()
        place = K.place(spec, element=rect, bounds=self.screens.rect_at(*centre))
        if place is None:                      # an answer with no place: the display with the pointer
            p = self.screens.pointer()
            place = K.placement((p[0], p[1], 0, 0), anchor=p)
            spec = dict(spec, at_pointer=True)
        draw_time = K.draw_time(spec, place, KC.speed_factor(self.cfg["speed"]))
        item = K.make_item(spec, place, start, life=spec.get("life", K.LIFE), dtime=draw_time,
                           window=spec.get("window"), on_element=bool(el))
        try:
            evicted = self.board.add(item)
        except K.LimitError as e:
            log("draw refused", e)
            return
        for i in evicted:
            self._forget(i)
        if spec["shape"] in ("pen", "marker", "stroke") and not accessibility.reduce_motion():
            delay = self.cursor.start_trace(place["points"], draw_time)   # the ink starts when the cursor is there
            item["start"] += delay
            item["until"] += delay
        self._render(item, animate=True)
        if spec["shape"] == "answer":
            accessibility.announce("Nova's answer: " + (spec.get("text") or "")[:200])
        for v in self.screens.views:
            v.dshow()

    def move(self, i, el):
        """Its element is somewhere else now."""
        item = self.board.get(i)
        if item is None:
            return
        rect = (el["x"], el["y"], el["w"], el["h"])
        bounds = self.screens.rect_at(rect[0] + rect[2] / 2, rect[1] + rect[3] / 2)
        place = K.place(item["spec"], element=rect, bounds=bounds)
        if place is None:
            return
        item["spec"]["el"] = el
        item["place"] = place
        self._render(item, animate=False)

    def shift(self, i, dx, dy):
        """Its window moved: everything drawn on that window moves along."""
        item = self.board.get(i)
        if item is None:
            return
        window = item.get("window")
        if window is not None:
            self.board.move_window(window, dx, dy)
        else:
            item["place"] = K.offset(item["place"], dx, dy)
        for other in list(self.board.items):
            if other["id"] == i or (window is not None and other.get("window") == window):
                self._render(other, animate=False)

    def dismiss(self, i, by):
        item = self.board.dismiss(i)
        if item is not None:
            self._forget(i)
            _emit("dismissed", [item], by)

    def dismiss_window(self, window):
        gone = self.board.dismiss_window(window)
        for it in gone:
            self._forget(it["id"])
        if gone:
            _emit("dismissed", gone, "user")

    def erase(self, name=None, rect=None):
        for it in [self.board.erase_name(name)] if name else self.board.erase_touching(rect):
            if it is not None:
                self._forget(it["id"])

    def clear(self, by_user):
        items = list(self.board.items)
        self.board.clear()
        for it in items:
            self._unrender(it["id"])
        self._set_hover(None)
        if by_user and items:
            _emit("cleared", items, "user")

    def pause(self):
        self.cfg["drawing"] = False
        self.clear(False)
        companion_io.emit({"event": "draw", "kind": "paused", "by": "user"})

    def copy(self, text):
        pb = NSPasteboard.generalPasteboard()
        pb.clearContents()
        pb.setString_forType_(str(text).strip(), NSPasteboardTypeString)       # the answer as written

    def rebuilt(self):
        """The displays changed and their windows are new: draw everything again (the close button comes back
        on the next frame)."""
        self.close_layer = self.hover = None
        for it in self.board.items:
            self._render(it, animate=False)

    # ---- layers and cards -----------------------------------------------------------------------------------
    def _render(self, item, animate):
        """(Re)build an item's layers on every display it touches, or its card view."""
        self._unrender(item["id"])
        with paint.at_once():
            if item["spec"]["shape"] in K.CARDS:
                self._render_card(item, animate)
            else:
                self._render_layers(item, animate)

    def _render_card(self, item, animate):
        i, spec = item["id"], item["spec"]
        k = self.screens.index_at(*item["place"]["anchor"])
        if k is None:
            return
        v = self.screens.views[k]
        text = spec.get("text") or ""
        rect = cards.card_rect(item, v.rect)
        card = cards.make_card(item, rect, {
            "close": lambda: self.dismiss(i, "user"),
            "copy": lambda: self.copy(text),
            "insert": lambda: companion_io.emit({"event": "insert", "text": text})})
        card.setFrameOrigin_((rect[0] - v.rect[0], rect[1] - v.rect[1]))
        if animate and not accessibility.reduce_motion():
            card.layer().addAnimation_forKey_(anim("opacity", 0.0, 1.0, K.FADE_IN), "in")
        v.cards.addSubview_(card)
        self.card_views[i] = card
        self.card_frames[i] = rect
        if spec.get("el") or (spec.get("nums") and not spec.get("at_pointer")):
            connector = drawing_layers.connector_layer(item, rect, v.rect, v.scale)
            if connector is not None:
                v.droot.addSublayer_(connector)
                self.connectors[i] = connector

    def _render_layers(self, item, animate):
        place = item["place"]
        self.layers[item["id"]] = layers = []
        for v in self.screens.views:
            if K.intersects(v.rect, K.inset(place["rect"], -40, -40)) or K.contains(v.rect, place["anchor"]):
                layer = drawing_layers.item_layer(item, v.rect, v.scale, animate)
                v.droot.addSublayer_(layer)
                layers.append(layer)

    def _unrender(self, i):
        for layer in self.layers.pop(i, ()):
            layer.removeFromSuperlayer()
        if i in self.card_views:
            self.card_views.pop(i).removeFromSuperview()
        if i in self.connectors:
            self.connectors.pop(i).removeFromSuperlayer()
        self.card_frames.pop(i, None)
        self.fading.discard(i)

    def _forget(self, i):
        """Take an item that left the board off the screen."""
        self._unrender(i)
        if self.hover == i:
            self._set_hover(None)

    def _set_hover(self, i):
        """Show the close button of the drawing under the pointer (cards have their own)."""
        if i == self.hover:
            return
        self.hover = i
        if self.close_layer is not None:
            self.close_layer.removeFromSuperlayer()
            self.close_layer = None
        item = self.board.get(i) if i else None
        if item is None or item["spec"]["shape"] in K.CARDS:
            return
        r = KC.close_rect(item)
        k = self.screens.index_at(r[0], r[1])
        if k is None:
            return
        v = self.screens.views[k]
        with paint.at_once():
            self.close_layer = drawing_layers.close_layer(r, v.rect, v.scale)
            v.droot.addSublayer_(self.close_layer)

    # ---- the mouse ------------------------------------------------------------------------------------------
    def hit_at(self, p):
        return KC.hit(p, self.board.items, self.card_frames, self.hover, now(), lambda anchor: self.screens.rect_at(*anchor),
                     paint.measure)

    def panel_event(self, event, panel):
        """Left click on a drawing dismisses it, on its close button too; right click (or control-click)
        opens the menu. Cards handle their own clicks (buttons, a click on the card dismisses it)."""
        kind = event.type()
        if kind not in (LEFT_DOWN, RIGHT_DOWN):
            return False
        right = kind == RIGHT_DOWN or bool(event.modifierFlags() & CONTROL_KEY)
        got = self.hit_at(self.screens.pointer())
        if got is None:
            return False
        part, i = got
        if part == "card" and not right:
            return False
        if right and part != "close":
            self._open_menu(i, event, panel)
        else:
            self.dismiss(i, "user")
        return True

    def _open_menu(self, i, event, panel):
        menu = NSMenu.alloc().initWithTitle_("Drawing")
        fns = {}

        def add(title, fn):
            tag = len(fns) + 1
            fns[tag] = fn
            entry = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, b"fire:", "")
            entry.setTarget_(self.menu_target)
            entry.setTag_(tag)
            menu.addItem_(entry)

        add("Erase this drawing", lambda: self.dismiss(i, "user"))
        item = self.board.get(i)
        window = item.get("window") if item is not None else None
        if window is not None:
            add("Erase drawings in this window", lambda: self.dismiss_window(window))
        add("Erase all drawings", lambda: self.clear(True))
        add("Pause drawing", self.pause)
        self.menu_target.fns = fns
        NSMenu.popUpContextMenu_withEvent_forView_(menu, event, panel.contentView())

    # ---- every frame ----------------------------------------------------------------------------------------
    def step(self, t, pointer):
        """Fade and expire, follow the pointer (hover, and which panel takes the mouse), and watch Esc."""
        if not self.board.items:
            self.esc_down = False
            for v in self.screens.views:
                v.set_dmouse(False)
            return
        for it in self.board.expire(t):
            self._unrender(it["id"])
        for it in self.board.items:
            if not K.is_kept(it) and t >= it["until"] and it["id"] not in self.fading:
                self._fade_out(it["id"])
        got = self.hit_at(pointer)
        self._set_hover(got[1] if got and got[0] in ("shape", "close") else None)
        under_pointer = self.screens.index_at(*pointer)
        for k, v in enumerate(self.screens.views):
            v.set_dmouse(got is not None and k == under_pointer)
        down = False
        try:
            down = bool(Quartz.CGEventSourceKeyState(Quartz.kCGEventSourceStateHIDSystemState, ESC))
        except Exception:
            pass
        if down and not self.esc_down:
            self.clear(True)         # Esc once: every drawing goes
        self.esc_down = down

    def _fade_out(self, i):
        self.fading.add(i)
        for layer in self.layers.get(i, ()):
            layer.addAnimation_forKey_(anim("opacity", 1.0, 0.0, K.FADE_OUT, timing=paint.EASE_IN_OUT), "out")
        if i in self.card_views:
            self.card_views[i].layer().addAnimation_forKey_(anim("opacity", 1.0, 0.0, K.FADE_OUT), "out")
