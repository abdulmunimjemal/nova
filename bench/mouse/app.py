#!/usr/bin/env python3
"""A small window with one mouse situation at a time, for bench/mouse/run.py. It only tells what happened to it.

Lists use macOS's own drag and drop; the rest are drawn on a canvas, named for Accessibility. Nothing here is real data.
Commands on stdin:  stage NAME | state | quit      Answers on stdout, one JSON object a line.

Run:  .venv/bin/python bench/mouse/app.py [--hidden]        (--hidden: off every screen, for checks without a mouse)"""
import json
import math
import os
import sys
import threading
import time

import objc
from AppKit import (NSApplication, NSApplicationActivationPolicyProhibited, NSApplicationActivationPolicyRegular, NSBackingStoreBuffered,
                    NSBezierPath, NSColor, NSDragOperationMove, NSFloatingWindowLevel, NSFont, NSMakeRect, NSMenu, NSMenuItem, NSObject,
                    NSPasteboardTypeString, NSScrollView, NSSlider, NSSplitView, NSString, NSTableColumn, NSTableView,
                    NSTableViewDropAbove, NSTextField, NSTextView, NSTrackingActiveAlways, NSTrackingArea, NSTrackingInVisibleRect,
                    NSTrackingMouseMoved, NSView, NSWindow, NSWindowStyleMaskTitled)
from PyObjCTools import AppHelper

W, H, PAD = 760, 480, 20
OPEN_AFTER_S = 0.6                       # a folder opens when something is held over it this long
OUT = threading.Lock()


def say(**what):
    with OUT:
        print(json.dumps(what), flush=True)


class Flipped(NSView):
    def isFlipped(self):
        return True


class Rows(NSObject):
    """Names shown in one or more lists; rows can be dragged within and between them."""

    def initWithLists_(self, lists):
        self = objc.super(Rows, self).init()
        self.lists, self.tables, self.opened = lists, {}, []
        return self

    @objc.python_method
    def key(self, tv):
        return next(k for k, t in self.tables.items() if t is tv or t == tv)

    def numberOfRowsInTableView_(self, tv):
        return len(self.lists[self.key(tv)]) if tv in self.tables.values() else 0

    def tableView_objectValueForTableColumn_row_(self, tv, _col, row):
        return self.lists[self.key(tv)][row]

    def tableView_shouldEditTableColumn_row_(self, _tv, _col, _row):
        return False

    def tableView_pasteboardWriterForRow_(self, tv, row):
        return NSString.stringWithString_(f"{self.key(tv)}|{row}")

    def tableView_validateDrop_proposedRow_proposedDropOperation_(self, tv, _info, row, _op):
        tv.setDropRow_dropOperation_(row, NSTableViewDropAbove)
        return NSDragOperationMove

    def tableView_acceptDrop_row_dropOperation_(self, tv, info, row, _op):
        src, at = str(info.draggingPasteboard().stringForType_(NSPasteboardTypeString)).rsplit("|", 1)
        dst, at = self.key(tv), int(at)
        name = self.lists[src].pop(at)
        self.lists[dst].insert(row - (src == dst and at < row), name)
        for t in self.tables.values():
            t.reloadData()
        return True

    def open_(self, tv):
        if tv.clickedRow() >= 0:
            self.opened.append(self.lists[self.key(tv)][tv.clickedRow()])


