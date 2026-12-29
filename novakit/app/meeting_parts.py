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
from novakit.integrations import connectors, delegate, mailcal
from novakit.settings import meetings as meetings_settings


class Bridge:
    """What the meeting assistant asks of the running Nova: the screen, the call's windows, the calendar, the
    voice print and the model, each read through Nova's privacy rules."""

    def __init__(self, nova):
        self.nova = nova
        self.brain = nova.brain
        self.calls = Calls(self.brain.store, self.choose, self.titles)

    def vendor(self) -> str:
        return getattr(self.nova.keys, "vendor", "anthropic") or "anthropic"

    def publish(self, kind, data):
        if getattr(self.nova, "ui", None):
            self.nova.ui.publish(kind, data)

    def choose(self, state, questions):
        return self.nova.decider.ask_choice(state, questions, local_decider.NORMAL)

    def picture(self) -> dict | None:
        """The screen now, through the capture rules, as a block for the model. None: not allowed."""
        if not meetings_settings.config(self.brain.settings)["screen"]:
            return None
        try:
            jpeg = self.brain.fast.screenshot_private()
        except (capture.CaptureRefused, RuntimeError):
            return None
        return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(jpeg).decode()}}

    def _pid(self, app: str):
        return None if self.brain.fast.private_why(app) else apps.app_pid(app)

    def outline(self, app: str) -> list:
        """The text of the call's windows, unless the app is private."""
        pid = self._pid(app)
        return axread.outline(pid) if pid else []

    def titles(self, app: str) -> list[str]:
        """What the app's windows are called, unless the app is private."""
        pid = self._pid(app)
        return [w["name"] for w in capture.list_windows() if w["pid"] == pid and w["name"]] if pid else []

    def window(self, app: str) -> dict | None:
        """The one window that is the call, the largest when there are several."""
        pid = self._pid(app)
        own = [w for w in capture.list_windows() if w["pid"] == pid and w["layer"] == 0 and w["name"]] if pid else []
        return next((w for w in sorted(own, key=lambda w: -w["w"] * w["h"]) if self.calls.in_window(app, w["name"])), None)

    def window_words(self, app: str) -> list[str]:
        w = self.window(app)
        return [words for _, _, words in axread.outline(w["pid"], w["name"])] if w else []

    def window_picture(self, app: str):
        w = self.window(app)
        return capture.shoot_window(w, self.brain.settings.get().get("capture") or {}) if w else None

    def voiceprint(self, audio):
        voiceid = self.nova.voiceid
        if voiceid is None:
            return None
        if not voiceid.at_hand:                       # a download must not hold up the words
            if not any(t.name == "voice-model" for t in threading.enumerate()):
                threading.Thread(target=voiceid.warm_up, name="voice-model", daemon=True).start()
            return None
        return voiceid.embed(audio)[0]

    def events(self) -> list[dict]:
        kept = self.brain.store.get_state(proactive.K_CALENDAR) or {}
        return (kept.get("events") or []) if kept.get("date") == date.today().isoformat() else []

    def upcoming(self) -> mailcal.Reading:
        """The next days, read now: the kept calendar ends at midnight."""
        now = datetime.now().astimezone()
        return mailcal.get(self.brain).events((now - timedelta(hours=12)).isoformat(), (now + timedelta(days=7)).isoformat(), asked=False)

    def quiet(self) -> bool:
        return proactive.is_quiet(datetime.now(), proactive.read_config(self.brain.settings))

    def answer_call(self, app: str, yes: bool) -> None:
        self.calls.remember(app, yes)
        if not yes:
            self.nova.meeting_watch.not_a_call(app)

    def problem_of(self, e: Exception) -> str:
        if not account_problem(e):
            return ""
        d = runtime_errors.diagnose(self.vendor(), e)
        return runtime_errors.sentence(d) + "." if d else "The model provider refused the key."

    def notice(self, text: str, mid: int) -> None:
        """A notification, never spoken."""
        self.nova.deliver({"kind": "update", "title": text, "body": "Open the meeting in Nova to read them.", "meeting_id": mid})


def build(nova) -> Meetings:
    brain, b = nova.brain, Bridge(nova)
    return Meetings(Parts(
        settings=brain.settings, store=brain.store.meetings, publish=b.publish, choose=b.choose, picture=b.picture, outline=b.outline,
        titles=b.titles, window_words=b.window_words, window_picture=b.window_picture, voiceprint=b.voiceprint, events=b.events,
        upcoming=b.upcoming, lookups=connectors.lookups, quiet=b.quiet, judge=b.calls.judge, answer_call=b.answer_call, notice=b.notice,
        model=lambda: Model(lambda: nova.keys.client, b.vendor, brain.fast_model_id, lambda: think.smart_model(brain)),
        transcribe=lambda audio: brain.hearing.apply(nova.ears.transcribe(audio)),
        user=user_profile.saved_name, memory=brain.memory.prompt_block, search_tool=brain.web_search_tool,
        ask_agent=lambda question, done: delegate.get(brain).ask(question, on_done=done),
        hears_user=lambda: bool(nova.listener.in_speech), problem_of=b.problem_of, log=log), brain.wiki)
