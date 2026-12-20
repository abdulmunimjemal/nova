"""The page in Chrome, read and worked through JavaScript: its controls with ids ("w12"), its text, and page steps run
by the page itself. The bridge is AppleScript ("execute javascript"), so nothing moves the pointer and it works while
Chrome is behind other windows. chrome.py handles tabs and windows; ids starting with "e" are Accessibility's (axtable.py).
"""
from __future__ import annotations

import json
import subprocess
import threading
import time

from novakit.hands import apps
from novakit.hands import ax

CHROME = "Google Chrome"
AS_TIMEOUT_S = 10         # one stuck page must not hold every page read behind the lock (Apple's default: 120 s)

JS_RUNNER = None          # test bench: a callable(js) -> str that runs JavaScript in a headless Chrome
BENCH_INPUT = None        # test bench: trusted input inside the headless page (.type(text), .key(name))

_as_lock = threading.Lock()


# ------------------------------------------------------------------ the bridge
def _osa(script: str, *args, timeout=8):
    r = subprocess.run(["osascript", "-e", script, *args], capture_output=True, text=True, timeout=timeout)
    if r.returncode:
        raise RuntimeError(r.stderr.strip()[:300])
    return r.stdout.strip()


def aquote(text: str) -> str:
    """An AppleScript string literal."""
    return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"') + '"'


def applescript(src: str, timeout_s: int = AS_TIMEOUT_S) -> str:
    """Run AppleScript in this process (about 30 ms; osascript costs about 140 ms to start). Apple events it
    sends give up after timeout_s."""
    from Foundation import NSAppleScript
    if timeout_s and not src.lstrip().startswith("on "):
        src = f"with timeout of {int(timeout_s)} seconds\n{src}\nend timeout"
    with _as_lock:
        res, err = NSAppleScript.alloc().initWithSource_(src).executeAndReturnError_(None)
    if res is None:
        msg = str((err or {}).get("NSAppleScriptErrorMessage") or err)
        raise RuntimeError(msg[:300])
    return str(res.stringValue() or "")


def chrome_js(js: str, tab: str = "active") -> str:
    """Run JavaScript in a Chrome tab ("active", or "w.t" window.tab) of the front window."""
    if JS_RUNNER is not None:
        return JS_RUNNER(js)
    target = "active tab of window 1" if tab == "active" else \
        f"tab {int(tab.split('.')[1])} of window {int(tab.split('.')[0])}"
    try:
        return applescript(f'tell application "{CHROME}" to execute {target} javascript {aquote(js)}')
    except RuntimeError as e:
        if "turned off" in str(e) or "Executing JavaScript" in str(e) or "timed out" in str(e):
            raise
        return _osa(f'on run argv\ntell application "{CHROME}" to execute {target} javascript (item 1 of argv)\nend run', js)


_js_state = {"ok": None, "checked": 0.0}


def web_js_allowed() -> bool:
    """Chrome lets Nova run JavaScript (a menu switch of its own); asked again after 30 s."""
    if JS_RUNNER is not None:
        return True
    if _js_state["ok"] is None or time.time() - _js_state["checked"] > 30:
        try:
            chrome_js("1")
            _js_state["ok"] = True
        except Exception:
            _js_state["ok"] = False
        _js_state["checked"] = time.time()
    return bool(_js_state["ok"])