class Canvas(Flipped):
    """Named boxes that can be moved, resized, selected, opened by hovering, or drawn around."""

    @objc.python_method
    def setup(self, boxes, mode):
        self.boxes, self.mode = boxes, mode                     # name -> [x, y, w, h]
        self.held, self.path, self.at, self.over, self.picked, self.chose = None, [], (0, 0), None, [], []
        self.marks = {}
        for name in boxes:
            self.mark(name)
        self.addTrackingArea_(NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            self.bounds(), NSTrackingMouseMoved | NSTrackingActiveAlways | NSTrackingInVisibleRect, self, None))

    @objc.python_method
    def mark(self, name):
        m = Mark.alloc().initWithFrame_(NSMakeRect(*self.boxes[name]))
        m.setAccessibilityElement_(True)
        m.setAccessibilityRole_("AXImage")
        m.setAccessibilityLabel_(name)
        m.name = name
        self.addSubview_(m)
        self.marks[name] = m

    @objc.python_method
    def hit(self, p, skip=None):
        return next((n for n, (x, y, w, h) in reversed(list(self.boxes.items())) if n != skip and x <= p[0] <= x + w and y <= p[1] <= y + h), None)

    @objc.python_method
    def put(self, name, box):
        self.boxes[name] = box
        self.marks[name].setFrame_(NSMakeRect(*box))

    @objc.python_method
    def where(self, e):
        p = self.convertPoint_fromView_(e.locationInWindow(), None)
        return p.x, p.y

    # the same three calls whether a real mouse or a check drives them
    @objc.python_method
    def down(self, p):
        self.held, self.path, self.at = self.hit(p), [p], p

    @objc.python_method
    def drag(self, p):
        dx, dy = p[0] - self.at[0], p[1] - self.at[1]
        self.path.append(p)
        self.at = p
        if self.mode in ("shape", "spring") and self.held:
            x, y, w, h = self.boxes[self.held]
            self.put(self.held, [x + dx, y + dy, w, h])
        elif self.mode == "resize" and self.held == "Corner handle":
            x, y, w, h = self.boxes["Corner handle"]
            self.put("Corner handle", [x + dx, y + dy, w, h])
            x, y, w, h = self.boxes["Picture"]
            self.put("Picture", [x, y, max(20, w + dx), max(20, h + dy)])
        if self.mode == "spring":
            on = self.hit(p, skip=self.held)
            if on != self.over:
                self.over = on
                if on == "Archive folder":
                    AppHelper.callLater(OPEN_AFTER_S, self.spring)
        self.setNeedsDisplay_(True)

    @objc.python_method
    def spring(self):
        if self.over == "Archive folder" and self.held and "2026 folder" not in self.boxes:
            self.boxes = {"2026 folder": [520, 300, 110, 70], **self.boxes}
            self.mark("2026 folder")

    @objc.python_method
    def up(self, p):
        if self.mode == "box" and len(self.path) > 1:
            (a, b), (c, d) = self.path[0], p
            self.picked = [n for n, (x, y, w, h) in self.boxes.items()
                           if min(a, c) < x + w and max(a, c) > x and min(b, d) < y + h and max(b, d) > y]
        if self.mode == "spring":
            self.chose = [self.hit(p, skip=self.held)] if self.held else []
        self.held = self.over = None
        self.setNeedsDisplay_(True)

    @objc.python_method
    def moved(self, p):
        if self.mode == "hover" and self.hit(p) and "Share photo" not in self.boxes:
            self.boxes["Share photo"] = [330, 320, 100, 40]
            self.mark("Share photo")

    def mouseDown_(self, e):
        p = self.where(e)
        if self.mode == "hover" and self.hit(p) == "Share photo":
            self.chose = ["Share photo"]
        self.down(p)

    def mouseDragged_(self, e):
        self.drag(self.where(e))

    def mouseUp_(self, e):
        self.up(self.where(e))

    def mouseMoved_(self, e):
        self.moved(self.where(e))

    def rightMouseDown_(self, e):
        if self.mode != "menu" or not self.hit(self.where(e)):
            return
        menu = NSMenu.alloc().init()
        for t in ("Open", "Rename", "Duplicate", "Get Info"):
            self.add(menu, t)
        NSMenu.popUpContextMenu_withEvent_forView_(menu, e, self)

    @objc.python_method
    def add(self, menu, title):
        i = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, "chosen:", "")
        i.setTarget_(self)
        menu.addItem_(i)

    def chosen_(self, item):
        self.chose = [str(item.title())]

    def drawRect_(self, _r):
        NSColor.whiteColor().setFill()
        NSBezierPath.fillRect_(self.bounds())
        if self.mode in ("draw", "box") and len(self.path) > 1:
            NSColor.systemBlueColor().setStroke()
            b = NSBezierPath.bezierPath()
            b.moveToPoint_(self.path[0])
            for p in self.path[1:]:
                b.lineToPoint_(p)
            b.stroke()


