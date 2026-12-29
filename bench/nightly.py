"""Nova's nightly self-check: run overnight, report only when something got worse.

1. The offline test suite.
2. The web task bench in a hidden Chrome (real mouse and keyboard are hard-blocked there).
3. Learning catch-up: reflect on any finished conversation that was not reviewed yet.

Results go to ~/Library/Application Support/Nova/nightly/<date>.json. Compared with the previous
night: a task that newly fails, or got more than 40% slower, is a regression. Regressions are
written to alert.txt, which Nova mentions once at the next conversation, and shown as a notification.
Started by launchd at 03:30 (or at the next wake if the Mac was asleep).
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path.home() / "Library/Application Support/Nova/nightly"
PY = str(ROOT / ".venv/bin/python")


def run(cmd, timeout, env=None):
    """(exit code, output, seconds). On a timeout the whole process group is killed: the web bench's headless Chrome
    would otherwise keep the output pipe open and hold this call far past its limit. Output goes to a file so what a
    killed run printed is still there."""
    t = time.time()
    with tempfile.TemporaryFile("w+") as log:
        p = subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, text=True, start_new_session=True,
                             env={**os.environ, **(env or {})})
        try:
            code = p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            code = -1
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
            p.wait()
        log.seek(0)
        out = log.read()
    return code, ("timed out\n" if code == -1 else "") + out, time.time() - t


def tests():
    code, out, secs = run([PY, "-m", "pytest", "tests", "-q", "-p", "no:randomly"], 900)
    last = [l for l in out.splitlines() if " passed" in l or " failed" in l or "error" in l.lower()][-1:] or ["?"]
    failed = re.findall(r"^FAILED (\S+)", out, re.M)
    return {"ok": code == 0, "summary": last[0].strip("= "), "failed": failed, "seconds": round(secs, 1)}


def bench_tasks(results_file):
    """{task name: {ok, total, first}} from the JSON the bench writes after every task; {} if it never wrote any."""
    try:
        results = json.loads(Path(results_file).read_text())["results"]
    except (OSError, ValueError, KeyError):
        return {}
    return {r["name"]: {"ok": bool(r.get("ok")), "total": float(r.get("total") or 0), "first": float(r.get("first_action") or 0)}
            for r in results if r.get("name")}


def bench():
    with tempfile.TemporaryDirectory(prefix="nova-nightly-") as tmp:
        results = os.path.join(tmp, "web-bench.json")
        code, out, secs = run([PY, "-I", "bench/web_bench.py"], 1500, env={"NOVA_BENCH_JSON": results})
        tasks = bench_tasks(results)
    why = "" if tasks else " ".join(out.strip().splitlines()[-2:])[:200]
    return {"ok": bool(tasks) and all(t["ok"] for t in tasks.values()), "tasks": tasks, "seconds": round(secs, 1),
            **({"why": why} if why else {})}


def learn():
    code, out, _ = run([PY, "-I", "-c", (
        "import sys; sys.path.insert(0, '.')\n"
        "import nova\n"
        "from novakit.brain.memory import reflect\n"
        "from novakit.brain.keyring import KeyRing\n"
        "from novakit.brain.memory.memory import Memory\n"
        "from novakit.brain.memory.skills import Skills\n"
        "from novakit.core.store import Store\n"
        "from novakit.settings import Settings\n"
        "k = KeyRing(None)\n"
        "r = reflect.reflect_pending(Store(), Memory(), Skills(), lambda: k.client, settings=Settings())\n"
        "print('reflected', r)")], 900)
    return {"ok": code == 0, "note": out.strip().splitlines()[-1][:300] if out.strip() else ""}


def compare(now, prev):
    problems = []
    if not now["tests"]["ok"]:
        problems.append(f"tests failing: {', '.join(now['tests']['failed'][:5]) or now['tests']['summary']}")
    pt = (prev or {}).get("bench", {}).get("tasks", {})
    for name, t in now["bench"]["tasks"].items():
        p = pt.get(name)
        if not t["ok"] and (not p or p["ok"]):
            problems.append(f"web task {name} now fails")
        elif t["ok"] and p and p["ok"] and t["total"] > p["total"] * 1.4 and t["total"] - p["total"] > 1.5:
            problems.append(f"web task {name} got slower: {p['total']:.1f}s to {t['total']:.1f}s")
    if not now["bench"]["tasks"]:
        problems.append("the web bench did not run" + (f": {now['bench']['why']}" if now["bench"].get("why") else ""))
    return problems


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    day = time.strftime("%Y-%m-%d")
    prev_files = sorted(p for p in OUT.glob("20*.json") if p.stem != day)
    prev = json.loads(prev_files[-1].read_text()) if prev_files else None
    now = {"date": day, "started": time.strftime("%H:%M"), "tests": tests(), "bench": bench(), "learn": learn()}
    now["problems"] = compare(now, prev)
    (OUT / f"{day}.json").write_text(json.dumps(now, indent=1))
    b = now["bench"]["tasks"]
    med = sorted(t["total"] for t in b.values())[len(b) // 2] if b else 0
    line = (f"Self-check {day}: tests {now['tests']['summary']}; web tasks "
            f"{sum(t['ok'] for t in b.values())}/{len(b)} passed, median {med:.1f}s")
    print(line)
    if now["problems"]:
        (OUT / "alert.txt").write_text(line + "\nProblems: " + "; ".join(now["problems"]))
        subprocess.run(["osascript", "-e", f'display notification {json.dumps("; ".join(now["problems"])[:200])} '
                        'with title "Nova self-check found a problem"'], capture_output=True)
        print("PROBLEMS:", now["problems"])


if __name__ == "__main__":
    sys.exit(main())
