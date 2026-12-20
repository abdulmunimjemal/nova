"""The two cards the model can put on screen, as AppKit views: a short note, and the answer with its Copy, Insert and
close buttons."""
from __future__ import annotations

import math

from AppKit import (
    NSAttributedString, NSBackgroundColorAttributeName, NSColor, NSCompositingOperationSourceAtop, NSFont,
    NSFontAttributeName, NSFontManager, NSForegroundColorAttributeName, NSImage, NSItalicFontMask,
    NSMutableAttributedString, NSMutableParagraphStyle, NSParagraphStyleAttributeName, NSRectFillUsingOperation,
    NSScrollView, NSTextView,
)
from Foundation import NSMakeRect

from novakit.ui.overlay import drawkit as K
from novakit.ui.overlay import paint
from novakit.ui.overlay.drawing_layers import color_of
from novakit.ui.overlay.paint import TEXT, TEXT2, ns, tap


class PassTextView(NSTextView):
    """Card text: never takes the click (a click on a card dismisses it), so scrolling and clicks go to
    the card and its scroll view."""

    def hitTest_(self, _p):
        return None


class CardView(paint.FlippedView):
    """The card itself. make_card() sets accent, note (a note has an accent bar on its left), ax_label and on_click."""

    def drawRect_(self, _r):
        b = self.bounds()
        paint.fill_glass(paint.rounded(b, 14))
        if self.note:
            ns(self.accent).setFill()
            paint.rounded(NSMakeRect(4, 8, 3, b.size.height - 16), 1.5).fill()

    def mouseDown_(self, _event):
        if self.on_click:
            self.on_click()

    def isAccessibilityElement(self):
        return True

    def accessibilityRole(self):
        return "AXGroup"

    def accessibilityLabel(self):
        return self.ax_label


class HeaderView(paint.FlippedView):
    """The "Nova" header of note and answer cards, so a card never passes for a system alert."""

    def drawRect_(self, _r):
        x = 0.0
        icon = self.icon or NSImage.imageWithSystemSymbolName_accessibilityDescription_("text.bubble.fill", None)
        if icon is not None:
            tinted = icon.copy()
            tinted.lockFocus()
            ns(self.accent).set()
            NSRectFillUsingOperation(NSMakeRect(0, 0, tinted.size().width, tinted.size().height),
                                     NSCompositingOperationSourceAtop)
            tinted.unlockFocus()
            tinted.drawInRect_(NSMakeRect(0, 1, 14, 13))
            x = 19.0
        paint.styled("Nova", paint.font(11.5, paint.MEDIUM), ns(TEXT2)).drawAtPoint_((x, 0))

    def isAccessibilityElement(self):
        return False


def _add_header(card, icon, accent, y):
    header = HeaderView.alloc().initWithFrame_(NSMakeRect(12, y, 120, 16))
    header.icon = NSImage.imageWithSystemSymbolName_accessibilityDescription_(icon, None) if icon else None
    header.accent = accent
    card.addSubview_(header)


# ---- the answer's text ----------------------------------------------------------------------------------
def answer_text(text, accent):
    """The answer's Markdown subset as an attributed string (no live links: the brain removed them)."""
    writer = _AnswerWriter(accent)
    blocks = K.answer_blocks(text)
    for k, block in enumerate(blocks):
        writer.block(block)
        if k < len(blocks) - 1:
            writer.newline()
    return writer.out


def _paragraph(head=0.0, space=7.0):
    p = NSMutableParagraphStyle.alloc().init()
    p.setParagraphSpacing_(space)
    p.setHeadIndent_(head)
    p.setLineSpacing_(1.5)
    return p