class Mark(Flipped):
    def hitTest_(self, _p):
        return None                      # the canvas gets every click

    def drawRect_(self, _r):
        NSColor.colorWithWhite_alpha_(0.86, 1).setFill()
        NSBezierPath.fillRect_(self.bounds())
        NSString.stringWithString_(self.name).drawInRect_withAttributes_(self.bounds(), {"NSFont": NSFont.systemFontOfSize_(11)})


class Stages:
    """Each builds one situation and returns a function saying what its state is now and whether the job is done."""

    def __init__(self, view):
        self.v = view

    def label(self, text, x, y, w=300):
        t = NSTextField.labelWithString_(text)
        t.setFrame_(NSMakeRect(x, y, w, 20))
        self.v.addSubview_(t)

    def table(self, rows, name, x, y, w, h, many=False):
        s = NSScrollView.alloc().initWithFrame_(NSMakeRect(x, y, w, h))
        t = NSTableView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
        c = NSTableColumn.alloc().initWithIdentifier_(name)
        c.setWidth_(w - 24)
        c.setEditable_(False)
        c.headerCell().setStringValue_(name)
        t.addTableColumn_(c)
        t.setAccessibilityLabel_(name)
        t.setAllowsMultipleSelection_(many)
        t.setRowHeight_(24)
        rows.tables[name] = t
        t.setDataSource_(rows)
        t.setDelegate_(rows)
        t.setTarget_(rows)
        t.setDoubleAction_("open:")
        t.registerForDraggedTypes_([NSPasteboardTypeString])
        t.setDraggingSourceOperationMask_forLocal_(NSDragOperationMove, True)
        s.setDocumentView_(t)
        s.setHasVerticalScroller_(True)
        self.v.addSubview_(s)
        return t

    def lists(self, names, **sizes):
        rows = Rows.alloc().initWithLists_(names)
        for i, n in enumerate(names):
            self.table(rows, n, PAD + i * 360, 40, 340, sizes.get("h", 300), sizes.get("many", False))
        return rows

    def canvas(self, boxes, mode):
        c = Canvas.alloc().initWithFrame_(NSMakeRect(PAD, 40, W - 2 * PAD, H - 60))
        c.setAccessibilityElement_(True)
        c.setAccessibilityRole_("AXGroup")
        c.setAccessibilityLabel_("Canvas")
        self.v.addSubview_(c)
        c.setup(boxes, mode)
        return c

    def reorder(self):
        r = self.lists({"Packing": ["Charger", "Socks", "Camera", "Passport", "Book"]})
        return r, lambda: (r.lists, r.lists["Packing"][0] == "Passport" and len(r.lists["Packing"]) == 5)

    def columns(self):
        r = self.lists({"To do": ["Call bank", "Buy milk", "Fix bike"], "Done": ["Pay rent", "Book flight"]})
        return r, lambda: (r.lists, "Buy milk" in r.lists["Done"])

    def scroll_drag(self):
        r = self.lists({"Queue": [f"Song {i}" for i in range(1, 61)]}, h=240)
        return r, lambda: ({"at": r.lists["Queue"].index("Song 2")}, r.lists["Queue"].index("Song 2") >= 40)

    def span(self):
        r = self.lists({"Files": [f"Photo {c}" for c in "ABCDEFGH"]}, many=True)
        t = r.tables["Files"]
        return r, lambda: ({"rows": list(self.rows(t))}, self.rows(t) == [1, 2, 3, 4])

    @staticmethod
    def rows(t):
        s = t.selectedRowIndexes()
        return [i for i in range(t.numberOfRows()) if s.containsIndex_(i)]

    def double(self):
        r = self.lists({"Documents": ["Budget", "Letter", "Plan"]})
        return r, lambda: ({"opened": r.opened}, r.opened == ["Budget"])

    def slider(self):
        s = NSSlider.alloc().initWithFrame_(NSMakeRect(60, 160, 500, 30))
        s.setMinValue_(0), s.setMaxValue_(100), s.setDoubleValue_(20)
        s.setAccessibilityLabel_("Volume")
        self.label("Volume", 60, 130)
        self.v.addSubview_(s)
        return s, lambda: ({"value": round(s.doubleValue())}, 72 <= s.doubleValue() <= 88)

    def divider(self):
        s = NSSplitView.alloc().initWithFrame_(NSMakeRect(PAD, 40, W - 2 * PAD, 360))
        s.setVertical_(True)
        a, b = (NSTextField.labelWithString_(t) for t in ("Folders", "Messages"))
        a.setFrame_(NSMakeRect(0, 0, 200, 360)), b.setFrame_(NSMakeRect(0, 0, 500, 360))
        s.addSubview_(a), s.addSubview_(b)
        self.v.addSubview_(s)
        s.adjustSubviews()
        was = a.frame().size.width
        return s, lambda: ({"left": round(a.frame().size.width), "was": round(was)}, a.frame().size.width > was + 60)

    def shape(self):
        c = self.canvas({"Parking spot": [480, 250, 140, 100], "Blue car": [80, 60, 90, 60], "Red car": [80, 180, 90, 60]}, "shape")

        def state():
            (x, y, w, h), (a, b, cw, ch) = c.boxes["Blue car"], c.boxes["Parking spot"]
            return c.boxes, a <= x + w / 2 <= a + cw and b <= y + h / 2 <= b + ch and c.held is None
        return c, state

    def resize(self):
        c = self.canvas({"Picture": [80, 60, 180, 120], "Corner handle": [252, 172, 16, 16]}, "resize")
        return c, lambda: (c.boxes, c.boxes["Picture"][2] >= 240 and c.boxes["Picture"][3] >= 150)

    def box(self):
        c = self.canvas({"Icon 1": [120, 80, 60, 60], "Icon 2": [220, 80, 60, 60], "Icon 3": [120, 180, 60, 60], "Trash": [600, 320, 60, 60]}, "box")
        return c, lambda: ({"picked": c.picked}, sorted(c.picked) == ["Icon 1", "Icon 2", "Icon 3"])

    def spring(self):
        c = self.canvas({"Archive folder": [380, 80, 110, 70], "Invoice": [80, 80, 90, 60]}, "spring")
        return c, lambda: ({"dropped on": c.chose}, c.chose == ["2026 folder"])

    def menu(self):
        c = self.canvas({"Report": [120, 100, 90, 70], "Letter": [300, 100, 90, 70]}, "menu")
        return c, lambda: ({"chose": c.chose}, c.chose == ["Duplicate"])

    def hover(self):
        c = self.canvas({"Photo": [280, 100, 200, 200]}, "hover")
        return c, lambda: ({"chose": c.chose}, c.chose == ["Share photo"])

    def draw(self):
        c = self.canvas({"Dot A": [100, 100, 24, 24], "Dot B": [560, 300, 24, 24]}, "draw")

        def state():
            near = lambda p, n: math.dist(p, (c.boxes[n][0] + 12, c.boxes[n][1] + 12)) < 30       # noqa: E731
            return {"points": len(c.path)}, len(c.path) > 5 and near(c.path[0], "Dot A") and near(c.path[-1], "Dot B") and c.held is None
        return c, state

    def words(self):
        s = NSScrollView.alloc().initWithFrame_(NSMakeRect(PAD, 40, W - 2 * PAD, 300))
        t = NSTextView.alloc().initWithFrame_(NSMakeRect(0, 0, W - 2 * PAD, 300))
        t.setFont_(NSFont.systemFontOfSize_(22))
        self.lines = ["The first line is about rain.\n"] * 4 + ["The meeting moved to Friday.\n"] + ["The last line is about tea.\n"] * 4
        t.setString_("".join(self.lines))
        t.setAccessibilityLabel_("Note")
        s.setDocumentView_(t)
        self.v.addSubview_(s)

        def state():
            r = t.selectedRange()
            got = str(t.string())[r.location:r.location + r.length]
            return {"selected": got}, got.strip() == "The meeting moved to Friday."
        return t, state