# ------------------------------------------------------------------ what is on the page
_JS_LIST = r"""
(() => {
  const vis = e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 2 && r.height > 2 && s.visibility !== 'hidden' && s.display !== 'none' && s.opacity !== '0'; };
  const inView = e => { const r = e.getBoundingClientRect(); return r.bottom > 0 && r.top < innerHeight; };
  const sel = 'a[href],button,input,textarea,select,summary,[role=button],[role=link],[role=tab],[role=menuitem],' +
    '[role=checkbox],[role=switch],[role=textbox],[role=combobox],[role=option],[contenteditable=true],[onclick],[tabindex="0"],canvas,[draggable=true]';
  let n = window.__novaN || 0; const out = []; let more = 0;
  for (const e of document.querySelectorAll(sel)) {
    if (!vis(e)) continue;
    if (out.length >= %MAX%) { more++; continue; }
    if (!e.dataset.novaId) e.dataset.novaId = 'w' + (++n);
    const t = (e.getAttribute('type') || '').toLowerCase(), tag = e.tagName.toLowerCase();
    const secret = t === 'password' || /one-time-code|cc-number|cc-csc/.test(e.autocomplete || '');
    let label = e.getAttribute('aria-label') || (tag === 'input' || tag === 'textarea' ? '' : e.innerText) ||
      e.getAttribute('placeholder') || e.getAttribute('title') || e.getAttribute('alt') || e.name || '';
    if (!label.trim()) {   // no text of its own: named by its visible icon, a table cell also by row and column
      label = [...e.querySelectorAll('[aria-label],img[alt]')].filter(vis)
        .map(m => m.getAttribute('aria-label') || m.getAttribute('alt') || '').filter(Boolean).slice(0, 3).join(' ');
      const cell = e.closest('td,th');
      if (cell && cell.parentElement && cell.parentElement.rowIndex >= 0)
        label = 'row ' + (cell.parentElement.rowIndex + 1) + ' column ' + (cell.cellIndex + 1) + ' ' + (label || 'empty');
    }
    if (tag === 'canvas') { const r = e.getBoundingClientRect(); label = (label || 'drawing area') + ' ' + Math.round(r.width) + 'x' + Math.round(r.height); }
    label = label.replace(/\s+/g, ' ').trim().slice(0, 70);
    const role = e.getAttribute('role') || (tag === 'a' ? 'link' : tag === 'input' ? (t || 'text') + ' field' :
      tag === 'textarea' || e.isContentEditable ? 'text box' : tag);
    const o = {id: e.dataset.novaId, role, label, view: inView(e)};
    if (secret) o.secret = true;
    else if ((tag === 'input' || tag === 'textarea') && e.value && t !== 'hidden') o.value = e.value.slice(0, 40);
    if (e.disabled || e.getAttribute('aria-disabled') === 'true') o.disabled = true;
    if (document.activeElement === e) o.focused = true;
    out.push(o);
  }
  window.__novaN = n;
  const main = document.querySelector('main,[role=main],article') || document.body;
  const text = (main.innerText || '').replace(/\n{2,}/g, '\n').slice(0, %TEXT%);
  return JSON.stringify({url: location.href, title: document.title, scroll: Math.round(scrollY),
    height: document.documentElement.scrollHeight, view: innerHeight, elements: out, more, text});
})()
"""


def web_view(tab="active", max_items=90, text_chars=1500) -> dict:
    """The page's controls and the start of its text."""
    raw = chrome_js(_JS_LIST.replace("%MAX%", str(max_items)).replace("%TEXT%", str(text_chars)), tab)
    return json.loads(raw)


def format_web(v: dict) -> str:
    """web_view as the model reads it: one line per control, its id first."""
    lines = [f"Chrome page: {v['title']} | {v['url']} (scrolled {v['scroll']} of {v['height']}px)"]
    for e in v["elements"]:
        bits = [e["id"], e["role"], repr(e["label"]) if e["label"] else ""]
        if e.get("value"):
            bits.append(f"value={e['value']!r}")
        for flag in ("focused", "disabled", "secret"):
            if e.get(flag):
                bits.append(flag)
        if not e.get("view"):
            bits.append("(off screen)")
        lines.append(" ".join(b for b in bits if b))
    if v.get("more"):
        lines.append(f"(more not listed: {v['more']} more controls on the page; scroll or search with a query)")
    if v.get("text"):
        lines.append("Page text (start):\n" + v["text"])
    return "\n".join(lines)