class _AnswerWriter:
    """Appends one block after another (drawkit.answer_blocks) to `out`."""

    def __init__(self, accent):
        self.out = NSMutableAttributedString.alloc().init()
        self.base = paint.font(13, paint.REGULAR)
        self.bold = paint.font(13)
        try:
            self.italic = NSFontManager.sharedFontManager().convertFont_toHaveTrait_(self.base, NSItalicFontMask)
        except Exception:
            self.italic = self.base
        self.mono = NSFont.monospacedSystemFontOfSize_weight_(12, paint.REGULAR)
        self.color, self.quiet, self.accent = ns(TEXT), ns(TEXT2), ns(accent)
        self.code_background = NSColor.colorWithWhite_alpha_(1.0, 0.10)

    def _add(self, text, font, para, color=None, background=None):
        attrs = {NSFontAttributeName: font, NSParagraphStyleAttributeName: para}
        if color is not None:
            attrs[NSForegroundColorAttributeName] = color
        if background is not None:
            attrs[NSBackgroundColorAttributeName] = background
        self.out.appendAttributedString_(NSAttributedString.alloc().initWithString_attributes_(text, attrs))

    def _inline(self, text, para, plain=None):
        """Text with **bold**, *italic* and `code` runs; plain is the font of the rest."""
        fonts = {"bold": self.bold, "italic": self.italic, "code": self.mono}
        for run, style in K.inline_runs(text):
            self._add(run, fonts.get(style, plain or self.base), para, self.color,
                      self.code_background if style == "code" else None)

    def _list_item(self, marker, text, indent):
        para = _paragraph(head=indent)
        self._add(marker, self.bold, para, self.accent)
        self._inline(text, para)

    def newline(self):
        self._add("\n", self.base, _paragraph())

    def block(self, b):
        kind = b[0]
        if kind == "heading":
            self._inline(b[2], _paragraph(space=5), paint.font(15 if b[1] == 1 else 13.5))
        elif kind == "paragraph":
            self._inline(b[1], _paragraph())
        elif kind == "bullet":
            self._list_item("•  ", b[1], 16)
        elif kind == "numbered":
            self._list_item(f"{b[1]}.  ", b[2], 20)
        elif kind == "code":
            self._add(b[1], self.mono, _paragraph(), self.color, self.code_background)
        elif kind == "rule":
            self._add("\u2500" * 24, self.base, _paragraph(), self.quiet)


def text_height(attr, width):
    tv = PassTextView.alloc().initWithFrame_(NSMakeRect(0, 0, width, 10))
    tv.textContainer().setLineFragmentPadding_(0)
    tv.textStorage().setAttributedString_(attr)
    tv.layoutManager().ensureLayoutForTextContainer_(tv.textContainer())
    return math.ceil(tv.layoutManager().usedRectForTextContainer_(tv.textContainer()).size.height)


# ---- the cards ------------------------------------------------------------------------------------------
def make_card(item, rect, actions):
    """A note card or the answer card as an AppKit view (global rect -> size only; caller positions it).
    actions: {"copy": fn, "insert": fn, "close": fn}; a click on the card itself is "close" too."""
    spec = item["spec"]
    card = CardView.alloc().initWithFrame_(NSMakeRect(0, 0, rect[2], rect[3]))
    card.accent = color_of(spec)
    card.note = spec["shape"] != "answer"
    card.on_click = actions.get("close")
    card.setWantsLayer_(True)
    card.layer().setShadowColor_(paint.cg(paint.BLACK))
    card.layer().setShadowOpacity_(0.35)
    card.layer().setShadowRadius_(12)
    card.layer().setShadowOffset_((0, -4))
    if card.note:
        _fill_note(card, spec)
    else:
        _fill_answer(card, spec, actions)
    return card


def _text_view(x, y, w, h):
    tv = PassTextView.alloc().initWithFrame_(NSMakeRect(x, y, w, h))
    tv.setDrawsBackground_(False)
    tv.setEditable_(False)
    tv.setSelectable_(False)
    tv.textContainer().setLineFragmentPadding_(0)
    return tv


