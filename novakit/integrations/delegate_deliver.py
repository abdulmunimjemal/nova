"""How a job's end reaches the user: the short version spoken, the long one in the answer card, a build job's document
opened, and the "still working" notes. The spoken summary of a build job says what was made, where, and how the review
went; the card lists the files in the folder. Parallel jobs are delivered one at a time.
"""
from __future__ import annotations

import contextlib
import os
import subprocess
import threading
from pathlib import Path
from novakit.core.log import log as nova_log
from novakit.integrations.delegate_folders import MAX_FILES
from novakit.integrations.delegate_run import PROGRESS_EVERY, PROGRESS_FIRST, Job

CARD_MAX = 3900                                 # the answer card takes up to 4000
_DELIVER_LOCK = threading.Lock()                 # parallel jobs: one spoken note or answer card at a time
_REVIEW_WORDS = {
    "passed": "A review pass checked it and it passed.",
    "fixed": "A review pass found problems and they were fixed.",
    "problems": "A review pass found problems that are not fixed yet; they are on screen.",
    "skipped": "There was no time left to review it.",
    "unchecked": "The review pass could not run.",
}


def _who(brain, job: Job) -> str:
    """The agent's name (the services, when Nova did it itself), with the job number while other jobs are still running."""
    label = " and ".join(job.services) or job.label if job.direct else job.label
    d = getattr(brain, "delegator", None)
    try:
        many = d is not None and any(j is not job for j in d.running_jobs())
    except Exception:
        many = False
    return f"{label} (job {job.num})" if many and job.num else label


def _build_card(job: Job) -> str:
    files = "".join(f"\n- {f}" for f in job.files[:MAX_FILES]) or "\n(no files)"
    review = _REVIEW_WORDS.get(job.review, "")
    return (f"Folder: {job.folder}\n\nFiles:{files}\n\n{job.card}"
            + (f"\n\nReview: {review}" if review else "")
            + (f"\n\nProblems the review found:\n{job.problems}" if job.problems and job.review == "problems"
               else ""))


def _kinds(path: Path) -> set[str]:
    """What macOS says the file is: document, page (a finished one: PDF, text document, slides, sheet) or neither. Anything
    that can run is neither."""
    from AppKit import NSWorkspace        # lazy: the tests and the command line do not need AppKit
    ws = NSWorkspace.sharedWorkspace()
    uti = ws.typeOfFile_error_(str(path), None)[0] or ""
    if any(ws.type_conformsToType_(uti, t) for t in ("public.script", "public.executable", "public.source-code")):
        return set()
    return {name for name, t in (("document", "public.content"), ("page", "public.composite-content"))
            if ws.type_conformsToType_(uti, t)}


def show_files(job: Job, kinds=_kinds, run=subprocess.run) -> str:
    """Opens the one document a build job made, else shows its folder; returns the file it opened or "". What can run is
    never opened."""
    of = {f: kinds(Path(job.folder) / f) for f in job.files if not os.access(Path(job.folder) / f, os.X_OK)}
    for kind in ("page", "document"):
        some = [f for f, k in of.items() if kind in k]
        if len(some) == 1:
            run(["open", str(Path(job.folder) / some[0])], capture_output=True, timeout=10)
            return some[0]
        if some:
            break
    run(["open", job.folder], capture_output=True, timeout=10)
    return ""


def record(brain, job: Job) -> None:
    """Into Nova's history: what was done, and where the whole answer is."""
    with contextlib.suppress(Exception):
        brain.archive("event", f"[{job.label} job {job.id}, {job.status}] {job.answer[:4000] or job.error}",
                      {"agent_job": job.id, "path": job.path})


def deliver(brain, job: Job) -> None:
    """The answer: the long version in the answer card, the short one spoken (or a notification while busy)."""
    nova = getattr(brain, "nova", None)
    who = _who(brain, job)
    if job.status == "cancelled":
        if nova is not None and hasattr(nova, "deliver"):
            with _DELIVER_LOCK:
                nova.deliver({"id": f"delegate-{job.id}", "title": f"Stopped {who}", "body": f"Stopped {who}.",
                              "spoken": "", "suggested_channel": "notify"})
        return
    if job.status == "done":
        body = _build_card(job) if job.mode == "build" else job.card
        card = f"**{who}**\n\n{body}"
        if len(card) > CARD_MAX:
            card = card[:CARD_MAX - 80].rstrip() + f"\n\n(cut short; the full answer is in {job.path or 'Nova'})"
        w = getattr(brain, "wiring", None)
        if w is not None and getattr(w, "drawer", None) is not None:
            try:
                with _DELIVER_LOCK:
                    w.drawer.answer(card, "", turn=getattr(brain, "user_turns", None))
            except Exception:
                pass
        if job.direct:                             # Nova did it itself: there is nobody to name
            spoken = job.spoken
        else:
            before = "".join(f"{lab} could not answer, so I asked {job.label}. " for lab, _ in job.tried[:1] if not job.ways)
            spoken = (before + f"{who} is done. {job.spoken}").strip()
        if job.mode == "build":
            spoken += (f" It is in the folder {Path(job.folder).name}"
                       + (f" in {Path(job.folder).parent.name}." if Path(job.folder).parent.name else ".")
                       + (" " + _REVIEW_WORDS[job.review] if job.review in _REVIEW_WORDS else ""))
            if job.files and nova is not None and not getattr(nova, "call_app", ""):     # never over a call: it may be shared
                try:
                    spoken += " I have opened it for you." if show_files(job) else ""
                except Exception as e:
                    nova_log(f"  (could not open what the agent made: {type(e).__name__})")
        title, body = who if job.direct else f"{who} {'made it' if job.mode == 'build' else 'answered'}", body[:1500]
    else:
        spoken = f"I could not finish that in {' and '.join(job.services) or job.label}: {job.error}." if job.direct else f"{who} could not finish: {job.error}."
        title, body = f"{who} could not finish", job.error
        if job.mode == "build" and job.files:
            spoken += f" What it made so far is in the folder {Path(job.folder).name}."
            body += f"\nFolder: {job.folder}"
    record(brain, job)
    if nova is not None and hasattr(nova, "deliver"):
        with _DELIVER_LOCK:
            nova.deliver({"id": f"delegate-{job.id}", "title": title, "body": body + (
                f"\n(Full answer: {job.path})" if job.path else ""), "spoken": spoken, "suggested_channel": "speak"})


def progress(brain, job: Job, seconds: float) -> None:
    nova = getattr(brain, "nova", None)
    if nova is None or not hasattr(nova, "deliver"):
        return
    who = _who(brain, job)
    doing = f"I am still working on it in {who}" if job.direct else f"{who} is still working on it"
    first = seconds < PROGRESS_FIRST + PROGRESS_EVERY / 2
    with _DELIVER_LOCK:
        nova.deliver({"id": f"delegate-{job.id}-{int(seconds)}", "title": f"{who} is still working" if not job.direct else f"Still working in {who}",
                      "body": f"{doing} ({int(seconds // 60)} min so far).",
                      "spoken": f"{doing}." if first else "",
                      "suggested_channel": "speak" if first else "notify"})