_JS_DESCRIBE = r"""
(() => { const out = {};
  for (const id of %IDS%) { const e = document.querySelector('[data-nova-id="' + id + '"]'); if (!e) continue;
    const tag = e.tagName.toLowerCase(), t = (e.getAttribute('type') || '').toLowerCase(), r = e.getAttribute('role') || '';
    const role = (tag === 'button' || r === 'button' || (tag === 'input' && /submit|button|image|reset/.test(t))) ? 'AXButton'
      : (tag === 'a' || r === 'link') ? 'AXLink' : (tag === 'textarea' || e.isContentEditable || r === 'textbox') ? 'AXTextArea'
      : (tag === 'input' && /checkbox|radio/.test(t)) || /checkbox|switch|radio/.test(r) ? 'AXCheckBox'
      : tag === 'input' ? 'AXTextField' : tag === 'select' ? 'AXPopUpButton' : r === 'menuitem' ? 'AXMenuItem' : 'AXGroup';
    const label = (e.getAttribute('aria-label') || (tag === 'input' ? (/submit|button/.test(t) ? e.value : '') : e.innerText) ||
      e.getAttribute('title') || e.getAttribute('placeholder') || e.name || '').replace(/\s+/g, ' ').trim().slice(0, 120);
    const dlg = e.closest('dialog,[role=dialog],[role=alertdialog],[aria-modal=true]');
    out[id] = {role, title: label, secure: t === 'password',
      disabled: !!(e.disabled || e.getAttribute('aria-disabled') === 'true'), description: dlg ? (dlg.innerText || '').slice(0, 200) : ''}; }
  return JSON.stringify(out); })()
"""


def web_describe(ids) -> dict:
    """What web elements really are (role, visible label, dialog), read from the page: safety never trusts the model."""
    ids = [i for i in dict.fromkeys(ids) if i and str(i).startswith("w")]
    if not ids:
        return {}
    try:
        return json.loads(chrome_js(_JS_DESCRIBE.replace("%IDS%", json.dumps(ids))))
    except Exception:
        return {}


_JS_FIND_TEXT = r"""
(() => { const want = %T%.trim().toLowerCase(); let best = null, bl = 1e9; let n = window.__novaN || 0;
  for (const el of document.querySelectorAll('body *')) { const tx = (el.innerText || '').trim().toLowerCase();
    if (!tx || !tx.includes(want)) continue; const q = el.getBoundingClientRect(); if (q.width < 2 || q.height < 2) continue;
    const sc = tx.length + (tx === want ? 0 : 500); if (sc < bl) { bl = sc; best = el; } }
  if (!best) return ''; if (!best.dataset.novaId) { best.dataset.novaId = 'w' + (++n); window.__novaN = n; }
  return best.dataset.novaId; })()
"""


def id_of_text(text: str) -> str:
    """The id of the smallest element that shows this text, or ""."""
    return chrome_js(_JS_FIND_TEXT.replace("%T%", json.dumps(text)))


# Whether a text field has the keyboard focus, through frames and shadow roots (a frame of another site cannot be
# read: it counts as one).
_JS_TEXT_FOCUS = r"""
(() => { let a = document.activeElement;
  try { while (a && (a.tagName === 'IFRAME' || (a.shadowRoot && a.shadowRoot.activeElement)))
    a = (a.tagName === 'IFRAME' ? a.contentDocument : a.shadowRoot).activeElement; } catch (err) { return 'yes'; }
  return a && (a.isContentEditable || a.tagName === 'TEXTAREA' || a.getAttribute('role') === 'textbox' ||
    (a.tagName === 'INPUT' && !/^(button|submit|reset|image|checkbox|radio|range|color|file)$/.test(a.type))) ? 'yes' : ''; })()
"""


def text_has_focus() -> bool:
    return bool(chrome_js(_JS_TEXT_FOCUS))


def web_value(i: str) -> str:
    """What a field holds now."""
    return chrome_js("(() => { const e = document.querySelector('[data-nova-id=\"%s\"]');"
                     " return e ? String(e.value !== undefined ? e.value : e.innerText) : ''; })()" % i)


