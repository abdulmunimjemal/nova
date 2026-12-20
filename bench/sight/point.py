"""Does d1 find the right place in a real screenshot? Real pictures of Word, Excel, VS Code, macOS and DaVinci Resolve on a Mac
(ScreenSpot-Pro, MIT) and the 200 Windows and web pictures the other models were measured on (ScreenSpot-v2).

    PYTHON bench/sight/point.py DATA OUT.jsonl [--max N] [--only word]      PYTHON needs mlx-vlm 0.7.11 or newer

Two ways: one look at the whole picture, and a second look at the part around the first answer. A hit is a click, the middle
of the answer, inside the marked control. Nothing here touches the screen."""
import argparse
import json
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
    for c in json.loads((data / "samples.json").read_text()):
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
        first = self.find(picture, ask, state)
        if first[0] is None:
            return first, first
        w, h = picture.size
        x, y = (min(max(v - PART / 2, 0), 1 - PART) for v in first[0])
        part = picture.crop((round(x * w), round(y * h), round((x + PART) * w), round((y + PART) * h)))
        at, found, sure, ms = self.find(part, ask, state)
        at = (x + at[0] * PART, y + at[1] * PART) if at else first[0]
        return first, (at, found, sure, first[3] + ms)


def hit(at, box) -> bool:
    return bool(at) and box[0] <= at[0] <= box[2] and box[1] <= at[1] <= box[3]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("data", type=Path), p.add_argument("out", type=Path)
    p.add_argument("--max", type=int, default=0), p.add_argument("--only", default="")
    a = p.parse_args()
    todo = [c for c in cases(a.data) if a.only in c["set"] and c["file"].exists()]
    todo = todo[:a.max] if a.max else todo
    done = {json.loads(line)["id"] for line in a.out.read_text().splitlines()} if a.out.exists() else set()
    eyes = Eyes()
    with a.out.open("a") as out:
        for c in todo:
            if c["id"] in done:
                continue
            one, two = eyes.find_twice(Image.open(c["file"]).convert("RGB"), ASK.format(c["ask"]))
            row = {k: c[k] for k in ("id", "set", "kind", "ask")} | {
                "one": hit(one[0], c["box"]), "two": hit(two[0], c["box"]), "at": two[0], "box": c["box"],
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
