"""Where the user is, from this Mac's own location, wherever they travel.

Used for times that are looked up for where the user is (novakit/assistant/schedule.py), the web search's approximate user_location (city, region, country,
timezone only) and "near me" questions (a context line with the city, never coordinates).

How the Mac's location is read
- macOS gives location permission to the app that asks for it, keyed by that process's own bundle. Nova's
  Python runs as Homebrew's Python.app (bundle org.python.python), so CoreLocation called from Python here
  would make macOS ask for "Python", and the grant would cover every Homebrew Python script on the Mac.
  So the CoreLocation calls run in Nova.app's own executable: `Nova --locate status|fix|geocode|request|
  watch` (launcher/NovaLauncher.swift), and macOS asks for "Nova" (bundle local.nova.assistant).
- Nova.app is only run in that mode when its Info.plist carries the NovaLocate marker (install.sh writes
  it). An older Nova.app would ignore --locate and start a second Nova, so without the marker the device
  source is simply unavailable and Nova falls back to the time-zone method.
- Nothing here ever asks for permission by itself. request_permission() does, and Nova calls it once at
  runtime, after a spoken heads-up (HEADS_UP).

Behaviour
- A fix at startup, then again every location.recheck_min minutes and on wake from sleep (a wall-clock
  jump against the monotonic clock, which stops while the Mac sleeps), plus significant-change updates
  while Nova runs.
- Reverse geocoding (city, region, country, timezone) is cached and only rerun after a move of more than
  MOVE_KM. location.geocoder "apple" uses macOS's geocoder (CLGeocoder: the point goes to Apple's geocoding
  service, as with Maps); "offline" names the nearest known city from a small built-in list and nothing
  leaves the Mac.
- Fail soft: denied, no fix, a timeout or a missing helper fall back to the last fix (same Mac time zone)
  and then to the time-zone city, never a crash or a hang (every call has a timeout of a few seconds).

Privacy: coordinates stay on this Mac (location.json, mode 600). Only city, region, country and timezone
go to web search, and only with location.share_city_with_search on. Coordinates are never logged at info
level.
"""
from __future__ import annotations

import copy
import json
import logging
import math
import os
import plistlib
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

DATA = Path.home() / "Library/Application Support/Nova/location.json"
APP = Path(os.environ.get("NOVA_APP") or (Path.home() / "Applications/Nova.app"))
HELPER_PROTOCOL = 1                 # Info.plist key NovaLocate must be at least this

FIX_TIMEOUT_S = 8.0                 # one location fix
GEOCODE_TIMEOUT_S = 5.0             # one reverse geocode
STATUS_TIMEOUT_S = 3.0              # reading the permission status
REQUEST_TIMEOUT_S = 90.0            # the user answering the macOS prompt
MOVE_KM = 5.0                       # geocode again only after a move this long
TICK_S = 30.0                       # how often the loop looks at the clocks
WAKE_GAP_S = 60.0                   # wall clock ahead of the monotonic clock by this much: the Mac slept
ASK_AGAIN_DAYS = 7                  # permission still undecided this long after asking: ask once more
HEADS_UP_DELAY_S = 8.0              # time for the heads-up to be spoken before macOS shows its prompt
OFFLINE_RADIUS_KM = 60.0            # offline naming: nearest known city within this distance

HEADS_UP = ("So that what I look up and schedule fits where you are, macOS will now ask whether Nova may use "
            "this Mac's location. Please click Allow. Only your city is shared with web search.")

log = logging.getLogger("nova.location")

# ------------------------------------------------------------------ settings (merged by novakit/settings)
DEFAULTS: dict[str, Any] = {
    "location": {
        "source": "device",                    # device | timezone | manual
        "manual": {"city": "", "lat": None, "lng": None},
        "recheck_min": 30,
        "share_city_with_search": True,
        "geocoder": "apple",                   # apple (CLGeocoder) | offline (built-in city list)
    },
}
_CHOICES = {
    "location.source": {"device": "device", "mac": "device", "this mac": "device", "gps": "device",
                        "automatic": "device", "auto": "device", "timezone": "timezone", "time zone": "timezone",
                        "manual": "manual", "fixed": "manual"},
    "location.geocoder": {"apple": "apple", "online": "apple", "offline": "offline", "local": "offline"},
}


