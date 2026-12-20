#!/usr/bin/env python3
"""Keeps d1 loaded and answers one line of JSON {"state", "questions"} with one line of probabilities. Memory is capped."""
import json
import os
import sys
import time

import mlx.core as mx

mx.set_memory_limit(4 * 1024**3), mx.set_cache_limit(256 * 1024**2)
from mlx_vlm import load  # noqa: E402

out, sys.stdout = sys.stdout, sys.stderr                  # only answers on stdout
model, _ = load(os.environ.get("D1", "LiquidAI/d1-2B-MLX-4bit"))
print(json.dumps({"ready": True}), file=out, flush=True)
for line in sys.stdin:
    q, t = json.loads(line), time.perf_counter()
    a = model.system_one(q["state"], q["questions"])["answers"]
    print(json.dumps({"answers": {k: v["probabilities"] for k, v in a.items()}, "ms": (time.perf_counter() - t) * 1000,
                      "peak_gb": mx.get_peak_memory() / 1e9}), file=out, flush=True)
