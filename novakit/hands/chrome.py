"""Google Chrome as the model sees it: the front tab's text and page elements through AppleScript and the
Accessibility tree."""

import re
import subprocess
from novakit.safety import loaded as safety
from novakit.hands.displays import PREFERRED_DISPLAY, displays, monitor_label, pick_display


def _osa(script: str, *args, timeout=5) -> tuple[bool, str]:
    r = subprocess.run(["osascript", "-e", script, *args], capture_output=True, text=True, timeout=timeout)
    return r.returncode == 0, (r.stdout if r.returncode == 0 else r.stderr).strip()


def chrome_front_on(d) -> str:
    """Bring the Chrome window on display d to the front, or open a new one there."""
    ok, out = _osa('tell application "Google Chrome" to get bounds of every window')
    nums = [int(float(x)) for x in re.findall(r"-?\d+(?:\.\d+)?", out)] if ok else []
    for i in range(0, len(nums) - 3, 4):
        cx, cy = (nums[i] + nums[i + 2]) / 2, (nums[i + 1] + nums[i + 3]) / 2
        if d["x"] <= cx < d["x"] + d["w"] and d["y"] <= cy < d["y"] + d["h"]:
            _osa(f'tell application "Google Chrome"\nset index of window {i // 4 + 1} to 1\nactivate\nend tell')
            return f"Using the Chrome window on {monitor_label(d)}."
    x, y, w, h = int(d["x"]), int(d["y"]), int(d["w"]), int(d["h"])
    _osa('tell application "Google Chrome"\nmake new window\n'
         f'set bounds of window 1 to {{{x + 40}, {y + 60}, {x + w - 40}, {y + h - 40}}}\nactivate\nend tell')
    return f"Opened a Chrome window on {monitor_label(d)}."


def _list_tabs() -> str:
    ok, out = _osa('''tell application "Google Chrome"
  set out to ""
  repeat with w from 1 to count of windows
    repeat with t from 1 to count of tabs of window w
      set out to out & w & "." & t & " " & (title of tab t of window w) & " | " & (URL of tab t of window w) & linefeed
    end repeat
  end repeat
  return out
end tell''')
    return out[:4000] if ok else f"Could not read Chrome tabs: {out}"


def _switch_tab(query: str) -> str:
    q = query.strip().lower()
    words = [q] + [w for w in re.findall(r"[\w.]+", q) if len(w) > 1 and w not in ("com", "www", "the", "tab")]
    ok, out = _osa('''on run argv
  tell application "Google Chrome"
    set best to {0, 0, 0}
    repeat with w from 1 to count of windows
      repeat with t from 1 to count of tabs of window w
        set hay to (title of tab t of window w) & " " & (URL of tab t of window w)
        set n to 0
        set k to 0
        repeat with q in argv
          set k to k + 1
          ignoring case
            if hay contains q then
              if k is 1 then
                set n to n + 5
              else
                set n to n + 1
              end if
            end if
          end ignoring
        end repeat
        if n > item 1 of best then set best to {n, w, t}
      end repeat
    end repeat
    if item 1 of best is 0 then return "none"
    set active tab index of window (item 2 of best) to (item 3 of best)
    set index of window (item 2 of best) to 1
    activate
    return title of active tab of window 1
  end tell
end run''', *words)
    if not ok:
        return f"Could not switch tabs: {out}"
    return "No open tab matches that." if out == "none" else f"Switched to: {out}"


def _open_url(url: str) -> str:
    # Chrome opens web pages only: a bare domain gets https://; file:, javascript:, data:, app links and
    # user:password@ links are refused (novakit.safety.opening.open_link without app schemes).
    if not safety.ok:
        return "Could not open it: the safety check could not load."
    u, why = safety.opening.open_link(url, app_schemes=False)
    if why or not u or not u.lower().startswith(("http://", "https://")):
        return f"Could not open it: {why or 'Chrome opens only http and https pages'}."
    ok, out = _osa('''on run argv
  tell application "Google Chrome"
    if (count of windows) is 0 then make new window
    tell window 1 to make new tab with properties {URL:(item 1 of argv)}
    activate
  end tell
end run''', u)
    return f"Opened {u}." if ok else f"Could not open it: {out}"


def chrome(action: str, query: str = "", url: str = "") -> str:
    """Google Chrome through AppleScript: instant, no screenshots, works on any monitor."""
    try:
        if action == "monitor":
            d = pick_display(query)
            if not d:
                return "Which monitor? " + "; ".join(f"{i + 1}: {monitor_label(x)}" for i, x in enumerate(displays()))
            PREFERRED_DISPLAY["d"] = d
            return chrome_front_on(d)
        if PREFERRED_DISPLAY["d"] and action in ("open", "back", "forward", "reload"):
            chrome_front_on(PREFERRED_DISPLAY["d"])
        if action == "list_tabs":
            return _list_tabs()
        if action == "switch_tab":
            return _switch_tab(query)
        if action == "open":
            return _open_url(url)
        if action in ("back", "forward", "reload"):
            verb = {"back": "go back", "forward": "go forward", "reload": "reload"}[action]
            ok, out = _osa(f'tell application "Google Chrome" to {verb} active tab of window 1')
            return "Done." if ok else f"Could not do that: {out}"
        return f"Unknown browser action {action}."
    except subprocess.TimeoutExpired:
        return "Chrome did not answer in time."