def owns(key: str) -> bool:
    return key.split(".", 1)[0] == "location"


def validate(key: str, value: Any, current: dict | None = None) -> tuple[Any, str | None]:
    if key in _CHOICES:
        s = " ".join(str(value or "").strip().lower().replace("_", " ").split())
        got = _CHOICES[key].get(s)
        if got:
            return got, None
        return None, f"{key} must be one of: {', '.join(sorted(set(_CHOICES[key].values())))}."
    if key == "location.recheck_min":
        try:
            n = int(float(str(value).split()[0]))
        except (TypeError, ValueError, IndexError):
            return None, "location.recheck_min must be a number of minutes."
        return (n, None) if 5 <= n <= 1440 else (None, "location.recheck_min must be between 5 and 1440 minutes.")
    if key == "location.share_city_with_search":
        if isinstance(value, bool):
            return value, None
        s = str(value).strip().lower()
        if s in ("true", "yes", "on", "1", "enable", "enabled"):
            return True, None
        if s in ("false", "no", "off", "0", "disable", "disabled"):
            return False, None
        return None, f"{key} must be on or off."
    if key == "location.manual.city":
        s = " ".join(str(value or "").split())
        return (s, None) if len(s) <= 60 and all(ord(c) >= 32 for c in s) else (None, f"{key} is too long.")
    if key in ("location.manual.lat", "location.manual.lng"):
        if value is None or str(value).strip().lower() in ("", "none", "null"):
            return None, None
        try:
            x = float(value)
        except (TypeError, ValueError):
            return None, f"{key} must be a number."
        lim = 90 if key.endswith("lat") else 180
        return (x, None) if -lim <= x <= lim else (None, f"{key} must be between -{lim} and {lim}.")
    return None, f"{key} cannot be changed this way."


# ------------------------------------------------------------------ geometry and places
def distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(a)))


# Offline naming: (city, region, country code, lat, lng, timezone)
OFFLINE_CITIES = [
    ("Dubai", "Dubai", "AE", 25.2048, 55.2708, "Asia/Dubai"),
    ("Abu Dhabi", "Abu Dhabi", "AE", 24.4539, 54.3773, "Asia/Dubai"),
    ("Sharjah", "Sharjah", "AE", 25.3463, 55.4209, "Asia/Dubai"),
    ("Ajman", "Ajman", "AE", 25.4052, 55.5136, "Asia/Dubai"),
    ("Al Ain", "Abu Dhabi", "AE", 24.2075, 55.7447, "Asia/Dubai"),
    ("Ras Al Khaimah", "Ras Al Khaimah", "AE", 25.8007, 55.9762, "Asia/Dubai"),
    ("Fujairah", "Fujairah", "AE", 25.1288, 56.3265, "Asia/Dubai"),
    ("Riyadh", "Riyadh", "SA", 24.7136, 46.6753, "Asia/Riyadh"),
    ("Jeddah", "Makkah", "SA", 21.4858, 39.1925, "Asia/Riyadh"),
    ("Mecca", "Makkah", "SA", 21.3891, 39.8579, "Asia/Riyadh"),
    ("Medina", "Al Madinah", "SA", 24.5247, 39.5692, "Asia/Riyadh"),
    ("Dammam", "Eastern Province", "SA", 26.4207, 50.0888, "Asia/Riyadh"),
    ("Doha", "Doha", "QA", 25.2854, 51.5310, "Asia/Qatar"),
    ("Kuwait City", "Al Asimah", "KW", 29.3759, 47.9774, "Asia/Kuwait"),
    ("Manama", "Capital", "BH", 26.2285, 50.5860, "Asia/Bahrain"),
    ("Muscat", "Muscat", "OM", 23.5880, 58.3829, "Asia/Muscat"),
    ("Addis Ababa", "Addis Ababa", "ET", 9.0300, 38.7400, "Africa/Addis_Ababa"),
    ("Nairobi", "Nairobi", "KE", -1.2921, 36.8219, "Africa/Nairobi"),
    ("Cairo", "Cairo", "EG", 30.0444, 31.2357, "Africa/Cairo"),
    ("Istanbul", "Istanbul", "TR", 41.0082, 28.9784, "Europe/Istanbul"),
    ("London", "England", "GB", 51.5072, -0.1276, "Europe/London"),
    ("Warsaw", "Masovia", "PL", 52.2297, 21.0122, "Europe/Warsaw"),
    ("New York", "New York", "US", 40.7128, -74.0060, "America/New_York"),
    ("Karachi", "Sindh", "PK", 24.8607, 67.0011, "Asia/Karachi"),
    ("Delhi", "Delhi", "IN", 28.6139, 77.2090, "Asia/Kolkata"),
]

