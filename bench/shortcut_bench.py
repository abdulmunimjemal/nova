#!/usr/bin/env python3
"""Does the bigger model use an app's own commands and keys instead of hunting through a crowded toolbar?

Two invented apps with many controls on screen and long menus. Nothing is clicked: only the first act the model writes is read.
"before" is the prompt of another commit with the plain list of shortcuts, "after" is the prompt of this folder with the nearest
commands as well (Nova.near_commands, picked by the model on this Mac). A step counts as a command (key or menu_pick) or a click.

Run:  .venv/bin/python bench/shortcut_bench.py [commit for "before", default main]     (about 60 short calls of the usual model)"""
import concurrent.futures as cf
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from novakit.brain import prompts, tools  # noqa: E402
from novakit.brain.decide import direct, local, mlx_backend  # noqa: E402
from novakit.brain.keyring import KeyRing  # noqa: E402
from novakit.core import user as user_profile  # noqa: E402
from novakit.hands import actgrammar  # noqa: E402

MODEL = os.environ.get("NOVA_MODEL", "claude-haiku-5-5")
MENUS = {
    "Gridwork": """File: New cmd+n, Open cmd+o, Save cmd+s, Export as PDF, Print cmd+p
Edit: Undo cmd+z, Redo cmd+shift+z, Cut cmd+x, Copy cmd+c, Paste cmd+v, Paste Values ctrl+cmd+v, Find cmd+f, Replace ctrl+h, Select All cmd+a
View: Zoom In option+cmd+=, Zoom Out option+cmd+-, Gridlines, Formula Bar, Freeze Top Row, Freeze First Column
Insert: Rows Above, Columns Left, Sheet shift+f11, Pie Chart, Column Chart, Line Chart, Pivot Table, Comment shift+f2, Link cmd+k
Format: Cells cmd+1, Bold cmd+b, Italic cmd+i, Underline cmd+u, Strikethrough cmd+shift+x, Align Left cmd+l, Align Center cmd+e, AutoFit Column Width, Conditional Formatting
Formulas: AutoSum cmd+shift+t, Recalculate f9
Data: Sort Ascending, Sort Descending, Filter cmd+shift+f, Remove Duplicates, Text to Columns, Group option+shift+right""",
    "Cutroom": """File: New Project cmd+n, Import Media cmd+i, Save cmd+s, Quick Export
Edit: Undo cmd+z, Redo cmd+shift+z, Copy cmd+c, Paste cmd+v, Paste Attributes option+v, Ripple Delete shift+delete, Select All cmd+a
Trim: Trim Start shift+[, Trim End shift+], Trim Mode t, Nudge Right .
Timeline: New Timeline option+cmd+n, Split Clip cmd+b, Join Clips option+cmd+b, Add Transition cmd+t, Snapping n, Link Clips option+cmd+l
Clip: Change Clip Speed r, Enable Clip d, Freeze Frame shift+r, Normalize Audio Levels, Mute Clip
Mark: Mark In i, Mark Out o, Add Marker m, Next Marker shift+down
Workspace: Edit Page shift+4, Color Page shift+6, Audio Page shift+7, Export Page shift+8, Full Screen Viewer cmd+f""",
}
BUTTONS = {
    "Gridwork": "AutoSave,Home,Insert,Draw,Page Layout,Formulas,Data,Review,View,Automate,Paste,Cut,Copy,Format Painter,Font,Font Size,Increase Font Size,"
                "Decrease Font Size,Bold,Italic,Underline,Borders,Fill Color,Font Color,Top Align,Middle Align,Align Left,Center,Align Right,Wrap Text,"
                "Merge & Center,Number Format,Percent Style,Comma Style,Conditional Formatting,Format as Table,Cell Styles,Insert Cells,Delete Cells,Format,"
                "AutoSum,Fill,Clear,Sort & Filter,Find & Select,Share,Comments,Name Box,Formula Bar,Sheet1,Sheet2,New Sheet,Zoom",
    "Cutroom": "Media Pool,Effects,Index,Sound Library,Mixer,Metadata,Inspector,Bypass,Timeline View Options,Selection Mode,Trim Edit Mode,Dynamic Trim,"
               "Blade Edit Mode,Insert Clip,Overwrite Clip,Replace Clip,Snapping,Linked Selection,Position Lock,Flag,Marker,Zoom to Fit,Detail Zoom,"
               "Custom Zoom,Mute,Dim,Jump to First Frame,Play Reverse,Stop,Play,Jump to Last Frame,Loop,Mark In,Mark Out,Video 1,Audio 1,Solo A1,Mute A1,"
               "Lock V1,Transform,Crop,Dynamic Zoom,Composite,Speed Change,Stabilization,Lens Correction,Media,Cut,Edit,Fusion,Color,Fairlight,Deliver",
}
ASKS = {
    "Gridwork": ["Make this bold and centre it", "Add a filter and then make the columns fit their text", "Sum this column and make the total bold",
                 "Turn this selection into a pie chart", "Keep the top row in view when I scroll", "Paste only the values, not the formatting",
                 "Put a line through this and add a comment saying check with Maya", "Get rid of the repeated rows, then sort from the biggest down"],
    "Cutroom": ["Cut the clip here and remove the second half without leaving a gap", "Drop a marker here and go to the next one", "Make this clip slower",
                "Put a transition on this cut", "Switch to the colour page", "Set the start and end of the export right here, then open the export page",
                "Silence this clip", "Take what's left of the playhead off this clip, then split it again"],
}


