"""Proves each mac task's check without the model: it fails on the fresh test folder (or a wrong answer) and passes
once the right outcome is there. Uses ~/NovaBench, removed at the end.  .venv/bin/python -I bench/mac_selftest.py"""
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mac_tasks as m  # noqa: E402

B = m.BOX


def mv(a, b):
    (B / b).parent.mkdir(parents=True, exist_ok=True)
    shutil.move(B / a, B / b)


def edit(name, old, new):
    p = B / name
    p.write_text(p.read_text().replace(old, new))


SOLVE = {   # name: (do it right, a right answer, a wrong answer)
    "tip": (None, "That's 11.61.", "About 12."), "split": (None, "47.90 each", "48 each"),
    "fahrenheit": (None, "22.2 degrees", "25 degrees"), "vat": (None, "1,181.25", "1,250"),
    "define": (None, "lasting a very short time", "very large"), "synonym": (None, "careful", "messy"),
    "macos": (None, "macOS {v}", "macOS 9"), "appearance": (None, "{mode} mode", "{other} mode"),
    "battery": (None, "{b}% left", "nothing"),
    "rename": (lambda: mv("report-final-v2.txt", "Q4 report.txt"), "", ""),
    "newfolder": (lambda: (mv("invoice-march.pdf", "Invoices/invoice-march.pdf"),
                           mv("invoice-april.pdf", "Invoices/invoice-april.pdf")), "", ""),
    "empties": (lambda: ((B / "empty-1.txt").unlink(), (B / "empty-2.txt").unlink()), "", ""),
    "biggest": (None, "photo-cake.jpg", "essay.txt"),
    "photos": (lambda: (mv("photo-beach.jpg", "Photos/photo-beach.jpg"), mv("photo-cake.jpg", "Photos/photo-cake.jpg"),
                        mv("old-photos/photo-2019.jpg", "Photos/photo-2019.jpg")), "", ""),
    "duplicate": (lambda: shutil.copy(B / "budget.csv", B / "budget copy.csv"), "", ""),
    "compress": (lambda: shutil.make_archive(str(B / "letter.txt"), "zip", B, "letter.txt"), "", ""),
    "which-trip": (None, "trip-lisbon.txt, seat 14C", "seat 12A"), "count": (None, "eight", "ten"),
    "append": (lambda: (B / "todo.txt").write_text(m.TODO + "Call the plumber\n"), "", ""),
    "new-doc": (lambda: (B / "shopping.txt").write_text("eggs\nmilk\nbread\n"), "", ""),
    "replace": (lambda: edit("letter.txt", "Dear Omar", "Dear Sara"), "", ""),
    "deadline": (None, "Friday 8 January", "14 January"), "owner": (None, "Maya", "Omar"),
    "words": (None, "237 words", "250 words"), "budget-total": (None, "1,725", "1,630"),
    "add-row": (lambda: (B / "budget.csv").write_text(m.BUDGET + "internet,60\n"), "", ""),
    "invoice-total": (None, "760", "300"), "pages": (None, "three pages", "five pages"),
    "both-invoices": (None, "1,060 in total", "760"), "hosting": (None, "120", "640"),
    "notes-to-todo": (lambda: (B / "todo.txt").write_text(m.TODO + "Design review deadline Friday 8 January\n"), "", ""),
    "calc-from-file": (None, "798", "760"),
    "tidy": (lambda: [mv(p, "Documents/" + p) for p in ("invoice-march.pdf", "invoice-april.pdf", "brochure.pdf")] +
             [mv(p, "Photos/" + p) for p in ("photo-beach.jpg", "photo-cake.jpg")], "", ""),
    "rename-dated": (lambda: mv("meeting-notes.txt", "2026-12-21 planning.txt"), "", ""),
}


def fill(s):
    dark = subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"], capture_output=True, text=True).stdout.strip()
    b = re.search(r"(\d+)%", subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True).stdout)
    v = subprocess.run(["sw_vers", "-productVersion"], capture_output=True, text=True).stdout.split(".")[0]
    return s.format(v=v, mode="dark" if dark == "Dark" else "light", other="light" if dark == "Dark" else "dark",
                    b=b.group(1) if b else "0")


bad = 0
try:
    for t in m.TASKS:
        name = t["name"].removeprefix("mac-")
        do, right, wrong = SOLVE[name]
        shutil.rmtree(B, ignore_errors=True)
        B.mkdir()
        t["setup"]()
        before = t["check"]("" if do else fill(wrong))
        if do:
            do()
        after = t["check"]("" if do else fill(right))
        ok = not before and after
        bad += not ok
        print(f"{'ok  ' if ok else 'BAD '} {t['name']:22} fresh/wrong {before!s:5} solved/right {after}")
finally:
    shutil.rmtree(B, ignore_errors=True)
print(f"\n{len(m.TASKS) - bad}/{len(m.TASKS)} checks sound")
sys.exit(1 if bad else 0)