# ------------------------------------------------------------------ where it is on the screen
def web_to_screen(rect: dict, m: dict, win: dict | None = None) -> dict:
    """A getBoundingClientRect (CSS px, relative to the viewport) in global screen points, top-left origin.

    m: the page's innerWidth/innerHeight (iw, ih, CSS px), outerWidth/outerHeight/screenX/screenY
    (ow, oh, sx, sy: screen points, which Chrome on macOS does not scale by page zoom) and devicePixelRatio
    (dpr). win: the Chrome window's Accessibility frame in points, used instead of sx/sy/ow/oh when given.

    1. Page zoom z. dpr = backing scale (1, or 2 on Retina) x zoom, so z is dpr or dpr/2. The page fits in
       the window, so iw * z <= window width; z is the largest candidate within that bound. (ow/iw alone
       is wrong when a side panel narrows the page.)
    2. The viewport is the bottom-left part of the window: the tab strip and toolbar are above it and
       nothing is below it. So viewport top = window y + window height - ih * z; left = window x.
    3. screen = viewport origin + rect * z.
    """
    wx, wy, ww, wh = (win["x"], win["y"], win["w"], win["h"]) if win else (m["sx"], m["sy"], m["ow"], m["oh"])
    dpr, iw = float(m.get("dpr") or 1), float(m.get("iw") or 0)
    fits = [z for z in (dpr, dpr / 2) if iw <= 0 or iw * z <= ww + 1]
    z = max(fits) if fits else dpr / 2
    top, left = wy + wh - float(m["ih"]) * z, wx
    return {"x": left + rect["l"] * z, "y": top + rect["t"] * z, "w": rect["w"] * z, "h": rect["h"] * z}


_JS_RECTS = r"""(() => { const out = {};
  for (const i of %IDS%) { const e = document.querySelector('[data-nova-id="' + i + '"]'); if (!e) continue;
    const r = e.getBoundingClientRect(); if (r.width < 1 || r.height < 1) continue;
    out[i] = {l: r.left, t: r.top, w: r.width, h: r.height}; }
  return JSON.stringify({rects: out, iw: innerWidth, ih: innerHeight, ow: outerWidth, oh: outerHeight,
    sx: screenX, sy: screenY, dpr: devicePixelRatio}); })()"""


def web_frames(ids) -> dict:
    """Screen frames (global points) of page elements by web id, in one page call, for Nova's cursor."""
    ids = [i for i in dict.fromkeys(ids) if i]
    if not ids:
        return {}
    try:
        m = json.loads(chrome_js(_JS_RECTS.replace("%IDS%", json.dumps(ids))))
        win = None
        pid = apps.app_pid(CHROME)
        w = ax.attr(ax.app_element(pid), "AXFocusedWindow") if pid else None
        if w is not None:
            win = ax.frame_of(ax.attrs(w))
        out = {}
        for i, r in (m.get("rects") or {}).items():
            if r["t"] + r["h"] <= 0 or r["t"] >= m["ih"] or r["l"] + r["w"] <= 0 or r["l"] >= m["iw"]:
                continue                     # off screen: the page scrolls it into view itself
            out[i] = web_to_screen(r, m, win)
        return out
    except Exception:
        return {}