# Time zone -> (city, latitude, longitude): where the user is when nothing better is known.
TZ_CITIES = {
    "Asia/Dubai": ("Dubai", 25.2048, 55.2708),
    "Asia/Riyadh": ("Riyadh", 24.7136, 46.6753),
    "Asia/Qatar": ("Doha", 25.2854, 51.5310),
    "Asia/Kuwait": ("Kuwait City", 29.3759, 47.9774),
    "Asia/Bahrain": ("Manama", 26.2285, 50.5860),
    "Asia/Muscat": ("Muscat", 23.5880, 58.3829),
    "Africa/Addis_Ababa": ("Addis Ababa", 9.0300, 38.7400),
    "Africa/Nairobi": ("Nairobi", -1.2921, 36.8219),
    "Africa/Cairo": ("Cairo", 30.0444, 31.2357),
    "Europe/Istanbul": ("Istanbul", 41.0082, 28.9784),
    "Europe/London": ("London", 51.5072, -0.1276),
    "Europe/Warsaw": ("Warsaw", 52.2297, 21.0122),
    "America/New_York": ("New York", 40.7128, -74.0060),
    "Asia/Karachi": ("Karachi", 24.8607, 67.0011),
    "Asia/Kolkata": ("Delhi", 28.6139, 77.2090),
}


def mac_timezone() -> str:
    try:
        return str(Path("/etc/localtime").resolve()).split("zoneinfo/")[-1]
    except Exception:
        return ""


def offline_place(lat: float, lng: float) -> dict:
    best = min(OFFLINE_CITIES, key=lambda c: distance_km(lat, lng, c[3], c[4]))
    if distance_km(lat, lng, best[3], best[4]) > OFFLINE_RADIUS_KM:
        return {"city": "", "region": "", "country": "", "country_code": "", "timezone": ""}
    city, region, cc, _, _, tz = best
    return {"city": city, "region": region, "country": "", "country_code": cc, "timezone": tz}


def city_key(place: dict | None) -> str:
    if not place or not place.get("city"):
        return ""
    return f"{str(place['city']).strip().lower()}|{str(place.get('country_code') or '').strip().upper()}"


