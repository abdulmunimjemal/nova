"""Gives the meeting assistant (novakit/assistant/meeting) what it needs from the running Nova."""
from __future__ import annotations

import base64
import threading
from datetime import date, datetime, timedelta

from novakit.assistant import proactive
from novakit.assistant.meeting.calls import Calls
from novakit.assistant.meeting.model import Model
from novakit.assistant.meeting.session import Meetings, Parts
from novakit.brain import think
from novakit.brain.decide import local as local_decider
from novakit.brain.keyring import account_problem
from novakit.brain.providers import runtime_errors
from novakit.core import user as user_profile
from novakit.core.log import log
from novakit.hands import apps, axread, capture
from novakit.integrations import connectors, delegate
from novakit.settings import meetings as meetings_settings


def build(nova) -> Meetings:
    brain = nova.brain

    def vendor() -> str:
        return getattr(nova.keys, "vendor", "anthropic") or "anthropic"

    def publish(kind, data):
        if getattr(nova, "ui", None):
            nova.ui.publish(kind, data)

    def choose(state, questions):
        return nova.decider.ask_choice(state, questions, local_decider.NORMAL)

    def picture() -> dict | None:
        """The screen now, through the capture rules, as a block for the model. None: not allowed."""
        if not meetings_settings.config(brain.settings)["screen"]:
            return None
        try:
            jpeg = brain.fast.screenshot_private()
        except (capture.CaptureRefused, RuntimeError):
            return None
        return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(jpeg).decode()}}

    def outline(app: str) -> list:
        """The text of the call's windows, unless the app is private."""
        pid = None if brain.fast.private_why(app) else apps.app_pid(app)
        return axread.outline(pid) if pid else []

    def titles(app: str) -> list[str]:
        """What the app's windows are called, unless the app is private."""
        pid = None if brain.fast.private_why(app) else apps.app_pid(app)
        return [w["name"] for w in capture.list_windows() if w["pid"] == pid and w["name"]] if pid else []

    def window(app: str) -> dict | None:
        """The one window that is the call, the largest when there are several."""
        pid = None if brain.fast.private_why(app) else apps.app_pid(app)
        own = [w for w in capture.list_windows() if w["pid"] == pid and w["layer"] == 0 and w["name"]] if pid else []
        return next((w for w in sorted(own, key=lambda w: -w["w"] * w["h"]) if calls.in_window(app, w["name"])), None)

    def window_words(app: str) -> list[str]:
        w = window(app)
        return [words for _, _, words in axread.outline(w["pid"], w["name"])] if w else []

    def window_picture(app: str):
        w = window(app)
        return capture.shoot_window(w, brain.settings.get().get("capture") or {}) if w else None

    def voiceprint(audio):
        if nova.voiceid is None:
            return None
        if not nova.voiceid.at_hand:                       # a download must not hold up the words
            if not any(t.name == "voice-model" for t in threading.enumerate()):
                threading.Thread(target=nova.voiceid.warm_up, name="voice-model", daemon=True).start()
            return None
        return nova.voiceid.embed(audio)[0]

    def events() -> list[dict]:
        kept = brain.store.get_state(proactive.K_CALENDAR) or {}
        return (kept.get("events") or []) if kept.get("date") == date.today().isoformat() else []

    def upcoming() -> list[dict]:
        """The next days, read now: the kept calendar ends at midnight."""
        now = datetime.now().astimezone()
        days = (now - timedelta(hours=12)).isoformat(), (now + timedelta(days=7)).isoformat()
        out, problem = [], None
        for a in connectors.google.accounts() if connectors.google.configured() else []:
            try:
                out += connectors.google.events(a, *days, raise_errors=True)
            except connectors.google.GwsError as e:
                problem = e
        if problem and not out:
            raise problem
        return out

    def quiet() -> bool:
        return proactive.is_quiet(datetime.now(), proactive.read_config(brain.settings))

    calls = Calls(brain.store, choose, titles)

    def answer_call(app: str, yes: bool) -> None:
        calls.remember(app, yes)
        if not yes:
            nova.meeting_watch.not_a_call(app)

    def problem_of(e: Exception) -> str:
        if not account_problem(e):
            return ""
        d = runtime_errors.diagnose(vendor(), e)
        return runtime_errors.sentence(d) + "." if d else "The model provider refused the key."

    def notice(text: str, mid: int) -> None:
        """A notification, never spoken."""
        nova.deliver({"kind": "update", "title": text, "body": "Open the meeting in Nova to read them.", "meeting_id": mid})

    return Meetings(Parts(
        settings=brain.settings, store=brain.store.meetings, publish=publish, choose=choose, picture=picture, outline=outline,
        titles=titles, window_words=window_words, window_picture=window_picture, voiceprint=voiceprint, events=events,
        upcoming=upcoming, lookups=connectors.lookups, quiet=quiet, judge=calls.judge, answer_call=answer_call, notice=notice,
        model=lambda: Model(lambda: nova.keys.client, vendor, brain.fast_model_id, lambda: think.smart_model(brain)),
        transcribe=lambda audio: brain.hearing.apply(nova.ears.transcribe(audio)),
        user=user_profile.saved_name, memory=brain.memory.prompt_block, search_tool=brain.web_search_tool,
        ask_agent=lambda question, done: delegate.get(brain).ask(question, on_done=done),
        hears_user=lambda: bool(nova.listener.in_speech), problem_of=problem_of, log=log), brain.wiki)
