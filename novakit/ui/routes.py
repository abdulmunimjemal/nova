"""Which Backend call answers which /api/ path. `parts` is the path without "api", split at the slashes."""
from __future__ import annotations

from novakit.brain.memory import history as history_mod
from novakit.settings import avatar, drawing
from novakit.setup import doctor
from novakit.ui import connections, meetings_api
from novakit.ui.api_errors import BadRequest, NotFound

CONTROL_COMMANDS = {"brief_now", "pause_listening", "resume_listening", "status", "stop", "listen", "retry", "live"}
NOT_FOUND = object()         # no such endpoint


def answer(b, method: str, parts: list[str], q: dict, body: dict):
    """The answer to one request, as JSON-ready data, or NOT_FOUND. Raises ApiError for a request that cannot be done."""
    for area in (_data, _events_and_control, _app, _history, _handed_on):
        res = area(b, method, parts, q, body)
        if res is not NOT_FOUND:
            return res
    return NOT_FOUND


def _number(q: dict, name: str, default: int, lo: int, hi: int) -> int:
    """A number from the query, kept between lo and hi."""
    try:
        return max(lo, min(hi, int(q.get(name, default))))
    except ValueError:
        raise BadRequest(f"{name} must be a number.") from None


def _id(s: str) -> int:
    try:
        return int(s)
    except ValueError:
        raise NotFound("Not found.") from None


def _data(b, method, parts, q, body):
    """The thread, tasks, schedules, memory, skills, settings and notices."""
    match (method, parts):
        case ("GET", ["thread"]):
            return b.thread(_number(q, "offset", 0, 0, 100000), _number(q, "limit", 6, 1, 50))
        case ("GET", ["sessions"]):
            return {"sessions": b.sessions(_number(q, "limit", 20, 1, 500))}
        case ("GET", ["sessions", sid, "messages"]):
            return {"messages": b.session_messages(_id(sid))}
        case ("GET", ["search"]):
            return {"hits": b.search(q.get("q", ""), _number(q, "limit", 20, 1, 100))}
        case ("GET", ["tasks"]):
            return {"tasks": b.tasks(q.get("status") or None)}
        case ("POST", ["tasks"]):
            return b.add_task(str(body.get("title", "")), str(body.get("details", "") or ""),
                              str(body.get("status", "active")))
        case ("PATCH", ["tasks", tid]):
            return b.update_task(_id(tid), body)
        case ("GET", ["schedules"]):
            return {"schedules": b.schedules()}
        case ("PATCH", ["schedules", n]):
            return b.change_schedule(_id(n), str(body.get("action") or ""))
        case ("GET", ["memory"]):
            return {"items": b.memory_items(q.get("past") in ("1", "true"))}
        case ("POST", ["memory"]):
            return b.memory_add(body)
        case ("POST", ["memory", mid]):
            return b.memory_item_action(_id(mid), body)
        case ("GET", ["skills"]):
            return {"skills": b.skills_index()}
        case ("GET", ["skills", name]):
            return {"name": name, "text": b.skill_text(name)}
        case ("GET", ["settings"]):
            return b.settings_view()
        case ("PATCH", ["settings"]):
            return b.update_settings(body)
        case ("GET", ["notices"]):
            return {"notices": b.notices(_number(q, "limit", 50, 1, 500), q.get("unread_only") in ("1", "true"))}
        case ("POST", ["notices", nid, "read"]):
            b.mark_notice_read(_id(nid))
            return {"ok": True}
    return NOT_FOUND