# ------------------------------------------------------------------ acting on it
_JS_ACT = r"""
(() => {
  const steps = %STEPS%; const done = [];
  const find = id => document.querySelector('[data-nova-id="' + id + '"]');
  const setVal = (e, v) => {
    if (e.isContentEditable) { e.focus(); document.execCommand('selectAll'); document.execCommand('insertText', false, v); return; }
    const proto = e.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(e, v);
    e.dispatchEvent(new Event('input', {bubbles: true})); e.dispatchEvent(new Event('change', {bubbles: true}));
  };
  for (const s of steps) {
    try {
      if (s.do === 'scroll') {
        // The thing that really scrolls: the given element's scrollable ancestor, else the page, else the
        // biggest scrollable box on screen (feeds and chats often scroll inside a box, not the page).
        const canScroll = el => el && el.scrollHeight > el.clientHeight + 20 &&
          /(auto|scroll|overlay)/.test(getComputedStyle(el).overflowY);
        let box = null;
        if (s.id) { let e = find(s.id); while (e && !canScroll(e)) e = e.parentElement; box = e; }
        const page = document.scrollingElement || document.documentElement;
        if (!box && page.scrollHeight > innerHeight + 20) box = page;
        if (!box) { let best = null, area = 0;
          for (const el of document.querySelectorAll('div,main,section,ul,article')) {
            if (!canScroll(el)) continue; const r = el.getBoundingClientRect(); const a = r.width * r.height;
            if (a > area) { area = a; best = el; } } box = best; }
        if (!box) { done.push('did not scroll: nothing on this page scrolls'); continue; }
        const before = box.scrollTop, max = box.scrollHeight - box.clientHeight;
        const d = s.direction || 'down', n = s.amount || 3;
        if (d === 'bottom' || d === 'end') box.scrollTop = max;
        else if (d === 'top') box.scrollTop = 0;
        else box.scrollTop = before + (d === 'up' ? -1 : 1) * Math.round(n * 0.3 * box.clientHeight);
        const after = box.scrollTop, pct = v => Math.round(100 * v / Math.max(1, max));
        done.push(Math.abs(after - before) < 2 ? 'did not move: already at the ' + (d === 'up' || d === 'top' ? 'top' : 'end')
          : 'scrolled ' + d + ' from ' + pct(before) + '% to ' + pct(after) + '% of the page');
        continue; }
      if (s.do === 'top') { scrollTo(0, 0); done.push('top'); continue; }
      if (s.do === 'key') { const a = document.activeElement || document.body; const k = (s.keys || '').toLowerCase();
        if (k === 'return' || k === 'enter') { const f = a.form; if (f && f.requestSubmit) f.requestSubmit();
          else for (const t of ['keydown', 'keypress', 'keyup']) a.dispatchEvent(new KeyboardEvent(t, {key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true})); }
        else if (k === 'escape') a.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}));
        else if (k === 'cmd+up') scrollTo(0, 0); else if (k === 'cmd+down') scrollTo(0, document.body.scrollHeight);
        done.push('pressed ' + k); continue; }
      const e = s.id ? find(s.id) : document.activeElement; if (!e) { done.push('missing ' + s.id); break; }
      if ((e.getAttribute('type') || '').toLowerCase() === 'password') { done.push('refused: password field'); break; }
      e.scrollIntoView({block: 'center', behavior: 'instant'});
      if (s.do === 'click') {
        // Events carry the element's centre: some pages read the click position.
        const r = e.getBoundingClientRect();
        const at = {bubbles: true, cancelable: true, view: window, button: 0, buttons: 1,
                    clientX: r.left + r.width / 2, clientY: r.top + r.height / 2};
        for (const t of ['pointerdown', 'mousedown', 'pointerup', 'mouseup']) {
          const o = t.endsWith('up') ? {...at, buttons: 0} : at;
          e.dispatchEvent(t.startsWith('pointer') ? new PointerEvent(t, {...o, pointerId: 1, isPrimary: true, pointerType: 'mouse'})
                                                  : new MouseEvent(t, o)); }
        e.click(); done.push('clicked ' + s.id);
      } else if (s.do === 'type') {
        e.focus(); setVal(e, s.text || '');
        if (s.submit) { const f = e.form; if (f && f.requestSubmit) f.requestSubmit();
          else for (const t of ['keydown', 'keypress', 'keyup']) e.dispatchEvent(new KeyboardEvent(t, {key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true})); }
        done.push('typed into ' + s.id);
      } else if (s.do === 'focus') { e.focus();
        if (s.select) { if (e.select) e.select(); else if (e.isContentEditable) document.execCommand('selectAll'); }
        done.push('focused ' + s.id); }
      else if (s.do === 'drag') {
        // Press on this element, move, release on s.to (an id) or dx,dy pixels away. Also fires HTML drag and
        // drop events for draggable elements, so lists, boards and file drops work too.
        let t = s.to ? find(s.to) : null; const r = e.getBoundingClientRect();
        if (!t && s.to_text) {     // drop on visible text (a column title, a folder name): the smallest match
          const want = String(s.to_text).trim().toLowerCase(); let best = null, bl = 1e9;
          for (const el of document.querySelectorAll('body *')) { if (el === e || e.contains(el)) continue;
            const tx = (el.innerText || '').trim().toLowerCase(); if (!tx || !tx.includes(want)) continue;
            const q = el.getBoundingClientRect(); if (q.width < 2 || q.height < 2) continue;
            const score = tx.length + (tx === want ? 0 : 500); if (score < bl) { bl = score; best = el; } }
          if (!best) { done.push('no "' + s.to_text + '" on the page to drop on'); break; } t = best; }
        const x1 = r.left + r.width / 2, y1 = r.top + r.height / 2; let x2, y2;
        if (t) { const q = t.getBoundingClientRect(); x2 = q.left + q.width / 2; y2 = q.top + q.height / 2; }
        else { x2 = x1 + (+s.dx || 0); y2 = y1 + (+s.dy || 0); }
        const at = (x, y) => document.elementFromPoint(x, y) || t || e;
        const mo = (el, ty, x, y, b) => { const o = {bubbles: true, cancelable: true, clientX: x, clientY: y, buttons: b,
          button: 0, pointerId: 1, pointerType: 'mouse', isPrimary: true};
          if (window.PointerEvent) el.dispatchEvent(new PointerEvent('pointer' + ty, o)); el.dispatchEvent(new MouseEvent('mouse' + ty, o)); };
        mo(e, 'down', x1, y1, 1);
        for (let k = 1; k <= 12; k++) { const x = x1 + (x2 - x1) * k / 12, y = y1 + (y2 - y1) * k / 12; mo(at(x, y), 'move', x, y, 1); }
        mo(at(x2, y2), 'up', x2, y2, 0);
        if (e.draggable || e.closest('[draggable=true]')) { const src = e.closest('[draggable=true]') || e;
          const dt = new DataTransfer(); const de = (el, ty, x, y) => el.dispatchEvent(new DragEvent(ty,
            {bubbles: true, cancelable: true, dataTransfer: dt, clientX: x, clientY: y}));
          de(src, 'dragstart', x1, y1); const tg = t || at(x2, y2); de(tg, 'dragenter', x2, y2); de(tg, 'dragover', x2, y2);
          de(tg, 'drop', x2, y2); de(src, 'dragend', x2, y2); }
        done.push('dragged ' + s.id + ' to ' + (s.to || (Math.round(x2) + ',' + Math.round(y2)))); }
      else if (s.do === 'double_click') { for (const t of ['mousedown', 'mouseup', 'click', 'mousedown', 'mouseup', 'click'])
          e.dispatchEvent(new MouseEvent(t, {bubbles: true, detail: t === 'click' ? 2 : 1}));
        e.dispatchEvent(new MouseEvent('dblclick', {bubbles: true, detail: 2})); done.push('double-clicked ' + s.id); }
      else if (s.do === 'right_click') { e.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true, button: 2}));
        done.push('right-clicked ' + s.id); }
      else if (s.do === 'draw') {
        // Strokes of points as fractions of the element (0,0 top-left, 1,1 bottom-right): drawing, dragging, sliders.
        const r = e.getBoundingClientRect(); let n = 0;
        const fire = (t, x, y, b) => { const o = {bubbles: true, cancelable: true, clientX: r.left + x * r.width,
          clientY: r.top + y * r.height, buttons: b, button: 0, pointerId: 1, pointerType: 'mouse', isPrimary: true};
          if (window.PointerEvent) e.dispatchEvent(new PointerEvent('pointer' + t, o));
          e.dispatchEvent(new MouseEvent('mouse' + t, o)); };
        for (const st of (s.strokes || [])) { if (!st || !st.length) continue;
          fire('down', st[0][0], st[0][1], 1);
          for (let i = 1; i < st.length; i++) { const [a, b] = st[i - 1], [c, d] = st[i];
            for (let k = 1; k <= 8; k++) fire('move', a + (c - a) * k / 8, b + (d - b) * k / 8, 1); }
          const l = st[st.length - 1]; fire('up', l[0], l[1], 0); n++; }
        done.push('drew ' + n + ' stroke' + (n === 1 ? '' : 's') + ' on ' + s.id); }
      else if (s.do === 'select') { e.value = s.text; e.dispatchEvent(new Event('change', {bubbles: true})); done.push('selected'); }
      else done.push('unknown ' + s.do);
    } catch (err) { done.push('error: ' + err.message); break; }
  }
  return JSON.stringify(done);
})()
"""


def web_act(steps: list, tab="active") -> list:
    """Run page steps in order, up to the first that fails. Returns one line per step that ran."""
    return json.loads(chrome_js(_JS_ACT.replace("%STEPS%", json.dumps(steps)), tab))
