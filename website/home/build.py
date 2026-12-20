"""The home page: written over the one MkDocs made for docs/index.md, once the rest of the site is there (website/hooks.py).

Nova on the page is the app's own Nova: the drawing and the movement are read from novakit/ui/overlay/nova.html here, so
there is one mascot, not two. The few numbers changed below only suit a large page instead of a small window."""
import shutil
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parent.parent
CHANGES = [
    ('cy: 25, sc: 0.55, op: 0.5,', 'cy: 66, sc: 0.94, op: 1,'),                             # asleep, but not small and faded
    ('spring("cy", 26, 90, 17)', 'spring("cy", 66, 90, 17)'), ('spring("sc", 0.55, 90, 17)', 'spring("sc", 0.94, 90, 17)'),
    ('spring("op", 0.5, 60, 15)', 'spring("op", 1, 60, 15)'),
    ('? 100 : 33;', '? 33 : 15;'),                                                          # smooth at a large size
    ('    requestAnimationFrame(frame);\n  }\n', '    if (!window.novaStill || t - stateSince < 1.5) requestAnimationFrame(frame);\n  }\n'),
    ('      if ("caption" in msg)', '      if (msg.look) { target("lx", msg.look[0]); target("ly", msg.look[1]); }\n      if ("caption" in msg)'),
]


def mascot() -> tuple[str, str]:
    """The drawing and the script that moves it."""
    t = (ROOT / "novakit/ui/overlay/nova.html").read_text()
    svg = t[t.index('<svg id="stage"'):t.index("</svg>") + 6]
    js = t[t.index("<script>") + 8:t.index("</script>")]
    for old, new in CHANGES:
        if js.count(old) != 1:
            raise SystemExit(f"the app's mascot changed, look at CHANGES: {old!r} found {js.count(old)} times")
        js = js.replace(old, new)
    return svg, js


def build(site: Path) -> None:
    svg, js = mascot()
    (site / "index.html").write_text((HERE / "page.html").read_text().replace("<!-- nova -->", svg))
    out = site / "home"
    out.mkdir(exist_ok=True)
    (out / "nova.js").write_text(js)
    for f in ("page.css", "page.js"):
        shutil.copy(HERE / f, out / f)
