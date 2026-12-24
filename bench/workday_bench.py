"""Workday bench: what a personal assistant does for different people from morning to night, from the very basic to
hard multi-step jobs, on three surfaces:

  office  local stand-ins for mail, calendar, chat, tasks, notes, docs, shop, travel, bank and files
          (bench/office_tasks.py, pages in bench/pages/office): sending, buying, booking and deleting are safe there
  web     real public websites (bench/public_tasks.py plus web_bench's and day_bench's own tasks), each checked
          against the live source
  mac     the Mac's own apps on the real screen, inside ~/NovaBench only (bench/mac_tasks.py); runs only with --mac,
          and only when nobody has touched the Mac for a while

    NOVA_MODEL=claude-haiku-5-5 .venv/bin/python -I bench/workday_bench.py [--surface office,web] [--level hard]
        [--persona teacher] [--repeat 2] [--mac] [name ...]

Prints one line per task, then pass rate and medians by surface, level, persona and time of day, and writes every
result to bench/results/workday-<model>-<time>.json.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import day_bench  # noqa: E402
import web_bench  # noqa: E402


def _optional(name: str) -> list:
    try:
        return __import__(name).TASKS
    except ImportError:
        return []


def _tag(tasks, level, surface="web", rounds=12):
    out = []
    for t in tasks:
        name, url, say, check = t[:4]
        out.append({"name": name, "surface": surface, "persona": "anyone", "when": "anytime", "level": level,
                    "url": url, "say": say, "check": check, "rounds": t[5] if len(t) > 5 else rounds})
    return out


def all_tasks() -> list[dict]:
    own = [t for t in day_bench.TASKS if t[0] not in ("read-page", "search")]   # those two need day_bench's own runner
    return (_optional("office_tasks") + _optional("public_tasks")
            + _tag(web_bench.TASKS, "medium") + _tag(web_bench.EVERYDAY, "medium")
            + _tag(web_bench.COMPLEX, "hard") + _tag(web_bench.ACROSS, "hard") + _tag(own, "medium")
            + _optional("mac_tasks"))


def run_browser(tasks: list[dict], out: str) -> list[dict]:
    """office and web tasks in the hidden headless Chrome (web_bench), with the local pages served on a free port."""
    base = day_bench.serve()
    tuples = [(t["name"], t["url"].replace(day_bench.P, base), t["say"], t["check"], t.get("extra"), t["rounds"], t.get("yes"))
              for t in tasks]
    sys.argv = sys.argv[:1]                       # web_bench reads names from argv: the list is already chosen
    web_bench.main(tuples, out)
    with open(out) as f:
        return json.load(f)["results"]


def run_mac(tasks: list[dict]) -> list[dict]:
    """mac tasks on the real screen, inside ~/NovaBench, in the apps mac_tasks.APPS names only."""
    import apps_bench
    import mac_tasks
    from novakit.hands import apps

    def refuse(step):
        front = (apps.front_app() or {}).get("name", "")
        return "" if front in mac_tasks.APPS else f"this test works only in {', '.join(sorted(mac_tasks.APPS))}"
    tools = {"see", "act", "look", "open_app", "hover", "inspect", "take_screenshot", "guide", "mac", "find_text",
             "menu_pick", "copy_region"}
    brain = apps_bench.screen_brain(refuse, tools)
    inner = brain.run_tool

    def run_tool(name, inp):
        app = str(inp.get("app") or inp.get("name") or "")
        if name == "open_app" and app not in mac_tasks.APPS:
            return f"Not available in this test: {app}. Only {', '.join(sorted(mac_tasks.APPS))}."
        if name == "mac" and (inp.get("do") not in ("quit_app", "hide_app") or app not in mac_tasks.APPS):
            return "Not available in this test: it may only quit or hide the apps it uses."
        return inner(name, inp)
    brain.run_tool = run_tool
    running = set(subprocess.run(["ps", "-axco", "comm"], capture_output=True, text=True).stdout.split("\n"))
    res = []
    try:
        for t in tasks:
            shutil.rmtree(mac_tasks.BOX, ignore_errors=True)
            mac_tasks.BOX.mkdir()
            t["setup"]()
            r = apps_bench.ask(brain, t["say"], t["rounds"])
            ok = bool(t["check"](r["answer"]))
            print(f"{'PASS' if ok else 'FAIL'} {t['name']:22} total {r['total']:5.1f}s  first action "
                  f"{r['first'] or 0:4.1f}s  rounds {r['rounds']:2}\n      answer: {r['answer'][:200]!r}", flush=True)
            res.append({"name": t["name"], "ok": ok, "total": r["total"], "rounds": r["rounds"],
                        "first_action": r["first"], "answer": r["answer"][:400]})
            for app in mac_tasks.APPS - {"Finder"} - running:       # close what this task opened, nothing else
                brain.run_tool("mac", {"do": "quit_app", "app": app})
    finally:
        shutil.rmtree(mac_tasks.BOX, ignore_errors=True)
    return res


def summary(tasks: list[dict], res: list[dict]) -> str:
    by = {t["name"]: t for t in tasks}
    lines = []
    for key in ("surface", "level", "persona", "when"):
        groups: dict[str, list] = {}
        for r in res:
            groups.setdefault(by.get(r["name"], {}).get(key, "?"), []).append(r)
        lines.append(f"\nby {key}:")
        for g, rs in sorted(groups.items()):
            fa = [r["first_action"] for r in rs if isinstance(r.get("first_action"), (int, float))]
            lines.append(f"  {g:12} {sum(r['ok'] for r in rs):3}/{len(rs):<3} passed  "
                         f"median {statistics.median(r['total'] for r in rs):5.1f}s  "
                         f"first action {statistics.median(fa) if fa else 0:4.1f}s  "
                         f"rounds {statistics.median(r['rounds'] for r in rs):4.1f}")
    n = sum(r["ok"] for r in res)
    lines.append(f"\nall: {n}/{len(res)} passed ({100 * n / max(1, len(res)):.0f}%)")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("names", nargs="*")
    ap.add_argument("--surface", default="office,web")
    ap.add_argument("--level")
    ap.add_argument("--persona")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--mac", action="store_true", help="also run the mac tasks on the real screen")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    surfaces = set(a.surface.split(",")) | ({"mac"} if a.mac else set())
    tasks = [t for t in all_tasks() if t["surface"] in surfaces
             and (not a.level or t["level"] == a.level) and (not a.persona or t["persona"] == a.persona)
             and (not a.names or any(w in t["name"] for w in a.names))]
    if a.list:
        for t in tasks:
            print(f"{t['surface']:6} {t['level']:6} {t['persona']:10} {t['when']:9} {t['name']:30} {t['say'][:90]}")
        print(len(tasks), "tasks")
        return
    model = os.environ.get("NOVA_MODEL", "claude-opus-5-5")
    stamp = time.strftime("%Y%m%d-%H%M")
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    res = []
    for i in range(a.repeat):
        browser = [t for t in tasks if t["surface"] != "mac"]
        if browser:
            res += run_browser(browser, os.path.join(HERE, "results", f"workday-browser-{stamp}-{i}.json"))
        mac = [t for t in tasks if t["surface"] == "mac"]
        if mac:
            res += run_mac(mac)
    text = summary(tasks, res)
    print(text)
    with open(os.path.join(HERE, "results", f"workday-{model}-{stamp}.json"), "w") as f:
        json.dump({"model": model, "tasks": [{k: v for k, v in t.items() if k in ("name", "surface", "persona", "when",
                                                                                  "level", "say")} for t in tasks],
                   "results": res, "refused_tools": web_bench.REFUSED_TOOLS}, f, indent=1)


if __name__ == "__main__":
    main()
