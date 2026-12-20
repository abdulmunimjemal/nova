"""novakit/assistant/location.py with a fake CoreLocation provider: no real location, no permission prompt, no network."""
import json
import plistlib

from novakit.assistant import location

DUBAI = (25.2048, 55.2708)
DUBAI_NEAR = (25.2100, 55.2800)          # about 1 km away
ABU_DHABI = (24.4539, 54.3773)
PLACES = {
    DUBAI: {"city": "Dubai", "region": "Dubai", "country": "United Arab Emirates", "country_code": "AE",
            "timezone": "Asia/Dubai"},
    ABU_DHABI: {"city": "Abu Dhabi", "region": "Abu Dhabi", "country": "United Arab Emirates",
                "country_code": "AE", "timezone": "Asia/Dubai"},
}


class FakeCL:
    """Stands in for CoreLocation: a status, a position (or None: no fix / timeout) and a geocoder."""

    def __init__(self, status="authorized", at=DUBAI, geocode_ok=True):
        self.st, self.at, self.geocode_ok = status, at, geocode_ok
        self.fixes = self.reverses = self.requests = 0
        self.grant_on_request = "authorized"

    def status(self):
        return self.st

    def fix(self, timeout=8):
        self.fixes += 1
        if self.st != "authorized" or self.at is None:
            return None
        return {"lat": self.at[0], "lng": self.at[1], "acc": 65.0}

    def reverse(self, lat, lng, timeout=5):
        self.reverses += 1
        if not self.geocode_ok:
            return None
        best = min(PLACES, key=lambda p: location.distance_km(lat, lng, *p))
        return dict(PLACES[best])

    def request(self, timeout=60):
        self.requests += 1
        self.st = self.grant_on_request
        return self.st


def make(tmp_path, provider=None, settings=None, tz="Asia/Dubai", **kw):
    tzbox = [tz]
    loc = location.Locator(settings=settings or {}, provider=provider or FakeCL(), path=tmp_path / "loc.json",
                           timezone=lambda: tzbox[0], info=lambda s: None, **kw)
    loc.tzbox = tzbox
    return loc


def test_fix_gives_city_level_place_and_search_location(tmp_path):
    cl = FakeCL()
    loc = make(tmp_path, cl)
    p = loc.refresh("startup")
    assert p["city"] == "Dubai" and p["source"] == "device" and p["country_code"] == "AE"
    s = loc.search_location()
    assert s == {"city": "Dubai", "region": "Dubai", "country": "AE", "timezone": "Asia/Dubai"}
    assert not any(k in s for k in ("lat", "lng"))                      # coordinates never leave
    out = location.apply_to_search({"web_search": {"enabled": True, "user_location": {"city": "X"}}}, loc)
    assert out["web_search"]["user_location"]["city"] == "Dubai" and out["web_search"]["enabled"] is True
    line = loc.context_line()
    assert "Dubai" in line and "25.2" not in line and "55.2" not in line
    assert oct((tmp_path / "loc.json").stat().st_mode & 0o777) == "0o600"


def test_share_off_leaves_search_setting_alone(tmp_path):
    loc = make(tmp_path, settings={"location": {"share_city_with_search": False}})
    loc.refresh()
    assert loc.search_location() is None
    s = {"web_search": {"user_location": {"city": "Dubai"}}}
    assert location.apply_to_search(s, loc) is s


def test_denied_falls_back_to_time_zone_without_asking(tmp_path):
    cl = FakeCL(status="denied")
    loc = make(tmp_path, cl)
    p = loc.refresh("startup")
    assert p["source"] == "time zone" and p["city"] == "Dubai"
    assert cl.fixes == 0 and cl.requests == 0
    assert loc.search_location() is None                               # a guess is not sent to search
    assert not loc.needs_permission()


def test_not_determined_never_prompts_by_itself(tmp_path):
    cl = FakeCL(status="not_determined")
    loc = make(tmp_path, cl)
    loc.refresh("startup")
    loc._ask_if_needed()                                               # no say hook: nothing happens
    assert cl.requests == 0 and loc.needs_permission()
    said = []
    loc2 = make(tmp_path, cl, say=said.append)
    loc2._stop.set()                                                   # skip the heads-up delay
    loc2.refresh("startup")
    loc2._ask_if_needed()
    assert said == [location.HEADS_UP] and cl.requests == 0            # stopped before the prompt
    loc3 = make(tmp_path, cl)
    loc3.refresh("startup")
    assert loc3.request_permission() == "authorized" and cl.requests == 1
    assert loc3.place()["source"] == "device"
    assert not loc3.needs_permission()


def test_timeout_keeps_last_fix_then_time_zone_after_new_zone(tmp_path):
    cl = FakeCL()
    loc = make(tmp_path, cl)
    loc.refresh()
    cl.at = None                                                       # no fix this time (timeout)
    assert loc.refresh()["city"] == "Dubai" and loc.place()["source"] == "device"
    loc.tzbox[0] = "Europe/London"                                     # flew; still no fix
    p = loc.refresh()
    assert p["source"] == "time zone" and p["city"] == "London"


def test_unknown_zone_and_no_fix_is_none_not_a_crash(tmp_path):
    cl = FakeCL(status="unavailable")
    loc = make(tmp_path, cl, tz="Pacific/Nowhere")
    assert loc.refresh() is None and loc.context_line() == "" and "don't know" in loc.describe()


