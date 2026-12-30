"""Nova: an always-on voice assistant for macOS.

Say "Hey Nova", ask anything. Nova sees your screen, answers out loud, and can
work on your screen while it keeps talking to you. You can interrupt it at any
time by just talking.

    microphone (echo-cancelled) -> wake word + Parakeet (on this Mac)
    -> the model (the brain, swappable, with your screen as context and tools)
    -> Pocket TTS (voice, on this Mac) -> speakers
    -> hands (novakit/hands/fasthands.py and novakit/hands/computer.py: clicks and types, through the safety gate)

Run:  .venv/bin/python nova.py
Stop: Ctrl+C"""

import argparse
import faulthandler
import os
import signal
import sys
from pathlib import Path

from novakit.core import paths
from novakit.core import autorelease
from novakit.core import infer
from novakit.core import telemetry

# Before the rest of Nova loads:
os.umask(0o077)                                   # every file Nova writes is readable by its user only
if (Path.home() / ".cache/huggingface/hub/models--mlx-community--parakeet-tdt-0.6b-v3").exists():
    os.environ.setdefault("HF_HUB_OFFLINE", "1")  # speech model is cached: do not contact Hugging Face
paths.LOG_DIR.mkdir(parents=True, exist_ok=True)

from novakit.core.log import log  # noqa: E402  (keys and typed text never reach the log)
from novakit.core.log import route_module_logs  # noqa: E402
route_module_logs()   # the email checks and connectors show in the log
from novakit.app.runtime import Nova  # noqa: E402

from novakit.app import quitting  # noqa: E402
from novakit.app import single  # noqa: E402

_instance_lock = None
from novakit.setup import flow as setup_flow  # noqa: E402
from novakit.settings import Settings  # noqa: E402
from novakit.voice.speak import pocket  # noqa: E402


def _tighten_permissions():
    for d in (paths.DATA, paths.LOG_DIR, paths.CONFIG_DIR):
        try:
            if d.exists():
                os.chmod(d, 0o700)
                for f in d.rglob("*"):
                    if f.is_dir():
                        os.chmod(f, 0o700)
                    elif f.is_file():
                        os.chmod(f, 0o600)
        except Exception:
            pass


def _prepare_process():
    """What the whole process needs before anything starts."""
    quitting.install_sigterm_handler()    # SIGTERM quits like Ctrl+C, and the launcher does not restart Nova
    autorelease.every_thread()            # each thread frees the macOS objects it made when it ends
    infer.limit_cache()                   # before any model runs: MLX's spare buffers stay small (core/infer.py)
    try:                                  # kill -USR1 <pid> writes every thread's stack to the log (a hang)
        faulthandler.register(signal.SIGUSR1, all_threads=True)
    except Exception:
        pass
    _tighten_permissions()


def main():
    _prepare_process()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default="claude-opus-5-5")
    ap.add_argument("--effort", default="low", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--fast", action=argparse.BooleanOptionalAction, default=True,
                    help="the model's fast mode (default on): about twice as fast, 2x price; --no-fast to turn off")
    ap.add_argument("--voice", default=pocket.DEFAULT_VOICE, choices=pocket.VOICES)
    ap.add_argument("--silence", type=float, default=None,
                    help="seconds of silence that end what you say (default: setting speech.end_silence_ms, 500 ms)")
    ap.add_argument("--key", help="which key file to start with")
    ap.add_argument("--no-overlay", action="store_true")
    ap.add_argument("--no-proactive", action="store_true", help="no morning brief or background checks")
    args = ap.parse_args()
    try:                                  # the model picked in setup or Settings, unless --model was given
        args.model_given = any(a == "--model" or a.startswith("--model=") for a in sys.argv[1:])
        args.model = setup_flow.brain_model(args.model, args.model_given)
    except Exception:
        pass
    global _instance_lock
    _instance_lock = single.take_lock()   # one Nova at a time: an older one still running is stopped first
    single.watch_parent()                 # started by Nova.app: stop with it, never stay behind as an orphan
    telemetry.start(Settings().snapshot)  # anonymous reports: nothing without a key and the switch on
    telemetry.watch_threads()
    telemetry.emit("nova_started")
    try:
        nova = Nova(args)
    except KeyboardInterrupt:             # quit while starting up
        sys.exit(quitting.QUIT_EXIT_CODE)
    except Exception as e:
        telemetry.crash("main", e)
        raise
    quit_on_purpose = False
    try:
        nova.run()
    except KeyboardInterrupt:             # menu bar Quit (control "quit"), SIGTERM or Ctrl+C
        quit_on_purpose = True
        log("\nBye.")
    except Exception as e:
        telemetry.crash("main", e)
        raise
    finally:
        # A second stop signal while closing (the launcher and `nova stop` both send one) must not cut the
        # cleanup short with a traceback; `nova stop` still kills Nova if closing hangs.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        if nova.proactive:
            nova.proactive.stop()
        try:
            sid = nova.brain.session_id
            nova.brain.session_id = None
            if sid:
                nova.brain.store.end_session(sid)   # reflected at next start
        except Exception:
            pass
        nova.audio.close()
        nova.overlay.close()
        try:
            nova.clockwork.stop()
            nova.reminders.stop()
            nova.catch_up.stop()
            nova.activity.stop()
            nova.schedules.stop()
            if getattr(nova, "location", None):
                nova.location.stop()
            nova.timers.stop()              # saved timers ring after the next start
            if nova.companion:
                nova.companion.close()
        except Exception:
            pass
        for closer in (lambda: nova.menubar and nova.menubar.terminate(),
                       lambda: nova.meetings and nova.meetings.stop(),      # its last lines are saved
                       lambda: nova.control.stop(), lambda: nova.ui and nova.ui.stop()):
            try:
                closer()
            except Exception:
                pass
        telemetry.flush(1.0)
    if quit_on_purpose:
        sys.exit(quitting.QUIT_EXIT_CODE)  # Nova.app's launcher stops too, instead of starting Nova again
