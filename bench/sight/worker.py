"""Keeps d1 with its eyes loaded. One JSON line in, {"picture", "state", "questions"}, one line of answers out.
Needs mlx-vlm 0.7.11 or newer (Nova's own packages load only d1's text part)."""
import json
import sys
import time

from PIL import Image

out, sys.stdout = sys.stdout, sys.stderr                  # only answers on stdout
from point import Eyes  # noqa: E402

eyes = Eyes()
print(json.dumps({"ready": True}), file=out, flush=True)
for line in sys.stdin:
    q, t = json.loads(line), time.perf_counter()
    media = [Image.open(q["picture"]).convert("RGB")] if q.get("picture") else None
    got = eyes.model.system_one(q["state"], q["questions"], media=media)["answers"]
    print(json.dumps({"answers": got, "ms": (time.perf_counter() - t) * 1000}), file=out, flush=True)