NAMES = ["reorder", "columns", "scroll_drag", "span", "double", "slider", "divider", "shape", "resize", "box", "spring", "menu", "hover",
         "draw", "words"]


class App:
    def __init__(self, hidden):
        self.hidden = hidden
        self.win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(-32000 if hidden else 200, -32000 if hidden else 200, W, H), NSWindowStyleMaskTitled, NSBackingStoreBuffered, False)
        self.win.setTitle_("Nova mouse test")
        self.win.setReleasedWhenClosed_(False)
        if hidden:
            self.win.setIgnoresMouseEvents_(True)
        else:
            self.win.setLevel_(NSFloatingWindowLevel)            # always on top: no click can reach another app behind it
        self.state, self.keep = None, None

    def stage(self, name):
        view = Flipped.alloc().initWithFrame_(NSMakeRect(0, 0, W, H))
        self.win.setContentView_(view)
        self.stages = Stages(view)
        self.keep, self.state = getattr(self.stages, name)()
        if self.hidden:
            self.win.orderFrontRegardless()
        else:
            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
            self.win.makeKeyAndOrderFront_(None)
        say(ready=name)

    def tell(self):
        what, done = self.state()
        say(state=what, done=bool(done))

    def listen(self):
        for line in sys.stdin:
            cmd, _, rest = line.strip().partition(" ")
            if cmd == "stage" and rest in NAMES:
                AppHelper.callAfter(self.stage, rest)
            elif cmd == "state":
                AppHelper.callAfter(self.tell)
            elif cmd == "quit":
                break
        os._exit(0)