# ------------------------------------------------------------------ the device provider (Nova.app helper)
class HelperProvider:
    """CoreLocation through Nova.app's own executable (`Nova --locate ...`), so macOS asks for Nova.
    Every call has a timeout; any failure returns None or "unavailable"."""

    def __init__(self, app: Path | str = APP, run=subprocess.run, popen=subprocess.Popen):
        self.app, self._run, self._popen = Path(app), run, popen

    @property
    def exe(self) -> Path:
        return self.app / "Contents/MacOS/Nova"

    def available(self) -> bool:
        """Only a Nova.app built with location support (marker NovaLocate in Info.plist) is ever run here:
        an older one would ignore --locate and start a second Nova."""
        try:
            with open(self.app / "Contents/Info.plist", "rb") as f:
                info = plistlib.load(f)
            return int(info.get("NovaLocate") or 0) >= HELPER_PROTOCOL and os.access(self.exe, os.X_OK)
        except Exception:
            return False

    def _call(self, args: list[str], timeout: float, stdin: str | None = None) -> dict | None:
        if not self.available():
            return None
        try:
            r = self._run([str(self.exe), "--locate", *args], input=stdin, capture_output=True, text=True,
                          timeout=timeout + 3)
            lines = [ln for ln in (r.stdout or "").splitlines() if ln.strip().startswith("{")]
            return json.loads(lines[-1]) if lines else None
        except (subprocess.TimeoutExpired, OSError, ValueError):
            return None

    def status(self) -> str:
        d = self._call(["status"], STATUS_TIMEOUT_S)
        if d is None:
            return "unavailable"
        if d.get("enabled") is False:
            return "disabled"
        return str(d.get("status") or "unavailable")

    def fix(self, timeout: float = FIX_TIMEOUT_S) -> dict | None:
        d = self._call(["fix", f"{timeout:g}"], timeout)
        if d and d.get("lat") is not None and d.get("lng") is not None:
            return {"lat": float(d["lat"]), "lng": float(d["lng"]), "acc": float(d.get("acc") or 0)}
        return None

    def reverse(self, lat: float, lng: float, timeout: float = GEOCODE_TIMEOUT_S) -> dict | None:
        d = self._call(["geocode", f"{timeout:g}"], timeout, stdin=f"{lat:.6f} {lng:.6f}\n")   # stdin: not in ps
        if not d or d.get("error"):
            return None
        return {k: str(d.get(k) or "") for k in ("city", "region", "country", "country_code", "timezone")}

    def request(self, timeout: float = REQUEST_TIMEOUT_S) -> str:
        d = self._call(["request", f"{timeout:g}"], timeout)
        return str((d or {}).get("status") or "unavailable")

    def watch(self, on_fix: Callable[[dict], None]):
        """Significant-change updates while Nova runs. Returns an object with stop(), or None. The helper
        exits when its stdin closes, so it never outlives Nova."""
        if not self.available():
            return None
        try:
            p = self._popen([str(self.exe), "--locate", "watch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True)
        except OSError:
            return None

        def read():
            for line in p.stdout:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if d.get("lat") is not None and d.get("lng") is not None:
                    try:
                        on_fix({"lat": float(d["lat"]), "lng": float(d["lng"]), "acc": float(d.get("acc") or 0)})
                    except Exception:
                        log.debug("location watch update failed", exc_info=True)
        threading.Thread(target=read, name="location-watch", daemon=True).start()

        class _Handle:
            def stop(self_inner):
                try:
                    p.stdin.close()
                    p.wait(timeout=2)
                except Exception:
                    try:
                        p.kill()
                    except Exception:
                        pass
        return _Handle()


# ------------------------------------------------------------------ the locator
class Locator:
    """The best known place: settings manual city, the Mac's location, or the Mac's time-zone city.

    place() never blocks. Listeners get (old place, new place) when the device's city changes."""

    def __init__(self, settings=None, provider=None, path: Path | str = DATA, say: Callable[[str], None] | None = None,
                 clock: Callable[[], float] = time.time, mono: Callable[[], float] = time.monotonic,
                 timezone: Callable[[], str] = mac_timezone, info: Callable[[str], None] | None = None):
        self.settings, self.provider = settings, provider if provider is not None else HelperProvider()
        self.path, self.say = Path(path), say
        self.clock, self.mono, self.timezone = clock, mono, timezone
        self.info = info or log.info
        self.listeners: list[Callable[[dict | None, dict | None], None]] = []
        self._lock, self._refresh_lock = threading.RLock(), threading.Lock()
        self._stop = threading.Event()
        self._watch = None
        self._status = "unknown"
        self._fix: dict | None = None          # {"lat", "lng", "acc", "at", "tz"}
        self._geo: dict | None = None          # {"lat", "lng", "ok", "place": {...}}
        self._asked_at = 0.0
        self._last_wall, self._last_mono, self._last_check = clock(), mono(), mono()
        self._load()

    # ---- settings and storage
    def config(self) -> dict:
        s = self.settings
        try:
            if callable(s):
                s = s()
            elif s is not None and not isinstance(s, dict) and hasattr(s, "get"):
                s = s.get()
        except Exception:
            s = None
        cfg = copy.deepcopy(DEFAULTS["location"])
        got = (s or {}).get("location") if isinstance(s, dict) else None
        if isinstance(got, dict):
            for k, v in got.items():
                if k == "manual" and isinstance(v, dict):
                    cfg["manual"].update(v)
                elif k in cfg:
                    cfg[k] = v
        return cfg

    def source(self) -> str:
        return str(self.config().get("source") or "device")

    def _load(self):
        try:
            d = json.loads(self.path.read_text())
            self._fix, self._geo = d.get("fix"), d.get("geo")
            self._asked_at = float(d.get("asked_at") or 0)
        except Exception:
            pass

    def _save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump({"fix": self._fix, "geo": self._geo, "asked_at": self._asked_at}, f)
            os.chmod(tmp, 0o600)
            tmp.replace(self.path)
        except Exception:
            log.debug("location: could not save", exc_info=True)

    # ---- reading the Mac's location
    def refresh(self, reason: str = "timer") -> dict | None:
        """Ask the Mac for a fix now (a few seconds at most). Returns place()."""
        if not self._refresh_lock.acquire(blocking=False):
            return self.place()                 # another refresh is running
        try:
            if self.source() != "device":
                return self.place()
            try:
                st = self.provider.status()
            except Exception:
                st = "unavailable"
            self._status = st
            if st != "authorized":
                log.debug("location: %s (%s), using the fallback", st, reason)
                return self.place()
            try:
                f = self.provider.fix(FIX_TIMEOUT_S)
            except Exception:
                f = None
            if f:
                self.accept_fix(f, reason)
            else:
                log.debug("location: no fix (%s), using the fallback", reason)
            return self.place()
        finally:
            self._refresh_lock.release()

    def accept_fix(self, f: dict, reason: str = "update"):
        lat, lng = float(f["lat"]), float(f["lng"])
        log.debug("location fix (%s): %.2f, %.2f +-%.0f m", reason, lat, lng, float(f.get("acc") or 0))
        with self._lock:
            old_place = self.device_place()
            g = self._geo
        moved = g is None or distance_km(g["lat"], g["lng"], lat, lng) > MOVE_KM
        geo = None
        if moved or not g.get("ok"):
            place, ok = self._geocode(lat, lng)          # outside the lock: place() never waits on it
            if ok or moved or not ((g or {}).get("place") or {}).get("city"):
                geo = {"lat": lat, "lng": lng, "ok": ok, "place": place}
        with self._lock:
            self._fix = {"lat": lat, "lng": lng, "acc": float(f.get("acc") or 0), "at": self.clock(),
                         "tz": self.timezone()}
            if geo is not None:
                self._geo = geo
            self._save()
            new_place = self.device_place()
        if city_key(new_place) and city_key(new_place) != city_key(old_place):
            self.info(f"location: {new_place['city']}, {new_place.get('country_code') or new_place.get('country')}"
                      f" (this Mac)")
            for fn in list(self.listeners):
                try:
                    fn(old_place, new_place)
                except Exception:
                    log.debug("location listener failed", exc_info=True)

    def _geocode(self, lat: float, lng: float) -> tuple[dict, bool]:
        if str(self.config().get("geocoder") or "apple") != "offline":
            try:
                p = self.provider.reverse(lat, lng, GEOCODE_TIMEOUT_S)
            except Exception:
                p = None
            if p and p.get("city"):
                return p, True
        p = offline_place(lat, lng)
        return p, str(self.config().get("geocoder")) == "offline"

    # ---- the place, for schedules, search and the model
    def device_place(self) -> dict | None:
        """The Mac's last fix with its place, while the Mac's time zone is the one it had then."""
        with self._lock:
            f, g = self._fix, self._geo
            if not f or f.get("tz") != self.timezone():
                return None
            place = dict((g or {}).get("place") or {})
            if g and distance_km(g["lat"], g["lng"], f["lat"], f["lng"]) > MOVE_KM:
                place = {}                      # moved since the last naming (geocoder failing)
            place.update({"lat": f["lat"], "lng": f["lng"], "source": "device"})
            place["timezone"] = place.get("timezone") or self.timezone()
            place.setdefault("city", "")
            return place

    def manual_place(self) -> dict | None:
        cfg = self.config()
        m = cfg.get("manual") or {}
        if cfg.get("source") != "manual" or m.get("lat") is None or m.get("lng") is None:
            return None
        return {"city": str(m.get("city") or ""), "region": "", "country": "", "country_code": "",
                "timezone": self.timezone(), "lat": float(m["lat"]), "lng": float(m["lng"]), "source": "manual"}

    def timezone_place(self) -> dict | None:
        tz = self.timezone()
        if tz not in TZ_CITIES:
            return None
        city, lat, lng = TZ_CITIES[tz]
        return {"city": city, "region": "", "country": "", "country_code": "", "timezone": tz, "lat": lat,
                "lng": lng, "source": "time zone"}

    def place(self) -> dict | None:
        src = self.source()
        if src == "manual":
            m = self.manual_place()
            if m:
                return m
        if src == "device":
            d = self.device_place()
            if d:
                return d
        return self.timezone_place()

    def search_location(self) -> dict | None:
        """Only city, region, country (two letters) and timezone, never coordinates. None: leave the
        web_search.user_location setting as it is."""
        cfg = self.config()
        if not cfg.get("share_city_with_search", True):
            return None
        p = self.place()
        if not p or p.get("source") not in ("device", "manual") or not p.get("city"):
            return None
        out = {"city": p.get("city") or "", "region": p.get("region") or "",
               "country": str(p.get("country_code") or "").upper()[:2], "timezone": p.get("timezone") or ""}
        return {k: v for k, v in out.items() if v}

    def context_line(self) -> str:
        """One line for the model's context ("near me" questions): city level only."""
        p = self.place()
        if not p or not p.get("city"):
            return ""
        where = ", ".join(x for x in (p.get("city"), p.get("region") if p.get("region") != p.get("city") else "",
                                      p.get("country") or p.get("country_code")) if x)
        how = {"device": "this Mac's location", "manual": "set by the user",
               "time zone": "guessed from the Mac's time zone"}.get(p.get("source"), "")
        return f"[location] The user is in {where} ({how}). Use it for 'near me' and local questions."

    def describe(self) -> str:
        p = self.place()
        if not p or not p.get("city"):
            return "I don't know where you are yet."
        how = {"device": "from this Mac's location", "manual": "from your settings",
               "time zone": "guessed from the Mac's time zone"}.get(p.get("source"), "")
        return f"You're in {p['city']}, {how}."

    # ---- permission
    def status(self) -> str:
        return self._status

    def needs_permission(self) -> bool:
        return (self.source() == "device" and self._status == "not_determined"
                and self.clock() - self._asked_at > ASK_AGAIN_DAYS * 86400)

    def request_permission(self) -> str:
        """Shows the macOS prompt (only when undecided). Call after the spoken heads-up."""
        self._asked_at = self.clock()
        self._save()
        try:
            st = self.provider.request(REQUEST_TIMEOUT_S)
        except Exception:
            st = "unavailable"
        self._status = st
        self.info(f"location permission: {st}")
        if st == "authorized":
            self.refresh("permission")
            self._start_watch()
        return st

    def _ask_if_needed(self):
        if not self.needs_permission() or not self.say:
            return
        try:
            self.say(HEADS_UP)
        except Exception:
            return
        if not self._stop.wait(HEADS_UP_DELAY_S):
            self.request_permission()

    # ---- the loop
    def tick(self) -> str | None:
        """One look at the clocks: refresh on wake or when the recheck interval has passed."""
        wall, m = self.clock(), self.mono()
        slept = (wall - self._last_wall) - (m - self._last_mono) > WAKE_GAP_S
        self._last_wall, self._last_mono = wall, m
        every = max(5, int(self.config().get("recheck_min") or 30)) * 60
        reason = "wake" if slept else ("timer" if m - self._last_check >= every else None)
        if reason:
            self._last_check = m
            self.refresh(reason)
        return reason

    def on_wake(self):
        """For a wake-from-sleep hook: refresh now, in the background."""
        threading.Thread(target=self.refresh, args=("wake",), name="location-wake", daemon=True).start()

    def _start_watch(self):
        if self._watch is None and hasattr(self.provider, "watch"):
            try:
                self._watch = self.provider.watch(lambda f: self.accept_fix(f, "significant change"))
            except Exception:
                self._watch = None

    def _run(self):
        try:
            self.refresh("startup")
            if self._status == "authorized":
                self._start_watch()
            self._ask_if_needed()
        except Exception:
            log.debug("location startup failed", exc_info=True)
        while not self._stop.wait(TICK_S):
            try:
                self.tick()
            except Exception:
                log.debug("location tick failed", exc_info=True)

    def start(self):
        threading.Thread(target=self._run, name="location", daemon=True).start()
        return self

    def stop(self):
        self._stop.set()
        if self._watch is not None:
            try:
                self._watch.stop()
            except Exception:
                pass
            self._watch = None


def apply_to_search(settings: dict, locator: Locator | None) -> dict:
    """The settings with web_search.user_location set from the locator (city level only). Unchanged when
    there is no locator, sharing is off or the place is only a time-zone guess."""
    loc = locator.search_location() if locator is not None else None
    if not loc:
        return settings
    out = dict(settings or {})
    ws = dict(out.get("web_search") or {})
    ws["user_location"] = loc
    out["web_search"] = ws
    return out
