"""Pictures of every setup step, in sample mode, light and dark, plus one PDF with all of them in order.

Nothing appears on screen and nothing changes on this Mac: a sample-mode window server (throwaway data,
no ui.port or ui.token written) and a headless Chrome with a throwaway profile (novakit/ui/shots.py).

    .venv/bin/python -m novakit.ui.setup_shots OUT_DIR [--pdf NAME.pdf]
"""
from __future__ import annotations

import argparse
import html
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from novakit.ui import shots  # noqa: E402
from novakit.ui import server as uiserver  # noqa: E402
from novakit.setup.flow import STEPS  # noqa: E402
from novakit.voice.listen import downloads as md  # noqa: E402

W, H = 1000, 900


def _arrange(su, name: str) -> str:
    """Put the sample setup into the state the picture shows. Returns extra query text for the page."""
    store = su.store()
    store.save({"consent": False, "setup": {}})
    su.job = None
    su.b.__dict__.pop("permissions", None)
    su.b.__dict__.pop("connections_sample", None)
    su.mascot = {"mood": "hello", "say": "", "title": ""}
    at = lambda step, **kw: store.update(step=step, seen=list(STEPS[: STEPS.index(step) + 1]), **kw)      # noqa: E731
    base = {"provider": "anthropic", "model": "claude-haiku-5-5"}
    if name == "name":
        return ""
    job = su.job = md.SampleJob(su.plan())
    job.state, job.done, job.current = "running", int(job.total * 0.42), job.items[0].name
    job._samples.clear()
    job._samples.append((job.clock() - 30, 0))
    if name in ("provider", "provider-more"):
        at("provider", choices=dict(base))
        return "&open=more" if name == "provider-more" else ""
    if name.startswith("key-server"):
        at("provider", choices={"provider": "openai-compatible"})
        su.store().update(keys={})
        if name == "key-server-fail":
            su.connect_server("http://localhost:8000/v1", "offline")
        return ""
    if name == "key-chatgpt":
        at("provider", choices={"provider": "chatgpt", "model": "default"})
        return ""
    if name.startswith("key"):
        at("provider", choices=dict(base))
        sample = {"key-fail": "nocredit", "key-region": "region", "key-ok": "works"}.get(name)
        if sample:
            su.test_key("anthropic", f"sk-ant-demo-{sample}")
        return ""
    if name.startswith("model-openrouter"):
        model = "acme/bad-model" if name == "model-openrouter-fail" else "google/gemini-3.1-flash-lite"
        su.test_key("openrouter", "sk-or-demo-works")
        at("model", choices={"provider": "openrouter", "model": model})
        if name != "model-openrouter":
            su.check_model(model, "openrouter")
        return "" if name == "model-openrouter-fail" else "&open=models"
    su.test_key("anthropic", "sk-ant-demo-works")
    if name == "model":
        at("model", choices=dict(base))
        return ""
    store.update(consent=True)
    su._apply({"user.name": "Sam"})
    if name == "permissions":
        at("permissions", choices=dict(base))
        # A new Mac: the microphone is on, the rest is not yet (the sample backend reports all on).
        su.b.permissions = lambda: {"permissions": [{"name": "Microphone", "ok": True},
                                                    {"name": "Accessibility", "ok": False},
                                                    {"name": "Screen Recording", "ok": False}], "all_ok": False}
        return ""
    if name.startswith("voice"):
        at("voice", choices=dict(base))
        tried = [{"score": 0.31, "needed": 0.45, "snr_db": 18}]
        page = {"voice": {}, "voice-learning": {"state": "learning", "have": 1, "hears": True}, "voice-test": {"state": "testing", "have": 0},
                "voice-again": {"state": "learning", "fails": tried}, "voice-failed": {"state": "failed", "fails": tried * 2},
                "voice-learned": {"state": "learned", "passed": True}}[name]
        su.nova = lambda cmd: {"ok": True, "state": "off", "have": 0, "need": 3, "note": "", "fails": [], "passed": False, "hears": False,
                               "listening": name in ("voice-learning", "voice-test", "voice-again"), **page}
        su.voice = lambda do, fn=type(su).voice: fn(SimpleNamespace(fake=False, nova=su.nova, permission_cards=su.permission_cards), do)
        return ""
    if name.startswith("look"):
        at("look", choices=dict(base))
        su._apply({"mascot.style": "avatar" if name.startswith("look-avatar") else "mascot", "mascot.avatar_follows_voice": True,
                   "voice.name": "fantine" if name in ("look-avatar-high", "look") else "alba",
                   "persona.pronouns": "they" if name == "look-avatar-they" else "auto"})
        return "&tab=" + name.rsplit("-", 1)[1].capitalize() if name in ("look-avatar-hair", "look-avatar-extras") else ""
    if name == "ready":
        job.state, job.done = "done", job.total
    su.b.connections_sample = {"groups": [], "looking": name == "ready-wait", "on": True} if name != "ready" else None
    if name == "ready":
        su.b.__dict__.pop("connections_sample", None)
    at("ready", choices=dict(base))
    return ""


