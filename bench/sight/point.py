"""Does a local model (d1, or Holo with --model holo) find the right place in a real screenshot? Real pictures of Word, Excel, VS Code, macOS and DaVinci Resolve on a Mac
(ScreenSpot-Pro, MIT) and the 200 Windows and web pictures the other models were measured on (ScreenSpot-v2).

    PYTHON bench/sight/point.py DATA OUT.jsonl [--max N] [--only word] [--model d1|holo]      PYTHON needs mlx-vlm 0.7.11 or newer

Two ways: one look at the whole picture, and a second look at the part around the first answer. A hit is a click, the middle
of the answer, inside the marked control. Nothing here touches the screen."""
import argparse
import json
import os
import re
import time
from pathlib import Path

import mlx.core as mx
from PIL import Image

ASK = 'Where is the control to click for this: "{}"'
PART = 0.35                                    # of the picture's width and height, in the second look
MEMORY = 5 * 1024**3


def cases(data: Path) -> list[dict]:
    out = []
    for f in sorted((data / "sspro").glob("*.json")):
        for c in json.loads(f.read_text()):
            w, h = c["img_size"]
            x0, y0, x1, y1 = c["bbox"]
            out.append({"id": c["id"], "set": c["application"], "kind": c["ui_type"], "ask": c["instruction"],
                        "file": data / "sspro" / c["img_filename"], "box": (x0 / w, y0 / h, x1 / w, y1 / h)})
    for c in json.loads((data / "cases.json").read_text()) if (data / "cases.json").exists() else []:
        out.append(c | {"file": data / c["file"], "box": tuple(c["box"])})   # real screens: each case names its own picture
    for c in json.loads((data / "samples.json").read_text()) if (data / "samples.json").exists() else []:
        out.append({"id": f"v2_{c['id']}", "set": f"easy {c['split']}", "kind": c["data_type"], "ask": c["instruction"],
                    "file": data / "resized" / f"{c['id']:03d}_1280.png", "box": c["box_norm"]})
    return out


class Eyes:
    def __init__(self, name="LiquidAI/d1-2B-MLX-4bit"):
        from mlx_vlm import load
        mx.set_memory_limit(MEMORY)
        mx.set_cache_limit(256 * 1024**2)
        self.model, _ = load(name)

    def find(self, picture, ask, state=None):
        t = time.perf_counter()
        got = self.model.system_one(state, {"at": {"type": "box", "instructions": ask}}, media=[picture])["answers"]["at"]
        b = got.get("box")
        at = ((b["left"] + b["right"]) / 2, (b["top"] + b["bottom"]) / 2) if b else None
        return at, got.get("found", 0.0), got.get("confidence", 0.0), (time.perf_counter() - t) * 1000

    def find_twice(self, picture, ask, state=None):
        """(the first look, the second look): each (place, found, confidence, ms so far)."""
        return twice(self.find, picture, ask, state)