def _events_and_control(b, method, parts, q, body):
    """Live updates for the window, and commands for the running Nova."""
    match (method, parts):
        case ("GET", ["ping"]):
            return {"ok": True, "version": b.version}
        case ("GET", ["status"]):
            return b.status()
        case ("GET", ["events"]):
            return b.wait(_number(q, "since", 0, 0, 10**12), float(_number(q, "timeout", 25, 0, 55)))
        case ("POST", ["control"]):
            cmd = body.get("cmd")
            if cmd not in CONTROL_COMMANDS:
                raise BadRequest("Unknown command.")
            return b.command({"cmd": cmd, **({"on": body["on"]} if isinstance(body.get("on"), bool) else {})})
        case ("POST", ["publish"]):
            kind = body.get("kind")
            if not isinstance(kind, str) or not kind:
                raise BadRequest("kind is required.")
            return {"version": b.publish(kind, body.get("data"))}
    return NOT_FOUND


def _app(b, method, parts, q, body):
    """The menu bar box, the Settings panel, permissions, the doctor and updates."""
    match (method, parts):
        case ("GET", ["live"]):
            return b.live()
        case ("POST", ["ask"]):
            return b.ask(body.get("text", ""), bool(body.get("dry_run")))
        case ("GET", ["prefs"]):
            return b.prefs()
        case ("PATCH", ["prefs"]):
            return b.update_prefs(body)
        case ("GET", ["permissions"]):
            return b.permissions()
        case ("POST", ["permissions", "open"]):
            return b.open_permission(str(body.get("name", "")))
        case ("GET", ["connections"]):
            return connections.view(b, b.command)
        case ("POST", ["connections"]):
            return connections.view(b, b.command, str(body.get("do") or "status"))
        case ("PATCH", ["connections"]):
            if not isinstance(body.get("use"), bool) or not body.get("name"):
                raise BadRequest("Say which service, and use true or false.")
            return connections.use(b, str(body["name"]), body["use"])
        case ("GET", ["login"]):
            return b.login()
        case ("PATCH", ["login"]):
            if not isinstance(body.get("enabled"), bool):
                raise BadRequest("enabled must be true or false.")
            return b.set_login(body["enabled"])
        case ("GET", ["doctor"]):
            return b.doctor_report()
        case ("POST", ["selftest"]):
            return b.run_self_test()
        case ("GET", ["models"]):
            return b.models()
        case ("GET", ["avatar"]):
            return {**avatar.catalogue(), "surprise": avatar.surprise()}
        case ("GET", ["shades"]):
            colour, why = drawing.mascot_colour("colour", q.get("colour", ""))
            if why:
                raise BadRequest(why)
            return drawing.shades(colour)
        case ("GET", ["microphones"]):
            return {"microphones": doctor.microphones()}
        case ("GET", ["update"]):
            return b.update_action("status")
        case ("POST", ["update", "dismiss"]):
            return b.dismiss_update()
        case ("POST", ["update", action]):
            return b.update_action(action)
    return NOT_FOUND


def _history(b, method, parts, q, _body):
    """Past tasks, and doing one again."""
    def task(tid):
        rec = b.history().get(tid)
        if rec is None:
            raise NotFound("No task with that id.")
        return rec

    match (method, parts):
        case ("GET", ["history"]):
            return {"tasks": b.history().tasks(_number(q, "limit", 200, 1, 2000), q.get("q", ""))}
        case ("GET", ["history", tid]):
            rec = task(tid)
            return {"task": rec, "replay": history_mod.replay_text(rec)}
        case ("POST", ["history", tid, "replay"]):
            return b.ask(task(tid).get("title", ""), dry_run=True)
    return NOT_FOUND


def _handed_on(b, method, parts, q, body):
    """The first-run setup and meetings have their own routes (setup_api.py, meetings_api.py)."""
    match parts:
        case ["setup", *rest]:
            res = b.setup().route(method, rest, body)
        case ["meetings", *rest]:
            try:
                res = meetings_api.route(b, method, rest, q, body)
            except LookupError:
                raise NotFound("No such meeting, card or action.") from None
            except ValueError as exc:
                raise BadRequest(str(exc)) from None
        case _:
            return NOT_FOUND
    return NOT_FOUND if res is None else res
