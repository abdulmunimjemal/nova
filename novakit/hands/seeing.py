"""SeeingMixin: reading the screen for the model. see() gives an app or web page as text with element ids;
resolve_target finds a control the model only described; inspect and copy_region take a piece of the last look image."""
from __future__ import annotations

import re
import time

import Quartz as Q

from novakit.hands import apps
from novakit.hands import axread
from novakit.hands import axtable
from novakit.hands import clipboard
from novakit.hands import computer
from novakit.hands import webpage

RESOLVE_WAIT = 1.5      # Freefall resolve.py: a described target may be about to appear
RESOLVE_POLL = 0.25
PARTIAL_WAIT = 0.5      # a control whose name only contains the words is taken after this long, if none matches exactly
ADDRESS_BAR = ("address and search bar", "address", "search or enter website name")
KEEP_TOOLBAR = (*ADDRESS_BAR, "back", "forward", "reload")


def page_first(els: list) -> list:
    """Browsers: the page's own controls, not the tab strip and extension buttons (the browser tool covers tabs)."""
    bar = next((e for e in els if (e.get("title") or "").lower() in ADDRESS_BAR), None)
    if not bar:
        return els
    top = bar["frame"]["y"] + bar["frame"]["h"] + 4
    return [e for e in els if e["frame"]["y"] >= top or (e.get("title") or "").lower() in KEEP_TOOLBAR or e.get("layer")]