class Holo:
    """H Company's Holo, a model made for finding controls: one click point, 0 to 1000 across and down, from its own
    prompt. The picture is made at most WIDE pixels wide first, as Holo was measured best at 1280 on the easy set."""
    WIDE = int(os.environ.get("HOLO_WIDE", 1280))
    ASK = ("Localize an element on the GUI image according to the provided target and output a click position.\n"
           " * You must output a valid JSON following the format: {'properties': {'x': {'description': 'The x coordinate, "
           "normalized between 0 and 1000.', 'maximum': 1000, 'minimum': 0, 'title': 'X', 'type': 'integer'}, 'y': "
           "{'description': 'The y coordinate, normalized between 0 and 1000.', 'maximum': 1000, 'minimum': 0, 'title': 'Y', "
           "'type': 'integer'}}, 'required': ['x', 'y'], 'title': 'ClickCoordinates', 'type': 'object'}\n Your target is:\n<target>")

    def __init__(self, name="pipenetwork/Holo-3.1-4B-MLX-4bit"):
        self.name = name
        from mlx_vlm import load
        mx.set_memory_limit(6 * 1024**3)
        mx.set_cache_limit(256 * 1024**2)
        self.model, self.processor = load(name)

    def find(self, picture, ask, state=None):
        from mlx_vlm import generate
        from mlx_vlm.prompt_utils import apply_chat_template
        t = time.perf_counter()
        if picture.width > self.WIDE:
            picture = picture.resize((self.WIDE, round(picture.height * self.WIDE / picture.width)))
        msgs = [{"role": "user", "content": self.ASK.replace("<target>", ask)}]
        prompt = apply_chat_template(self.processor, self.model.config, msgs, num_images=1, enable_thinking=False)
        out = generate(self.model, self.processor, prompt, image=[picture], max_tokens=48, temperature=0.0, verbose=False)
        nums = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", getattr(out, "text", out))]
        at = (nums[0] / 1000, nums[1] / 1000) if len(nums) >= 2 else None
        return at, 1.0 if at else 0.0, 1.0 if at else 0.0, (time.perf_counter() - t) * 1000

    def find_twice(self, picture, ask, state=None):
        return twice(self.find, picture, ask, state)


def twice(find, picture, ask, state=None):
    """(the first look, the second look at the part around the first answer): each (place, found, confidence, ms so far)."""
    first = find(picture, ask, state)
    if first[0] is None:
        return first, first
    w, h = picture.size
    x, y = (min(max(v - PART / 2, 0), 1 - PART) for v in first[0])
    part = picture.crop((round(x * w), round(y * h), round((x + PART) * w), round((y + PART) * h)))
    at, found, sure, ms = find(part, ask, state)
    at = (x + at[0] * PART, y + at[1] * PART) if at else first[0]
    return first, (at, found, sure, first[3] + ms)


def hit(at, box) -> bool:
    return bool(at) and box[0] <= at[0] <= box[2] and box[1] <= at[1] <= box[3]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("data", type=Path), p.add_argument("out", type=Path)
    p.add_argument("--max", type=int, default=0), p.add_argument("--only", default="")
    p.add_argument("--model", default="d1", choices=("d1", "holo", "holo-small"))
    a = p.parse_args()
    todo = [c for c in cases(a.data) if a.only in c["set"] and c["file"].exists()]
    todo = todo[:a.max] if a.max else todo
    done = {json.loads(line)["id"] for line in a.out.read_text().splitlines()} if a.out.exists() else set()
    eyes = (Holo() if a.model == "holo" else Holo("mlx-community/Holo-3.1-0.8B-4bit") if a.model == "holo-small"
            else Eyes())
    with a.out.open("a") as out:
        for c in todo:
            if c["id"] in done:
                continue
            ask = ASK.format(c["ask"]) if a.model == "d1" else c["ask"]
            one, two = eyes.find_twice(Image.open(c["file"]).convert("RGB"), ask)
            row = {k: c[k] for k in ("id", "set", "kind", "ask")} | {
                "one": hit(one[0], c["box"]), "two": hit(two[0], c["box"]), "at1": one[0], "at": two[0], "box": c["box"],
                "found": one[1], "sure": two[2], "ms1": round(one[3]), "ms2": round(two[3])}
            out.write(json.dumps(row) + "\n")
            out.flush()
    rows = [json.loads(line) for line in a.out.read_text().splitlines()]
    for s in dict.fromkeys(r["set"] for r in rows):
        g = [r for r in rows if r["set"] == s]
        print(f"{s:16} n {len(g):3}  one look {sum(r['one'] for r in g) / len(g):.0%}  two looks {sum(r['two'] for r in g) / len(g):.0%}  "
              f"{sorted(r['ms1'] for r in g)[len(g) // 2]} / {sorted(r['ms2'] for r in g)[len(g) // 2]} ms")
    print("peak GB", round(mx.get_peak_memory() / 1e9, 2))


if __name__ == "__main__":
    main()
