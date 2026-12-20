"""Nova at work, for the website and the README: the real model and Nova's real steps on web pages, in real time.

    .venv/bin/python scripts/demo_film.py docs/media              # walk.webp, the README's picture, and the whole film (not in the repository)
    .venv/bin/python scripts/demo_film.py docs/media --keep DIR   # keep the recorded scenes in DIR, and use those that are there

Each scene is recorded in a hidden Chrome (scripts/demo/record.py) with a home of its own: nothing of this Mac's Nova is
read, seen, heard or changed. Then the pictures are put on a stage with the words, at the speed they came: nothing is
sped up or left out, from the end of the request to the answer. Costs a few cents of the Anthropic key on this Mac.
Needs ffmpeg, img2webp, Google Chrome and Nova's voices. The film is made on two sample pages; walk.webp, the silent
picture in the README, on the real map site."""
from __future__ import annotations

import argparse
import base64
import bisect
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path

import numpy as np
import soundfile
import websocket

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from novakit.ui import shots  # noqa: E402
from novakit.voice.speak import pocket  # noqa: E402
from setup_video import RATE, clock  # noqa: E402

PAGE, FPS = (1100, 700), 30
HEARD = 0.35                # seconds from the last word to the start of the work: the end of the sentence is noticed on the Mac
REST = 0.7                  # after the last word of an answer
DEMO = ROOT / "scripts" / "demo"
SCENES = [
    ("budget", (DEMO / "budget.html").as_uri(), "Budget", "Add internet, sixty a month. What does that leave me for savings?", "done()"),
    ("mail", (DEMO / "desk.html").as_uri(), "Mail and calendar",
     "Find a free hour on Thursday, move my call with Maya there, and write her back.", "done()"),
    ("map", "https://www.openstreetmap.org/directions", "openstreetmap.org", "Show me the walk from the Louvre to the Eiffel Tower. How long does it take?",
     "/Distance/.test(document.body.innerText)"),
]
FILM, SILENT = ("budget", "mail"), ("map",)


def api_key() -> str:
    from novakit.brain.providers import keys
    from novakit.settings import Settings
    services = str((Settings().get().get("keys") or {}).get("services") or "Nova")
    found = keys.anthropic_keys(use_keychain=True, services=tuple(s.strip() for s in services.split(",")))
    return found[0][1] if found else sys.exit("No Anthropic key on this Mac.")


def record(folder: Path, url: str, ask: str, check: str, key: str) -> None:
    folder.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="nova-film-", dir="/tmp") as d:
        data = Path(d) / "home/Library/Application Support/Nova"
        data.mkdir(parents=True)
        (data / "settings.json").write_text(json.dumps({"keys": {"keychain": False}, "mcp": {"enabled": False}, "user": {"name": "Sam"}}))
        env = {k: v for k, v in os.environ.items() if not k.startswith("NOVA_") and not k.endswith("_API_KEY")}
        env.update(HOME=str(Path(d) / "home"), NOVA_DATA_DIR=str(data), ANTHROPIC_API_KEY=key, NOVA_MODEL="claude-haiku-5-5", BENCH_PORT="9341")
        r = subprocess.run([sys.executable, DEMO / "record.py", folder, url, *map(str, PAGE), ask, check], env=env, capture_output=True,
                           text=True, timeout=180)
    (folder / "log.txt").write_text(r.stdout + r.stderr)
    if not (folder / "scene.json").is_file():
        sys.exit(f"{folder.name} was not recorded:\n{(r.stdout + r.stderr)[-1500:]}")


class Line:
    """Words said by one voice from a moment on."""

    def __init__(self, voice, who: str, text: str, at: float):
        self.who, self.text, self.at = who, text, at
        self.sound = np.concatenate(list(voice.stream(text, "javert" if who == "you" else pocket.DEFAULT_VOICE)))
        self.end = at + len(self.sound) / RATE

    def spoken(self, t: float) -> int:
        """How many words are out by now, by their share of the letters."""
        words = self.text.split(" ")
        share = np.cumsum([len(w) + 1 for w in words]) / (len(self.text) + 1)
        return int(np.searchsorted(share, (t - self.at) / (self.end - self.at), side="right")) + 1