class SeeingMixin:
    """FastHands: the text view, described targets, and pieces of the screen."""

    # ---------------------------------------------------- the text view
    def see(self, app: str = "", query: str = "", max_items: int = axtable.TABLE_LIMIT) -> str:
        """Text view of an app (front app by default): its controls with ids; for web pages also links and text."""
        if self.web_only:
            self.last_mode = "web"
            return webpage.format_web(webpage.web_view(max_items=webpage.SEARCH_ITEMS if query else max_items), query)
        front = apps.front_app()
        name = app.strip() or front.get("name", "")
        if name.lower() in ("chrome", "google chrome") and webpage.web_js_allowed():
            self.last_mode = "web"
            try:
                return webpage.format_web(webpage.web_view(max_items=webpage.SEARCH_ITEMS if query else max_items), query)
            except Exception:
                pass
        pid = front.get("pid") if not app or name == front.get("name") else apps.app_pid(name)
        if not pid:
            return f"{name} is not running."
        self.last_mode = "ax"
        self.last_pid = pid
        self.last_app = name
        info = front if pid == front.get("pid") else {"name": name, "window_title": ""}
        if query:
            return self._see_matches(name, info, pid, query, max_items)
        browser = apps.is_browser(name)
        els = axtable.elements(max_items=max_items * 3 if browser else max_items, app_pid=pid,
                               focused_window_only=True, max_nodes=2500)
        if browser:
            cut = getattr(els, "truncated", False) or len(els) > max_items
            els = axtable.Table(page_first(els)[:max_items])
            els.truncated = cut
        return axtable.format_ax(info, els, axread.focused_element(pid)) + self._pointer_line()

    def _see_matches(self, name: str, info: dict, pid: int, query: str, max_items: int) -> str:
        """The controls that fit the query, or the whole view when none does."""
        els = axtable.find(query, pid, limit=12)
        if re.search(r"\b(outline|lines?|rows?)\b", query, re.I):
            # "the outline", "rows": every outline or tree line in order, so the whole list is read in one go
            # (a name match finds only some of them).
            rows = axtable.elements(max_items=400, app_pid=pid, focused_window_only=True, visible_only=False,
                                    max_nodes=5000)
            els = [e for e in rows if e.get("row")] or els
        if els and self.companion is not None and els[0].get("frame"):
            try:                     # Freefall `find`: a circle flashes on the best match
                self._show(els[0]["frame"], "click", els[0].get("title"))
            except Exception:
                pass
        if els:
            return axtable.format_ax(info, els, None)
        return f"Nothing in {name} matches {query!r}. " + \
            axtable.format_ax(info, axtable.elements(max_items=max_items, app_pid=pid, focused_window_only=True),
                              axread.focused_element(pid))

    def _pointer_line(self) -> str:
        """Where the pointer is and what is under it (Freefall prompt: pointer position each turn)."""
        try:
            p = self._pointer()
            if not p:
                return ""
            under = axread.element_at(*p) or {}
            what = f" over {under.get('role', '')[2:]} {under.get('title', '')!r}" if under.get("role") else ""
            if self.screen is not None:
                try:
                    px = self.screen.from_global(Q.CGPointMake(p[0], p[1]))
                    return f"\nPointer: {px[0]},{px[1]} in look pixels{what}"
                except Exception:
                    pass
            return f"\nPointer: {int(p[0])},{int(p[1])} screen points{what}"
        except Exception:
            return ""

    # ---------------------------------------------------- described targets (Freefall live/resolve.py)
    def resolve_target(self, desc: str, pid, typing: bool = False) -> dict:
        """A described target ("the Send button") -> {"id"} or {"point": (gx, gy)} or {"ask": options}
        or {"error"}. Tiers as Freefall's Resolver: the page's text, then a fuzzy match on the accessibility table,
        retried for up to 1.5 s (the element may be about to appear); a tie becomes "which one?"
        (the options go back to the model); then the grounding model (pointer_lane hook)."""
        desc = str(desc or "").strip()
        if not desc:
            return {"error": "no target described"}
        web = self.web_only or (self.last_mode == "web" and webpage.web_js_allowed()
                                and apps.is_browser((apps.front_app() or {}).get("name", "")))
        cands: list = []
        start = time.monotonic()
        deadline = start + RESOLVE_WAIT
        while web or pid:
            if web:                  # an exact name at once; a name that only contains the words once none came
                try:
                    got = webpage.find_text(desc, typing)
                except Exception:
                    got = {}
                if got.get("id") and (got.get("exact") or time.monotonic() - start >= PARTIAL_WAIT):
                    return {"id": got["id"]}
            if pid:
                try:
                    cands = axtable.find(desc, pid, limit=6)
                except Exception:
                    cands = []
            if cands or time.monotonic() >= deadline:
                break
            time.sleep(RESOLVE_POLL)
        if cands:
            top = cands[0]
            ties = [c for c in cands if c["score"] >= top["score"] - 0.05]
            names = {(c.get("title") or "").lower() for c in ties}
            if len(ties) > 1 and len(names) > 1:
                return {"ask": ties}
            return {"id": top["id"]}
        if self.pointer_lane is not None:
            try:
                got = self.pointer_lane(desc)
            except Exception:
                got = None
            if got:
                return {"point": tuple(got)}
        if web:                      # on a page: what is there instead, so the next step needs no other read
            try:
                return {"error": f"could not find {desc!r} on the page. "
                                 + webpage.format_web(webpage.web_view(max_items=60), desc)}
            except Exception:
                pass
        return {"error": f"could not find {desc!r} on screen"}

    # ---------------------------------------------------- pixels of the last look image
    def _look_computer(self):
        """The Computer whose look image pixel steps are measured on."""
        if self.screen is None:
            self.screen = computer.Computer()
        return self.screen

    def _to_global(self, x, y) -> tuple[float, float]:
        """Pixels of the last look image -> global points (top-left origin)."""
        p = self._look_computer().to_global((x, y))
        return float(p.x), float(p.y)

    def inspect(self, x, y, w, h) -> tuple[str, dict | None]:
        """Freefall inspect: the region of the last look image, upscaled up to 4x to 640 px on its
        long edge (captured at full Retina resolution, so it is sharp), plus the accessibility chain
        at its centre. Returns (text, image block or None)."""
        scr = self._look_computer()
        W, H = scr.size
        left, top = max(0, int(x)), max(0, int(y))
        right, bottom = min(W, int(x + w)), min(H, int(y + h))
        if right <= left or bottom <= top:
            return "inspect failed: region outside the screenshot", None
        cw, ch = right - left, bottom - top
        scale = min(4.0, 640 / max(cw, ch, 1))
        ow, oh = (int(cw * scale), int(ch * scale)) if scale > 1 else (cw, ch)
        try:
            s = scr.scale
            rect = Q.CGRectMake(left / s, top / s, cw / s, ch / s)
            img = Q.CGDisplayCreateImageForRect(scr.display["id"], rect)
            if img is None:
                return "inspect failed: could not capture that region (Screen Recording permission?)", None
            jpeg = computer._jpeg(img, max(1, ow), max(1, oh), quality=0.8)
        except Exception as e:
            return f"inspect failed: {e}", None
        text = f"Inspect of {left},{top} {cw}x{ch} (shown at {ow}x{oh})."
        try:
            gx, gy = self._to_global((left + right - 1) / 2, (top + bottom - 1) / 2)
            chain = axread.chain_at(gx, gy)
            if chain:
                text += " At its centre: " + " < ".join(chain[:3])
        except Exception:
            pass
        return text, computer._image_block(jpeg)

    def copy_region(self, x, y, w, h, dry_run=False) -> str:
        """Freefall `copy X Y W H`: that part of the screen to the clipboard as a PNG (checked)."""
        if w < clipboard.MIN_PX or h < clipboard.MIN_PX:
            return f"copy needs a region of at least {clipboard.MIN_PX} x {clipboard.MIN_PX} pixels"
        scr = self._look_computer()
        W, H = scr.size
        if not (0 <= x < W and 0 <= y < H):
            return "copy region starts outside the screenshot"
        right, bottom = min(W, x + w), min(H, y + h)
        s = scr.scale
        png = clipboard.region_png(scr.display["id"], (x / s, y / s, (right - x) / s, (bottom - y) / s))
        r = clipboard.copy_png(png, dry_run=dry_run)
        if not r["ok"]:
            return f"could not copy: {r['error']}"
        if dry_run:
            return f"would copy {int(right - x)}x{int(bottom - y)} pixels to the clipboard"
        said = ""
        if self.task_key not in self._clipboard_told:
            self._clipboard_told.add(self.task_key)
            said = " " + clipboard.NOTICE
        return f"copied a {int(right - x)}x{int(bottom - y)} picture to the clipboard.{said}"