def check():
    """The canvas situations solved by calling the same code the mouse calls; no events are sent anywhere."""
    app, bad = App(hidden=True), []

    def trail(c, *pts):
        c.down(pts[0])
        for a, b in zip(pts, pts[1:]):
            for k in range(1, 11):
                c.drag((a[0] + (b[0] - a[0]) * k / 10, a[1] + (b[1] - a[1]) * k / 10))
        c.up(pts[-1])
    todo = {"shape": [(125, 90), (550, 300)], "resize": [(260, 180), (350, 240)], "box": [(90, 50), (300, 260)], "draw": [(112, 112), (572, 312)]}
    for n in NAMES:
        app.stage(n)
        if app.state()[1]:
            bad.append(n + " is done before it began")
        if n in todo:
            trail(app.keep, *todo[n])
            if not app.state()[1]:
                bad.append(f"{n} is not done after the right move: {app.state()[0]}")
    app.stage("spring")
    c = app.keep
    c.down((125, 110)), c.drag((435, 115)), c.spring(), c.drag((575, 335)), c.up((575, 335))
    if not app.state()[1]:
        bad.append(f"spring: {app.state()[0]}")
    print("\n".join(bad) or f"ok, {len(NAMES)} situations")
    return bool(bad)


def main():
    hidden = "--hidden" in sys.argv or "--check" in sys.argv
    NSApplication.sharedApplication().setActivationPolicy_(
        NSApplicationActivationPolicyProhibited if hidden else NSApplicationActivationPolicyRegular)
    if "--check" in sys.argv:
        sys.exit(check())
    app = App(hidden)
    threading.Thread(target=app.listen, daemon=True).start()
    say(pid=os.getpid(), time=time.time())
    AppHelper.runEventLoop()


if __name__ == "__main__":
    main()