def _fill_note(card, spec):
    text = spec.get("text") or ""
    w, h = card.frame().size.width, card.frame().size.height
    card.ax_label = "Nova note: " + text
    _add_header(card, spec.get("icon"), card.accent, y=9)
    tv = _text_view(14, 9 + K.CARD_HEADER, w - 28, h - 9 - K.CARD_HEADER - 9)
    tv.textStorage().setAttributedString_(paint.styled(text, paint.font(12.5, paint.REGULAR), ns(TEXT)))
    card.addSubview_(tv)


def _fill_answer(card, spec, actions):
    text = spec.get("text") or ""
    w, h = card.frame().size.width, card.frame().size.height
    card.ax_label = "Nova's answer"
    _add_header(card, spec.get("icon"), card.accent, y=10.0)
    _add_answer_buttons(card, w, actions)
    attr = answer_text(text, card.accent)
    body_h = h - 40 - 12
    scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(14, 40, w - 28, body_h))
    scroll.setDrawsBackground_(False)
    scroll.setHasVerticalScroller_(True)
    scroll.setAutohidesScrollers_(True)
    scroll.setBorderType_(0)
    tv = _text_view(0, 0, w - 28, body_h)
    tv.textContainer().setWidthTracksTextView_(True)
    tv.setVerticallyResizable_(True)
    tv.setHorizontallyResizable_(False)
    tv.textStorage().setAttributedString_(attr)
    tv.setAccessibilityLabel_("Nova's answer: " + text[:400])
    tv.setFrameSize_((w - 28, max(text_height(attr, w - 28), body_h)))
    scroll.setDocumentView_(tv)
    card.addSubview_(scroll)


def _add_answer_buttons(card, w, actions):
    """Copy, Insert and close, from the card's right edge inward."""
    close = tap("✕", "Dismiss the answer (Esc)", actions.get("close"), 0, 7, 24, 22)
    insert = tap("Insert", "Type the answer into the field you are in", None, 0, 7)
    copy = tap("Copy", "Copy the answer", None, 0, 7)
    x = w - 12 - 24
    close.setFrameOrigin_((x, 7))
    for button in (insert, copy):
        x -= button.frame().size.width + 6
        button.setFrameOrigin_((x, 7))

    def do_copy():
        if actions.get("copy"):
            actions["copy"]()
        copy.title = "Copied"
        copy.setNeedsDisplay_(True)

    def do_insert():
        insert.title = "Inserting"
        insert.setNeedsDisplay_(True)
        if actions.get("insert"):
            actions["insert"]()

    copy.action, insert.action = do_copy, do_insert
    for button in (copy, insert, close):
        card.addSubview_(button)
    card.buttons = {"copy": copy, "insert": insert, "close": close}


# ---- where a card goes ----------------------------------------------------------------------------------
def card_size(item):
    """The card's real size (measured): answers grow to the text, scrolling past 420 pt."""
    spec = item["spec"]
    text = spec.get("text") or ""
    if spec["shape"] == "answer":
        th = text_height(answer_text(text, color_of(spec)), K.ANSWER_WIDTH - 28)
        return (K.ANSWER_WIDTH, min(K.ANSWER_MAX_HEIGHT, th + 40 + 14))
    tw, th = paint.measure(text, 12.5, K.CARD_WIDTH - 36)
    return (min(K.CARD_WIDTH + 20, max(120.0, tw + 36)), th + 22 + K.CARD_HEADER)


def card_rect(item, bounds):
    """The card's global rect on the display with these bounds."""
    spec, size = item["spec"], card_size(item)
    ax, ay = item["place"]["anchor"][:2]
    if spec["shape"] != "answer":
        return K.place_card(size, (ax - 1, ay - 1, 2, 2), bounds, margin=8, top_inset=8)
    if not spec.get("nums") and not spec.get("el"):
        near = None
    elif item.get("on_element"):
        near = item["place"]["rect"]
    else:
        near = (ax, ay, 0, 0)
    return K.place_card(size, near, bounds)