def plan(voice, folder: Path, start: float, title: str) -> dict:
    """When everything of one scene happens, in seconds of the film."""
    s = json.loads((folder / "scene.json").read_text())
    if not s["done"]:
        sys.exit(f"{folder.name}: Nova did not finish this one. Record it again.")
    lines = [Line(voice, "you", s["ask"], start + 0.7)]
    zero = lines[0].end + HEARD
    said: list[list] = []
    for t, text in s["said"]:                 # what came together is said together
        if said and t - said[-1][0] < 1.5:
            said[-1][1] += " " + text
        else:
            said.append([t, text])
    for t, text in said:
        lines.append(Line(voice, "nova", text, max(zero + t, lines[-1].end + 0.15)))
    return {"title": title, "start": start, "zero": zero, "lines": lines, "took": s["took"], "end": max(lines[-1].end, zero + s["took"]) + REST,
            "shots": [(zero + t, (folder / p).as_uri()) for t, p in s["frames"]],
            "clicks": [(zero + t, (c["x"], c["y"])) for t, c in s["clicks"] if c["x"] or c["y"]]}


def picture(scene: dict, t: float) -> dict:
    """What the stage shows at one moment of a scene."""
    times = [x for x, _ in scene["shots"]]
    line = [x for x in scene["lines"] if x.at <= t][-1:] or scene["lines"][:1]
    line, clicks = line[0], scene["clicks"]
    i = bisect.bisect_right([c for c, _ in clicks], t)
    pointer, press = None, None
    if clicks and t > clicks[0][0] - 0.5:
        a, b = clicks[max(i - 1, 0)], clicks[min(i, len(clicks) - 1)]
        lead = min(0.35, max(0.01, b[0] - a[0]))
        k = min(1.0, max(0.0, (t - (b[0] - lead)) / lead)) if b[0] > a[0] else 1.0
        k = k * k * (3 - 2 * k)
        pointer = [a[1][j] + (b[1][j] - a[1][j]) * k for j in (0, 1)]
        if i and t - clicks[i - 1][0] < 0.45:
            press = (t - clicks[i - 1][0]) / 0.45
    talking = line.at <= t < line.end
    return {"shot": scene["shots"][max(0, bisect.bisect_right(times, t) - 1)][1], "title": scene["title"], "who": line.who, "words": line.text,
            "spoken": line.spoken(t) if t >= line.at else 0, "talk": talking, "t": t, "pointer": pointer, "press": press,
            "clock": None if t < scene["lines"][0].end else round(min(t - scene["lines"][0].end, scene["took"] + HEARD), 1),
            "fade": min(1.0, (t - scene["start"]) / 0.4, max(0.0, (scene["end"] - t) / 0.3)), "end": False}


def captions(lines: list[Line]) -> str:
    out = ["WEBVTT", ""]
    for x in lines:
        parts = pocket.sentences(x.text)
        at, total = x.at, sum(map(len, parts))
        for p in parts:
            end = at + (x.end - x.at) * len(p) / total
            out += [f"{clock(at)} --> {clock(end)}", f"<v {'You' if x.who == 'you' else 'Nova'}>{p}", ""]
            at = end
    return "\n".join(out)


