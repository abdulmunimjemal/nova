"""Remember: what Nova keeps and brings back: the gap while it was off, to-dos, reminders, schedules, timers, where
the user is, the activity trail, the catch-up, the reflection on past turns and the task history."""

import threading
from novakit.assistant import activity as activity_mod
from novakit.assistant import catchup  # while you were away: what came due during a sleep or while Nova was off
from novakit.assistant import location as location_mod
from novakit.assistant import proactive
from novakit.assistant import schedule as schedule_mod
from novakit.assistant import todo as todo_mod
from novakit.brain.memory import history as history_mod
from novakit.brain.memory import reflect
from novakit.core import user as user_profile
from novakit.core.log import log
from novakit.platform.mac.notify import notify
from novakit.speech.gate import Say, SayKind
from novakit.app import instant


def start_reflection(nova) -> None:
    """Reflection on turns not yet reflected on, on its own thread."""
    threading.Thread(target=nova._catch_up_reflection, daemon=True).start()

def setup_gap(nova) -> None:
    """A sleep or time Nova was not running is a gap; what came due in it is told once, grouped."""
    # A sleep or time Nova was not running is a gap; what came due in it is told once, grouped (catch_up.*).
    nova.away = catchup.Away(nova.brain.store, nova.brain.settings, log=log)
    nova.away.startup()
    nova.todo = todo_mod.Todo(nova.brain.store)
    nova.activity = activity_mod.Activity().start(nova.clockwork)

def setup_jobs(nova) -> None:
    """Schedules, location, reminders, timers and the catch-up, each on the clockwork."""
    nova._later: list = []            # scheduled requests waiting for the end of a call or a dictation (on_schedule)
    nova.schedules = schedule_mod.Schedules(
        nova.brain.store, lambda *due: nova.events.put(("schedule", due)), find=schedule_mod.finder(nova.brain),
        held=nova.away.held, log=log, changed=lambda: getattr(nova, "ui", None) and nova.ui.publish("task", {}),
        hold=nova.owner_occupied)
    nova.brain.schedules = nova.schedules
    # Where the user is (city level): looked-up times follow the Mac, web search and "near me" use the city. Never
    # blocks startup: the first fix, the permission heads-up and the checks run on the locator's thread.
    try:
        nova.location = location_mod.Locator(settings=nova.brain.settings,
                                             say=lambda t: nova.events.put(("offer", Say(t, SayKind.PROBLEM))))
        nova.location.listeners.append(nova.schedules.place_changed)
        nova.brain.location = nova.location.start(nova.clockwork)
    except Exception as e:                 # without a location, search uses the settings
        nova.location = nova.brain.location = None
        log(f"(location unavailable: {type(e).__name__})")
    nova._later = nova.schedules.deferred()     # requests that were still waiting when Nova last ran
    nova.schedules.start(nova.clockwork)
    nova.brain.activity = nova.activity
    nova.reminders = todo_mod.Reminders(nova.todo, lambda t, text, asked: nova.events.put(("offer", Say(text, SayKind.REMINDER, asked=asked))),
                                        held=nova.away.held).start(nova.clockwork)
    nova.timers = instant.Timers(lambda label: (notify("Nova", f"{label}: time is up."),
                                                nova.events.put(("offer", Say(f"{label}: time is up.", SayKind.TIMER,
                                                                              asked=True)))),
                                 store=nova.brain.store, held=nova.away.held).start(nova.clockwork)
    if nova.proactive:
        nova.proactive.held = nova.away.held
    nova.catch_up = catchup.CatchUp(nova.brain.store, nova.brain.settings, nova.away, todo=nova.todo,
                                    schedules=nova.schedules, timers=nova.timers, proactive=nova.proactive,
                                    emit=lambda p: nova.events.put(("catch_up", p)), show=nova.show_catch_up,
                                    present=proactive.screen_is_on,
                                    quiet=lambda: nova.outbox.quiet_for(Say("", SayKind.CATCH_UP)),
                                    user=user_profile.name, log=log).start(nova.clockwork)


class RememberMixin:
    def _catch_up_reflection(self):
        try:
            reflect.reflect_pending(self.brain.store, self.brain.memory, self.brain.skills,
                                    lambda: self.keys.client, settings=self.brain.settings)
        except Exception as e:
            log(f"  (catch-up reflection failed: {type(e).__name__})")

def instrument_history(nova) -> None:
    """Task history: six clocks per action and the live step list."""
    try:
        nova.history = history_mod.instrument(nova)
    except Exception as e:
        nova.history = None
        log(f"(task history unavailable: {e})")