def test_geocode_only_after_moving_more_than_5_km(tmp_path):
    cl = FakeCL()
    loc = make(tmp_path, cl)
    loc.refresh()
    assert cl.reverses == 1
    cl.at = DUBAI_NEAR
    loc.refresh()
    assert cl.reverses == 1                                            # cached: moved about 1 km
    cl.at = ABU_DHABI
    loc.refresh()
    assert cl.reverses == 2 and loc.place()["city"] == "Abu Dhabi"
    again = make(tmp_path, cl)                                         # restart: cache read from disk
    cl.at = ABU_DHABI
    again.refresh()
    assert cl.reverses == 2


def test_geocoder_failure_uses_offline_name_and_retries(tmp_path):
    cl = FakeCL(at=ABU_DHABI, geocode_ok=False)
    loc = make(tmp_path, cl)
    assert loc.refresh()["city"] == "Abu Dhabi"                        # offline list
    cl.geocode_ok = True
    loc.refresh()
    assert cl.reverses == 2 and loc.place()["region"] == "Abu Dhabi"


def test_offline_geocoder_sends_nothing(tmp_path):
    cl = FakeCL(at=ABU_DHABI)
    loc = make(tmp_path, cl, settings={"location": {"geocoder": "offline"}})
    assert loc.refresh()["city"] == "Abu Dhabi" and cl.reverses == 0


def test_manual_and_timezone_sources(tmp_path):
    cl = FakeCL()
    loc = make(tmp_path, cl, settings={"location": {"source": "manual",
                                                    "manual": {"city": "Mecca", "lat": 21.3891, "lng": 39.8579}}})
    p = loc.refresh()
    assert p["source"] == "manual" and p["city"] == "Mecca" and cl.fixes == 0
    assert loc.search_location() == {"city": "Mecca", "timezone": "Asia/Dubai"}
    loc2 = make(tmp_path, cl, settings={"location": {"source": "timezone"}})
    assert loc2.refresh()["source"] == "time zone" and cl.fixes == 0


def test_wake_and_recheck_timer(tmp_path):
    wall, mono = [1000.0], [50.0]
    cl = FakeCL()
    loc = make(tmp_path, cl, clock=lambda: wall[0], mono=lambda: mono[0])
    wall[0] += 30
    mono[0] += 30
    assert loc.tick() is None
    wall[0] += 3600                                                    # an hour of sleep: monotonic stood still
    mono[0] += 30
    assert loc.tick() == "wake" and cl.fixes == 1
    for _ in range(59):
        wall[0] += 30
        mono[0] += 30
        assert loc.tick() is None
    wall[0] += 30
    mono[0] += 30
    assert loc.tick() == "timer" and cl.fixes == 2                     # 30 minutes later


def test_a_new_city_is_told_to_who_listens_once(tmp_path):
    cl, heard = FakeCL(), []
    loc = make(tmp_path, cl, tz=location.mac_timezone() or "Asia/Dubai")
    loc.refresh()
    loc.listeners.append(lambda old, new: heard.append(new["city"]))
    loc.refresh()
    assert heard == []
    cl.at = ABU_DHABI
    loc.refresh()
    loc.refresh()
    assert heard == ["Abu Dhabi"]


def test_settings_validation():
    assert location.validate("location.source", "Time zone") == ("timezone", None)
    assert location.validate("location.source", "gps")[0] == "device"
    assert location.validate("location.source", "moon")[1]
    assert location.validate("location.recheck_min", "45") == (45, None)
    assert location.validate("location.recheck_min", 1)[1]
    assert location.validate("location.share_city_with_search", "off") == (False, None)
    assert location.validate("location.manual.lat", "21.4") == (21.4, None)
    assert location.validate("location.manual.lat", 120)[1]
    assert location.validate("location.manual.lng", "") == (None, None)
    assert location.validate("location.geocoder", "offline") == ("offline", None)
    assert location.owns("location.manual.city") and not location.owns("web_search.enabled")


def test_helper_never_runs_an_old_nova_app(tmp_path):
    app = tmp_path / "Nova.app"
    (app / "Contents/MacOS").mkdir(parents=True)
    exe = app / "Contents/MacOS/Nova"
    exe.write_text("#!/bin/sh\nexit 1\n")
    exe.chmod(0o755)
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "local.nova.assistant"}))
    calls = []

    def run(argv, **kw):
        calls.append(argv)

        class R:
            stdout = json.dumps({"status": "authorized", "lat": 1.0, "lng": 2.0, "acc": 5})
        return R()
    h = location.HelperProvider(app, run=run)
    assert h.status() == "unavailable" and h.fix() is None and calls == []      # no marker: never started
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps({"NovaLocate": 1}))
    assert h.status() == "authorized" and h.fix() == {"lat": 1.0, "lng": 2.0, "acc": 5.0}
    assert all(c[1] == "--locate" for c in calls)


def test_helper_timeout_is_soft(tmp_path):
    import subprocess
    app = tmp_path / "Nova.app"
    (app / "Contents/MacOS").mkdir(parents=True)
    (app / "Contents/MacOS/Nova").write_text("")
    (app / "Contents/MacOS/Nova").chmod(0o755)
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps({"NovaLocate": 1}))

    def run(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw.get("timeout"))
    h = location.HelperProvider(app, run=run)
    assert h.status() == "unavailable" and h.fix() is None and h.reverse(1, 2) is None
    loc = location.Locator(settings={}, provider=h, path=tmp_path / "l.json", timezone=lambda: "Asia/Dubai",
                           info=lambda s: None)
    assert loc.refresh()["source"] == "time zone"