def commands(app):
    out = []
    for row in MENUS[app].splitlines():
        menu, items = row.split(": ", 1)
        for item in items.split(", "):
            *name, keys = item.split()
            has = len(keys) == 1 or "+" in keys or keys.startswith("f") and keys[1:].isdigit()
            out.append({"path": [menu, " ".join(name) if has else item], "keys": keys if has else "", "enabled": True})
    return out


def view(app):
    rows = [f"e{n} Button '{b}'" for n, b in enumerate(BUTTONS[app].split(","), 1)]
    return f"App: {app} | window: Untitled\n" + "\n".join(rows)


def main():
    from novakit.brain.decide.d1 import D1
    old = {}
    exec(subprocess.run(["git", "show", f"{(sys.argv[1:] or ['main'])[0]}:novakit/brain/prompts.py"], cwd=ROOT, capture_output=True, text=True, check=True).stdout, old)
    d1, jobs = D1(mlx_backend.local_model_path("LiquidAI/d1-2B-MLX-4bit")), []
    for app, asks in ASKS.items():
        cmds = commands(app)
        keys = f"{app}'s own shortcuts (a key step in act, alone or between clicks): " + "; ".join(f"{c['path'][-1]} {c['keys']}" for c in cmds if c["keys"])
        seen = local.candidates(view(app))
        for said in asks:
            o = direct.options(said, app, seen, {}, local.prune, local.short_line, cmds)
            near = direct.near(d1.choose(direct.situation(said, app), direct.questions(o))["do"], o, cmds)
            extra = f"{app}'s own commands nearest to this request, one step each (its keys, or menu_pick with the path): " + "; ".join(near)
            base = [keys, "The front app right now (ids work with act):\n" + view(app)]
            for k in range(2):
                jobs += [("before", app, said, old["SYSTEM"], base), ("after", app, said, prompts.SYSTEM, base + ([extra] if near else []))]
    d1.close()
    client, use = KeyRing(None).client, [t for t in tools.TOOLS if t["name"] in ("see", "act", "look")]

    def ask(job):
        which, app, said, system, parts = job
        r = client.messages.create(model=MODEL, max_tokens=700, system=[{"type": "text", "text": user_profile.fill(system), "cache_control": {"type": "ephemeral"}}],
                                   tools=use, thinking={"type": "disabled"}, output_config={"effort": "low"},
                                   messages=[{"role": "user", "content": [{"type": "text", "text": t} for t in (*parts, f'Sam said out loud: "{said}"')]}])
        act = next((b.input for b in r.content if b.type == "tool_use" and b.name == "act"), None)
        steps = [s for s in actgrammar.normalize((act or {}).get("steps") or [])[0] if isinstance(s, dict)]
        return (*job[:3], steps, r.usage)
    with cf.ThreadPoolExecutor(4) as pool:
        got = list(pool.map(ask, jobs))
    show = lambda s: s.get("keys") or s.get("path") or s.get("id") or s.get("text") or ""
    for which in ("before", "after"):
        mine = [g for g in got if g[0] == which]
        steps = [s for g in mine for s in g[3]]
        own, click = sum(s["do"] in ("key", "menu_pick") for s in steps), sum("click" in s["do"] or s["do"] == "menu" for s in steps)
        print(f"{which}: {own} commands, {click} clicks ({100 * own / max(1, own + click):.0f}% commands); acted at once in {sum(bool(g[3]) for g in mine)} of {len(mine)}; "
              f"{sum(g[4].input_tokens + g[4].cache_read_input_tokens + (g[4].cache_creation_input_tokens or 0) for g in mine)} tokens in, {sum(g[4].output_tokens for g in mine)} out")
    for which, app, said, steps, _ in sorted(got, key=lambda g: (g[1], g[2], g[0] == "after")):
        print(f"  {which:6} {said[:60]:60} {'; '.join(s['do'] + ' ' + str(show(s)) for s in steps) or '(no act)'}")


if __name__ == "__main__":
    main()
