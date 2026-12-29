"""Decide: the model keys, the brain, the local decider and the proactive engine."""

import threading
from pathlib import Path
from novakit import setting_specs  # noqa: F401  (every area's setting rules, before any setting changes)
from novakit.assistant import proactive
from novakit.brain.brain import Brain
from novakit.brain.decide import local as local_decider  # the local decision model (decider.*)
from novakit.brain.decide import notes
from novakit.brain.keyring import KeyRing
from novakit.brain.providers import background_model
from novakit.brain.providers import runtime_errors
from novakit.core import user as user_profile
from novakit.core.log import log
from novakit.integrations import delegate, mailcal  # the user's own Claude Code and Codex; their mail and calendar
from novakit.speech import outbox
from novakit.app.startup import migrate_settings_once
try:
    from novakit.integrations import connectors
except Exception:
    connectors = None
try:
    from novakit.integrations import agents_bridge    # Hermes and OpenClaw share memory with Nova, jobs handed to them
except Exception:                       # Nova runs without it
    agents_bridge = None


def setup_brain(nova) -> None:
    """The model keys and the brain, with the user profile and the settings migration."""
    nova.keys = KeyRing(nova.args.key)
    nova.brain = Brain(nova.args, nova.keys, nova.overlay)
    nova.brain.nova = nova
    nova.brain.fast.downloads = Path.home() / "Downloads"      # act says which files a step saved there
    user_profile.attach(nova.brain.settings)      # the name every prompt and label reads (user.name)
    for what in migrate_settings_once(nova.brain.settings):
        log(f"  (settings: {what}, once)")
    if agents_bridge is not None:
        agents_bridge.attach(nova, log=log)    # finds Hermes and OpenClaw, imports and shares (background)

def setup_proactive(nova) -> None:
    """The proactive engine, unless --no-proactive."""
    nova.proactive = None
    if not nova.args.no_proactive:
        try:
            st = nova.brain.settings
            think = proactive.make_think(
                lambda: nova.keys.client, model=lambda: background_model(st.get()),
                extra_context=nova.brain.memory.prompt_block,
                on_success=lambda: runtime_errors.TRACKER.succeeded(getattr(nova.keys, "vendor", "") or "anthropic"),
                on_failure=lambda e: runtime_errors.note_failure(getattr(nova.keys, "vendor", "") or "anthropic", e))
            services = delegate.get(nova.brain).services
            services.read_elsewhere = nova._mail_read_here
            nova.proactive = proactive.Proactive(
                nova.brain.store, st, connectors, think, nova.deliver, services=services, mailcal=mailcal.get(nova.brain),
                in_meeting_fn=lambda: bool(nova.other_listener()) or proactive.in_meeting(nova.brain.store))
        except Exception as e:
            log(f"(proactive engine unavailable: {e})")

def setup_decider(nova) -> None:
    """The local decision model on its own thread (decider.*)."""
    # The local decision model on its own thread (decider.*): beside the router in shadow, and the quick intent
    # of short speech (decider.intent). Loaded now when the intent is on, so the first utterance has it; let go when
    # unused (speech.model_idle_s) and loaded again on the next question.
    nova.decider = local_decider.LocalDecider(nova.brain.settings, log=log)
    nova.clockwork.every("models_idle", 30, nova._release_idle_models)
    if nova.decider.intent_mode() != "off":
        nova.decider.warm()
    if getattr(nova.brain, "agents", None) is not None:
        nova.brain.agents.sort = notes.Sorter(nova.decider)     # what other agents' notes are about

def track_problems(nova) -> None:
    """Model problems reach the mascot; any working model call clears its connection problems."""
    nova.brain.on_problem = lambda k, m: nova.problem(k, m)
    runtime_errors.TRACKER.listen(nova.model_ok)
    runtime_errors.TRACKER.in_use = lambda: str(getattr(nova.keys, "vendor", "") or "anthropic")   # what background jobs ask about


class DecideMixin:
    @staticmethod
    def _mail_read_here() -> list[str]:
        """The addresses whose mail and calendar Nova reads itself, so the look at the services leaves them out."""
        return connectors.google.signed_in_emails()

    def deliver(self, notice: dict):
        """Called by the proactive engine. Speak only urgent things (its suggestion), else notify."""
        for a in (notice.get("meta") or {}).get("approvals") or []:
            if a.get("action") == "send_draft" and a.get("draft_id"):
                # Sending still needs a fresh yes from the user after this notice.
                self.brain.pending_drafts[a["draft_id"]] = self.brain.user_turns
        channel = notice.get("suggested_channel") or "notify"
        if channel == "speak" and not self.busy:
            self.events.put(("offer", outbox.notice_say(notice)))
            return "speak"
        self.outbox.show(outbox.notice_say(notice), keep=True)
        return "notify"

    def _cmd_brief_now(self, cmd: dict) -> dict:
        if self.proactive:
            threading.Thread(target=lambda: (lambda n: n and self.events.put(("notice", {**n, "spoken": n.get("spoken")})))(
                self.proactive.run_brief_now(deliver=False)), daemon=True).start()
        return {"ok": True}
