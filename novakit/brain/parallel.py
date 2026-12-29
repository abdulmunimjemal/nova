"""Tool calls that run at the same time.

A model reply can hold several tool calls. Work on the screen has one pointer and one keyboard, so those calls run
one after another, in order. Looking things up does not touch the screen: such calls run beside each other and
beside the screen steps, so three lookups take as long as the slowest one, not their sum.

    EARLY      only reads: starts the moment its call is complete, while the model still writes the rest
    TOGETHER   also runs beside the others, but only once the whole reply is there (a retried reply could
               otherwise start it twice)

Every call still goes through Brain.run_tool, with its checks. A stop does not wait for a lookup."""

import threading
from concurrent.futures import Future
from novakit.hands import act_result
from novakit.core.log import log
from novakit.safety import redact

EARLY = {"check_email", "read_email", "calendar", "recall", "recent_activity", "recent_notifications", "think_hard"}
TOGETHER = EARLY | {"morning_brief", "check_now"}
STOPPED = "Not finished: the user stopped it."


def start(brain, name: str, inp: dict, result: dict | None = None, early: bool = False) -> Future:
    """Run one call on its own thread. A reply to words heard without the wake word waits for the "is this for
    me?" answer first (result["addressed"]), as the screen tools do."""
    fut: Future = Future()
    log(f"  [tool, {'early' if early else 'at the same time'}] {name} {redact.input_line(name, inp)}")

    def work():
        try:
            box = (result or {}).get("addressed")
            if box is not None:
                box["event"].wait(3.5)
                if box["p"] is not None and box["p"] < 0.5:
                    fut.set_result("Not run: this was not said to you.")
                    return
            fut.set_result(brain.run_tool(name, inp))
        except Exception as e:
            fut.set_result(f"Error: {redact.error_text(e)}")
    threading.Thread(target=work, daemon=True, name=f"tool-{name}").start()
    return fut


def early(brain, block, result: dict):
    """A finished call in a reply that is still streaming: start it when it only reads."""
    guard = result.get("guard")
    if block.name not in EARLY or (guard is not None and guard.attempt > 0):
        return
    inp, running = block.input, result.setdefault("running", {})
    if not isinstance(inp, dict) or block.id in running or any(r[1:] == (block.name, inp) for r in running.values()):
        return
    if block.name == "think_hard" and any(r[1] == "think_hard" for r in running.values()):
        return                                  # one per reply (conversation.ONCE_PER_REPLY)
    running[block.id] = (start(brain, block.name, inp, result, early=True), block.name, inp)


def finish(fut: Future, interrupt: threading.Event):
    """The call's result, or STOPPED when the user stops first (the lookup ends on its own, unused)."""
    while True:
        try:
            return fut.result(timeout=0.05)
        except TimeoutError:
            if interrupt.is_set():
                return STOPPED


def run_calls(brain, blocks, result: dict, interrupt: threading.Event, duplicate) -> list[tuple]:
    """Run a reply's tool calls; [(block, input, output, was it a repeat)] in the reply's own order. Lookups run at
    the same time; the rest run here, in order. `duplicate(name, input)`: the answer for a repeated call, or ""."""
    running, outs, waiting = result.get("running") or {}, {}, {}
    ready = result.get("early") or {}
    inputs = {b.id: b.input if isinstance(b.input, dict) else {} for b in blocks}
    repeats = {b.id: duplicate(b.name, inputs[b.id]) for b in blocks}
    lookups = [b for b in blocks if not repeats[b.id] and b.id not in ready and b.name in TOGETHER]
    for b in lookups:
        if b.id in running:
            waiting[b.id] = running[b.id][0]
        elif len(blocks) > 1:
            waiting[b.id] = start(brain, b.name, inputs[b.id])
    for b in blocks:
        if repeats[b.id]:
            outs[b.id] = repeats[b.id]
        elif b.id in ready:
            outs[b.id] = ready[b.id]
        elif b.id not in waiting:
            log(f"  [tool] {b.name} {redact.input_line(b.name, inputs[b.id])}")
            outs[b.id] = STOPPED if interrupt.is_set() else brain.run_tool(b.name, inputs[b.id])
    for i, fut in waiting.items():
        outs[i] = finish(fut, interrupt)
    # The model reads text: a result that was a value for the code around it (an act result) becomes its text here.
    return [(b, inputs[b.id], act_result.as_text(outs[b.id]), bool(repeats[b.id])) for b in blocks]