def stage(pictures: list[dict], out: Path, tmp: Path, quality: str = "23") -> None:
    """Every picture of the film, drawn by a hidden Chrome and handed to ffmpeg."""
    chrome = subprocess.Popen([shots.chrome(), "--headless=new", f"--user-data-dir={tmp / 'profile'}", "--no-first-run", "--use-mock-keychain",
                               "--allow-file-access-from-files", "--remote-debugging-port=0", "--window-size=1600,1000",
                               (DEMO / "stage.html").as_uri()], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    film = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(FPS), "-c:v", "mjpeg", "-i", "-",
                             "-vf", "format=yuv420p", "-c:v", "libx264", "-crf", quality, "-preset", "slow", out], stdin=subprocess.PIPE)
    try:
        port = next(m[1] for line in chrome.stderr if (m := re.search(r"127\.0\.0\.1:(\d+)/", line)))
        threading.Thread(target=chrome.stderr.read, daemon=True).start()       # nobody reads it: a full pipe would stop Chrome
        page = next(t for t in json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json")) if t["type"] == "page")
        ws, n = websocket.create_connection(page["webSocketDebuggerUrl"], suppress_origin=True, timeout=60), 0

        def call(method, **params):
            nonlocal n
            n += 1
            ws.send(json.dumps({"id": n, "method": method, "params": params}))
            while (m := json.loads(ws.recv())).get("id") != n:
                pass
            if "error" in m or "exceptionDetails" in m["result"]:
                raise RuntimeError(json.dumps(m)[:600])
            return m["result"]
        call("Emulation.setDeviceMetricsOverride", width=1600, height=1000, deviceScaleFactor=1, mobile=False)
        while call("Runtime.evaluate", expression="document.readyState + typeof show")["result"]["value"] != "completefunction":
            pass
        for p in pictures:
            call("Runtime.evaluate", expression=f"show({json.dumps(p)})", awaitPromise=True)
            film.stdin.write(base64.b64decode(call("Page.captureScreenshot", format="jpeg", quality=93)["data"]))
        film.stdin.close()
        if film.wait():
            sys.exit("ffmpeg could not write the film.")
    finally:
        chrome.kill()
        film.kill()


def edit(voice, names, takes: Path) -> tuple[list[dict], float]:
    """The scenes of one film one after the other, and how long it is without the last picture."""
    scenes, at = [], 0.0
    for name, _url, title, _ask, _check in SCENES:
        if name in names:
            scenes.append(plan(voice, takes / name, at, title))
            at = scenes[-1]["end"]
    return scenes, at


def pictures(scenes: list[dict], length: float, fps: int) -> list[dict]:
    out = []
    for i in range(int(length * fps)):
        t = i / fps
        s = next((s for s in scenes if t < s["end"]), None)
        out.append(picture(s, t) if s else {"end": True, "fade": min(1.0, (t - scenes[-1]["end"]) / 0.4)})
    return out


def film(voice, takes: Path, out: Path, tmp: Path) -> None:
    scenes, at = edit(voice, FILM, takes)
    length = at + 2.4
    sound = np.zeros(int(length * RATE) + RATE, dtype=np.float32)
    lines = [x for s in scenes for x in s["lines"]]
    for x in lines:
        i = int(x.at * RATE)
        sound[i:i + len(x.sound)] += x.sound
    soundfile.write(tmp / "voice.wav", sound[:int(length * RATE)], RATE)
    stage(pictures(scenes, length, FPS), tmp / "film.mp4", tmp)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", tmp / "film.mp4", "-i", tmp / "voice.wav", "-c:v", "copy", "-af",
                    "loudnorm=I=-16:TP=-1.5", "-ar", "48000", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", out / "demo.mp4"], check=True)
    (out / "demo.vtt").write_text(captions(lines))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{scenes[0]['end'] - REST:.2f}", "-i", out / "demo.mp4", "-frames:v", "1",
                    out / "demo.jpg"], check=True)
    print(f"demo.mp4: {length:.0f} s, {(out / 'demo.mp4').stat().st_size / 1e6:.1f} MB; " + ", ".join(f"{s['title']} {s['took']:.1f} s" for s in scenes))


def silent(voice, takes: Path, out: Path, tmp: Path) -> None:
    """A picture that moves, for pages that cannot play a film. Equal pictures in a row are one, shown longer."""
    scenes, at = edit(voice, SILENT, takes)
    stage(pictures(scenes, at, FPS), tmp / "silent.mp4", tmp, quality="12")
    each = 5
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", tmp / "silent.mp4", "-vf", f"fps={FPS / each},scale=1100:-1", tmp / "w%04d.png"], check=True)
    shown = sorted(tmp.glob("w*.png"))
    subprocess.run(["img2webp", "-loop", "0", "-lossy", "-q", "62", "-m", "6", "-d", str(round(1000 * each / FPS)), *shown, "-o", out / "walk.webp"],
                   check=True, capture_output=True)
    print(f"walk.webp: {at:.0f} s, {(out / 'walk.webp').stat().st_size / 1e6:.1f} MB")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path)
    ap.add_argument("--keep", type=Path)
    a = ap.parse_args()
    if not shutil.which("img2webp"):
        sys.exit("img2webp is missing: brew install webp")
    tmp = Path(tempfile.mkdtemp(prefix="nova-film-"))
    try:
        takes, key = (a.keep or tmp).resolve(), None
        for name, url, _title, ask, check in SCENES:
            if not (takes / name / "scene.json").is_file():
                key = key or api_key()
                shutil.rmtree(takes / name, ignore_errors=True)
                record(takes / name, url, ask, check, key)
        a.out.mkdir(parents=True, exist_ok=True)
        voice = pocket.PocketVoice()
        film(voice, takes, a.out, tmp)
        silent(voice, takes, a.out, tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
