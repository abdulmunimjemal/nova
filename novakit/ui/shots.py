"""Screenshots of Nova's menu bar box, Settings, History, Memory and first run, rendered offscreen.

Ported from Freefall's `--shot popover|onboarding|settings|history [--theme light|dark]` and
`--render-onboarding DIR`: every screen to PNG with sample data and no visible window. Here the pages are drawn
by a headless Chrome with a throwaway profile: nothing appears on screen, no input is posted, and the user's
Chrome and its profile are never touched.

    .venv/bin/python -m novakit.ui.shots OUT_DIR [--theme light|dark] [--only popover,settings]
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from novakit.ui import server as uiserver  # noqa: E402

CHROME_PATHS = ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                "/Applications/Chromium.app/Contents/MacOS/Chromium",
                "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")
PAGES = {   # name: (path and query, section, width, height)
    "popover": ("popover.html?shot=1", None, 360, 620),
    "settings": ("?shot=1", "settings", 1180, 1500),
    "history": ("?shot=1", "history", 1180, 780),
    "memory": ("?shot=1", "memory", 1180, 900),
    "onboarding": ("?shot=1", "setup", 1000, 760),
    "window": ("?shot=1", "thread", 1180, 780),
}


def chrome() -> str | None:
    return next((p for p in CHROME_PATHS if Path(p).exists()), None)


def render(url: str, target: Path, size: tuple[int, int], theme: str, budget_ms: int) -> bool:
    """One page to a PNG with a headless Chrome and a throwaway profile. True when the file was made."""
    exe = chrome()
    if not exe:
        return False
    prof = tempfile.mkdtemp(prefix="nova-shot-")
    args = [exe, "--headless=new", f"--user-data-dir={prof}", "--no-first-run", "--no-default-browser-check",
            "--disable-extensions", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=2", "--mute-audio",
            f"--window-size={size[0]},{size[1]}", f"--virtual-time-budget={budget_ms}", f"--screenshot={target}",
            f"--blink-settings=preferredColorScheme={0 if theme == 'dark' else 1}", url]
    try:
        subprocess.run(args, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        pass
    finally:
        shutil.rmtree(prof, ignore_errors=True)
    return target.exists() and target.stat().st_size > 0


def capture(srv, out_dir, names=tuple(PAGES), theme: str = "light", budget_ms: int = 4000) -> list[Path]:
    """PNGs of the named pages from a running window server. Returns the files made."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    made = []
    for name in (n for n in names if n in PAGES):
        path, section, w, h = PAGES[name]
        target = out / f"{name}-{theme}.png"
        if render(uiserver.page_url(srv.port, srv.token, path, section), target, (w, h), theme, budget_ms):
            made.append(target)
    return made


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Render Nova's UI to PNG offscreen, with sample data.")
    ap.add_argument("out")
    ap.add_argument("--theme", choices=("light", "dark", "both"), default="both")
    ap.add_argument("--only", default="", help="comma list: " + ", ".join(PAGES))
    args = ap.parse_args(argv)
    names = [n for n in args.only.split(",") if n] or list(PAGES)
    srv = uiserver.start_server(fake=True, write_files=False)
    try:
        made = []
        for theme in (("light", "dark") if args.theme == "both" else (args.theme,)):
            made += capture(srv, args.out, names, theme)
    finally:
        srv.stop()
    for p in made:
        print(p)
    if not made:
        print("No screenshots: no Chrome or Chromium found.", file=sys.stderr)
    return 0 if made else 1


if __name__ == "__main__":
    sys.exit(main())
