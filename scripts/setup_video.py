"""The setup film in the documentation: the real setup pages in sample mode, told by Nova's own voice.

    .venv/bin/python scripts/setup_video.py docs/media      # setup.mp4, setup.vtt (captions) and setup.jpg (the first picture)

Nothing real is set up and nothing is seen or heard while it runs: the window server plays its sample data
(novakit/ui/server.py --fake) to a hidden Chrome, and the voice goes to a file. Run it again when setup changes; a step that is
not where the film expects it stops it. Needs ffmpeg, Google Chrome and Nova's voice."""
from __future__ import annotations

import asyncio
import base64
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import numpy as np
import soundfile
import websocket

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from novakit.ui import server, shots  # noqa: E402
from novakit.voice.speak import pocket  # noqa: E402

SIZE, SHARP = (1040, 720), 1.85         # the page, and pixels for each of its points
RATE = 48000
BREATH = 0.55               # seconds between the end of a line and the next page
SAID = {
    "hello": "Hi, I'm Nova. Let's get you set up. First, what should I call you?",
    "download": "These are the parts of me that live on your Mac. They hear you, speak to you, and make the quick decisions. "
                "They arrive while we go on.",
    "brain": "For harder things I ask a bigger model. You choose whose it is, and you pay them directly.",
    "key": "Paste your key, and I try it out. It goes into your Keychain, and nowhere else.",
    "model": "I picked a fast model that can do the job. Nothing is sent before you agree.",
    "permissions": "Now macOS asks for three permissions. The microphone, so that I can hear you. And two more, so that I can read the "
                   "screen, and click and type for you.",
    "voice": "If you like, read three sentences to me. Then I can tell you from other people, and from the television.",
    "test": "One more, to see whether I learned it.",
    "ready": "That's it. From now on, just say: Hey Nova.",
}
POINTER = """(() => { const p = document.createElement('div'); p.id = 'film-pointer';
p.style.cssText = 'position:fixed;z-index:99999;left:520px;top:780px;width:22px;height:22px;margin:-11px;border-radius:50%;pointer-events:none;' +
  'background:rgba(98,80,222,.35);border:2px solid #6250de;transition:left .6s cubic-bezier(.3,0,.2,1),top .6s cubic-bezier(.3,0,.2,1),transform .15s';
document.body.append(p); })()"""


def voices() -> dict[str, np.ndarray]:
    nova = pocket.PocketVoice()
    return {k: np.concatenate(list(nova.stream(text, pocket.DEFAULT_VOICE))) for k, text in SAID.items()}