SCENES = [   # (name, caption)
    ("name", "1. Hello, your name, and the one-time download: one button for both."),
    ("provider", "2. Whose AI Nova thinks with, and its key right under it. The key is kept in the Mac's Keychain."),
    ("provider-more", "2a. Two more ways, and the Demo model, one quiet link away."),
    ("key-fail", "2b. Key problem: the mascot turns red and says what is wrong (no credit here) and how to fix it."),
    ("key-region", "2c. Another problem: the company does not serve this country, with the fix."),
    ("key-ok", "2d. The key works. Setup goes on by itself."),
    ("key-chatgpt", "2e. ChatGPT plan: no key. Nova checks that the Codex app is signed in."),
    ("key-server", "2f. Another server: any address that speaks the OpenAI API, also one on this Mac."),
    ("key-server-fail", "2g. The server does not answer: what is wrong, and what to do. Nothing is saved until it answers."),
    ("model", "3. The model: the fastest good one is picked; Agree and Continue is the consent."),
    ("model-openrouter", "3a. Change: a searchable list of the provider's models. The one you pick is tried with one small request."),
    ("model-openrouter-fail", "3b. A model that did not work. The mascot turns red with the reason."),
    ("permissions", "4. Permissions: all on one page. Each turns green by itself once it is on."),
    ("voice", "5. Optional: Nova learns your voice."),
    ("voice-learning", "5a. Three sentences, one at a time. The card lights up while Nova hears you."),
    ("voice-test", "5b. One more sentence, to test it."),
    ("voice-learned", "5c. It was you. Learned."),
    ("voice-again", "5d. The test failed: learned once more, from the start."),
    ("voice-failed", "5e. It failed twice: skipped, nothing kept, and a ready report if you want to send one."),
    ("look", "6. Optional: the voice, the pronouns, with a sample, and the mascot's colour, antenna tip and cheeks."),
    ("look-avatar", "6a. Or an avatar: until you dress it, it goes with the voice (a lower one here)."),
    ("look-avatar-high", "6b. A higher voice, and the avatar that goes with it."),
    ("look-avatar-they", "6b2. Pronouns picked by hand stay, whatever the voice."),
    ("look-avatar-hair", "6c. The avatar's hair."),
    ("look-avatar-extras", "6d. Headwear, glasses and earrings."),
    ("ready-wait", "7. Nova tries out every part of itself, and waits for the download when it is not done yet."),
    ("ready", "7a. Everything works, with what is already connected and the reports switch. Start Talking."),
]


def pdf(pages: list[tuple[Path, Path, str]], out: Path) -> bool:
    """One PDF, one step per page (light and dark side by side), each with its caption."""
    exe = shots.chrome()
    if not exe:
        return False
    body = []
    for light, dark, cap in pages:
        body.append(f'<section><p>{html.escape(cap)}</p><div class="pair"><img src="{light.name}">'
                    f'<img src="{dark.name}"></div></section>')
    doc = ("<!DOCTYPE html><html><head><meta charset='utf-8'><style>"
           "@page{size:A4 landscape;margin:10mm}body{font:14px -apple-system,Helvetica,sans-serif;color:#1d1b2b;margin:0}"
           "section{page-break-after:always;height:180mm;display:flex;flex-direction:column}"
           "section:last-child{page-break-after:auto}p{font-weight:600;font-size:16px;margin:0 0 6mm}"
           ".pair{display:flex;gap:6mm;flex:1;min-height:0}.pair img{flex:1;min-width:0;max-height:100%;object-fit:contain;"
           "border-radius:3mm;box-shadow:0 0 0 .3mm #ddd}h1{font-size:26px;margin:0 0 4mm}"
           "</style></head><body>"
           "<section><h1>Nova setup preview</h1><p>Every step of the new first-run setup, drawn in sample mode "
           "(light on the left, dark on the right). Nothing on this Mac was changed to make these.</p>"
           f"<div class='pair'><img src='{pages[0][0].name}'></div></section>" + "".join(body) + "</body></html>")
    src = out.parent / "_preview.html"
    src.write_text(doc)
    prof = tempfile.mkdtemp(prefix="nova-pdf-")
    try:
        subprocess.run([exe, "--headless=new", f"--user-data-dir={prof}", "--no-first-run", "--disable-gpu",
                        "--no-pdf-header-footer", f"--print-to-pdf={out}", src.as_uri()], capture_output=True, timeout=120)
    finally:
        shutil.rmtree(prof, ignore_errors=True)
        src.unlink(missing_ok=True)
    return out.exists() and out.stat().st_size > 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Render every setup step offscreen, in sample mode.")
    ap.add_argument("out")
    ap.add_argument("--pdf", default="Nova-setup-preview.pdf")
    ap.add_argument("--only", default="")
    args = ap.parse_args(argv)
    out = Path(args.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    srv = uiserver.start_server(fake=True, write_files=False)
    su = srv.backend.setup()
    pages = []
    try:
        for i, (name, cap) in enumerate(SCENES, 1):
            if args.only and name not in args.only.split(","):
                continue
            made = []
            for theme in ("light", "dark"):
                extra = _arrange(su, name)
                target = out / f"{i:02d}-{name}-{theme}.png"
                url = uiserver.page_url(srv.port, srv.token, f"setup.html?shot=1{extra}")
                if shots.render(url, target, (W, H), theme, 2500):
                    made.append(target)
                    print(target)
            if len(made) == 2:
                pages.append((made[0], made[1], cap))
    finally:
        srv.stop()
    if pages and args.pdf:
        p = out / args.pdf
        if pdf(pages, p):
            print(p)
    return 0 if pages else 1


if __name__ == "__main__":
    sys.exit(main())