class Film:
    """One page of a hidden Chrome, filmed from begin() on."""

    def __init__(self, ws, folder: Path):
        self.ws, self.folder = ws, folder
        self.n, self.waiting, self.frames, self.t0 = 0, {}, [], 0.0
        self.reader = asyncio.create_task(self._read())

    async def _read(self):
        loop = asyncio.get_running_loop()
        while True:
            try:
                m = json.loads(await loop.run_in_executor(None, self.ws.recv))
            except (websocket.WebSocketException, OSError, ValueError):
                return                                  # the film is over
            if "id" in m:
                self.waiting.pop(m["id"]).set_result(m)
            elif m.get("method") == "Page.screencastFrame":
                p, path = m["params"], self.folder / f"{len(self.frames):05}.jpg"
                path.write_bytes(base64.b64decode(p["data"]))
                self.frames.append((time.monotonic(), path))
                await self._send("Page.screencastFrameAck", {"sessionId": p["sessionId"]})

    async def _send(self, method, params):
        self.n += 1
        self.waiting[self.n] = asyncio.get_running_loop().create_future()
        answer = self.waiting[self.n]
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        return answer

    async def cmd(self, method, **params):
        return (await (await self._send(method, params))).get("result", {})

    async def js(self, code):
        r = await self.cmd("Runtime.evaluate", expression=code, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"]["exception"].get("description"))
        return r["result"].get("value")

    async def until(self, code, seconds=30.0):
        end = time.monotonic() + seconds
        while not await self.js(code):
            if time.monotonic() > end:
                raise SystemExit(f"The setup pages changed. Not seen: {code}\nThe page says:\n{await self.js('document.body.innerText')}")
            await asyncio.sleep(0.05)

    async def title(self, text):
        await self.until(f"document.getElementById('su-title')?.textContent == {json.dumps(text)}")

    async def click(self, find):
        """Move the pointer to the element that the script finds, and press it."""
        at = f"(() => {{ const e = {find}; if (!e || e.disabled) return null; const r = e.getBoundingClientRect();" \
             "return [r.x + r.width / 2, r.y + r.height / 2]; })()"
        await self.until(f"!!{at}")
        x, y = await self.js(at)
        await self.js(f"(() => {{ const p = document.getElementById('film-pointer'); p.style.left = '{x}px'; p.style.top = '{y}px'; }})()")
        await asyncio.sleep(0.75)
        await self.js("document.getElementById('film-pointer').style.transform = 'scale(.7)'")
        await asyncio.sleep(0.15)
        await self.js("document.getElementById('film-pointer').style.transform = ''")
        await self.js(f"({find}).click()")

    async def button(self, text):
        await self.click("[...document.querySelectorAll('button')].find(b => b.offsetParent && (b.innerText.trim().startsWith(%s) || "
                         "b.querySelector('b')?.textContent == %s))" % (json.dumps(text), json.dumps(text)))

    async def type(self, selector, text, pause=0.09):
        await self.until(f"!!document.querySelector({json.dumps(selector)})")
        await self.js(f"document.querySelector({json.dumps(selector)}).focus()")
        for c in text:
            await self.cmd("Input.insertText", text=c)
            await asyncio.sleep(pause)


async def play(film: Film, url: str, su, said: dict[str, np.ndarray]) -> list[tuple[str, float]]:
    """Go through setup. When each line begins, in seconds from the start of the film."""
    began: list[tuple[str, float]] = []
    over = 0.0

    async def say(name):
        nonlocal over
        await asyncio.sleep(max(0.0, over + BREATH - time.monotonic()))
        began.append((name, time.monotonic() - film.t0))
        over = time.monotonic() + len(said[name]) / RATE

    async def heard():
        await asyncio.sleep(max(0.0, over + BREATH / 2 - time.monotonic()))

    await film.cmd("Page.enable")
    await film.cmd("Emulation.setDeviceMetricsOverride", width=SIZE[0], height=SIZE[1], deviceScaleFactor=SHARP, mobile=False)
    await film.cmd("Page.navigate", url=url)
    await film.until("!!document.getElementById('su-title')")
    await film.title("Hi, I'm Nova.")
    await film.js(POINTER)
    await film.cmd("Page.startScreencast", format="jpeg", quality=92, maxWidth=int(SIZE[0] * SHARP), maxHeight=int(SIZE[1] * SHARP))
    film.t0 = time.monotonic()
    await say("hello")
    await asyncio.sleep(2.6)
    await film.type(".su-key", "Sam", 0.18)
    await heard()
    await film.button("Continue")
    await film.title("Let me move in")
    await say("download")
    await heard()
    await film.button("Download")
    await film.title("Give me a brain")
    await say("brain")
    await asyncio.sleep(1.5)
    await film.button("OpenRouter")
    await heard()
    await film.button("Continue")
    await say("key")
    await film.type(".su-keyrow input", "demo-works-0123456789", 0.05)
    await heard()
    await film.button("Test")
    await film.title("Your model")
    await say("model")
    await heard()
    await film.button("Agree and Continue")
    await film.title("Let me help")
    await say("permissions")
    await heard()
    await film.button("Continue")
    await film.title("Want me to know your voice?")
    await say("voice")
    await heard()
    await film.button("Learn My Voice")
    await film.title("Let's see if I learned it")
    await say("test")
    await film.title("That was you")
    await asyncio.sleep(1.2)
    su.job.state = "done"
    await film.button("Continue")
    await film.title("Let's talk")
    await say("ready")
    await heard()
    await asyncio.sleep(1.2)
    await film.cmd("Page.stopScreencast")
    return began


def clock(s: float) -> str:
    return f"{int(s // 3600):02}:{int(s // 60) % 60:02}:{s % 60:06.3f}"


def captions(began, said) -> str:
    """One caption for a sentence or two; a line's sentences share its time by their length."""
    out = ["WEBVTT", ""]
    for name, at in began:
        parts = pocket.sentences(SAID[name])
        whole, total = len(said[name]) / RATE, sum(map(len, parts))
        for p in parts:
            end = at + whole * len(p) / total
            out += [f"{clock(at)} --> {clock(end)}", p, ""]
            at = end
    return "\n".join(out)


async def make(out: Path) -> None:
    said = voices()
    srv = server.start_server(fake=True, write_files=False)
    tmp = Path(tempfile.mkdtemp(prefix="nova-film-"))
    chrome = subprocess.Popen([shots.chrome(), "--headless=new", f"--user-data-dir={tmp / 'profile'}", "--no-first-run", "--mute-audio",
                               "--disable-gpu", "--remote-debugging-port=0", "--blink-settings=preferredColorScheme=1",
                               f"--window-size={SIZE[0]},{SIZE[1]}", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    try:
        port = next(m[1] for line in chrome.stderr if (m := re.search(r"127\.0\.0\.1:(\d+)/", line)))
        page = next(t for t in json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json")) if t["type"] == "page")
        ws = websocket.create_connection(page["webSocketDebuggerUrl"], suppress_origin=True)
        film = Film(ws, tmp)
        began = await play(film, f"http://127.0.0.1:{srv.port}/setup.html#token={srv.token}", srv.backend.setup(), said)
        length = time.monotonic() - film.t0
        ws.close()
        sound = np.zeros(int(length * RATE), dtype=np.float32)
        for name, at in began:
            i = int(at * RATE)
            sound[i:i + len(said[name])] += said[name][:len(sound) - i]
        soundfile.write(tmp / "voice.wav", sound, RATE)
        shown = [(max(0.0, t - film.t0), p) for t, p in film.frames]
        lines = []
        for (t, p), nxt in zip(shown, [*[t for t, _p in shown[1:]], length]):
            lines += [f"file '{p}'", f"duration {max(nxt - t, 0.001):.4f}"]
        (tmp / "frames.txt").write_text("\n".join([*lines, f"file '{shown[-1][1]}'"]))
        out.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", tmp / "frames.txt", "-i", tmp / "voice.wav",
                        "-vf", "fps=30,scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p", "-c:v", "libx264", "-crf", "24", "-preset", "slow",
                        "-af", "loudnorm=I=-16:TP=-1.5", "-ar", "48000", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
                        "-t", f"{length:.2f}", out / "setup.mp4"], check=True)
        (out / "setup.vtt").write_text(captions(began, said))
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "2", "-i", out / "setup.mp4", "-frames:v", "1", out / "setup.jpg"], check=True)
        print(f"{out / 'setup.mp4'}: {length:.0f} s, {(out / 'setup.mp4').stat().st_size / 1e6:.1f} MB, {len(shown)} pictures")
    finally:
        chrome.terminate()
        chrome.wait()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1].startswith("-"):
        sys.exit(__doc__)
    asyncio.run(make(Path(sys.argv[1])))
