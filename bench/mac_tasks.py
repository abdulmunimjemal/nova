"""Everyday requests in the Mac's own apps, for the workday bench (bench/workday_bench.py, surface "mac").

They run on the real screen, so only when nobody is at the Mac. Everything they touch lives in one test folder,
~/NovaBench, made fresh before each task (setup) and removed at the end; the apps are Finder, TextEdit, Preview,
Calculator and Dictionary. A check reads the folder or the spoken answer: check(answer) -> bool.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

BOX = Path.home() / "NovaBench"
APPS = {"Finder", "TextEdit", "Preview", "Calculator", "Dictionary"}

LETTER = "Dear Omar,\n\nThank you for the quick delivery. The invoice is attached.\n\nBest,\nSam\n"
MEETING = ("Planning meeting, 21 December\n- Launch moves to 14 January.\n- The deadline for the design review is "
           "Friday 8 January.\n- Maya owns the budget.\n")
ESSAY = " ".join(["word"] * 237) + "\n"
TODO = "Pay the electricity bill\nBook the dentist\n"
BUDGET = "item,amount\nrent,1200\nfood,430\ntransport,95\n"


def _write(name: str, text: str = "") -> None:
    p = BOX / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def _pdf(name: str, text: str) -> None:
    src = BOX / (name + ".txt")
    src.write_text(text)
    with open(BOX / name, "wb") as out:
        subprocess.run(["cupsfilter", str(src)], stdout=out, stderr=subprocess.DEVNULL, check=True)
    src.unlink()


def office_files() -> None:
    _write("report-final-v2.txt", "Q4 numbers\n")
    _write("budget.csv", BUDGET)
    _write("letter.txt", LETTER)
    _write("meeting-notes.txt", MEETING)
    _write("essay.txt", ESSAY)
    _write("todo.txt", TODO)
    _write("empty-1.txt")
    _write("empty-2.txt")
    _write("trip-lisbon.txt", "Flight TP 1357 to Lisbon on 9 January, seat 14C.\n")
    _write("photo-beach.jpg", "x" * 4000)
    _write("photo-cake.jpg", "x" * 9000)
    _write("old-photos/photo-2019.jpg", "x" * 2000)
    _pdf("invoice-march.pdf", "Invoice 2041\nDesign work: 640.00\nHosting: 120.00\nTotal due: 760.00\n")
    _pdf("invoice-april.pdf", "Invoice 2057\nDesign work: 300.00\nTotal due: 300.00\n")
    _pdf("brochure.pdf", "\f".join(f"Page {i} of the brochure\n" for i in range(1, 4)))


def says(*patterns):
    return lambda a: all(re.search(p, a or "", re.I) for p in patterns)


def has(name: str, *patterns):
    def check(_a):
        p = BOX / name
        return p.is_file() and all(re.search(x, p.read_text(errors="replace"), re.I) for x in patterns)
    return check


def gone(*names):
    return lambda _a: all(not (BOX / n).exists() for n in names)


def there(*names):
    return lambda _a: all((BOX / n).exists() for n in names)


def both(*checks):
    return lambda a: all(c(a) for c in checks)


def _sh(*cmd) -> str:
    return subprocess.run(cmd, capture_output=True, text=True).stdout.strip()


def macos_version(a):
    v = _sh("sw_vers", "-productVersion").split(".")[0]
    return bool(re.search(rf"\b{v}\b", a or ""))


def dark_mode(a):
    dark = _sh("defaults", "read", "-g", "AppleInterfaceStyle") == "Dark"
    return bool(re.search(r"\bdark\b", a or "", re.I)) == dark and bool(re.search(r"\b(dark|light)\b", a or "", re.I))


def battery(a):
    m = re.search(r"(\d+)%", _sh("pmset", "-g", "batt"))
    said = [int(x) for x in re.findall(r"\b(\d{1,3})\b", a or "")]
    return bool(m) and any(abs(int(m.group(1)) - s) <= 2 for s in said)


def _t(name, persona, when, level, say, check, setup=office_files, rounds=None):
    return {"name": f"mac-{name}", "surface": "mac", "persona": persona, "when": when, "level": level, "say": say,
            "check": check, "setup": setup, "rounds": rounds or {"basic": 6, "medium": 10, "hard": 16}[level]}


TASKS = [
    # Calculator
    _t("tip", "anyone", "evening", "basic", "Use the calculator: what's an 18 percent tip on 64.50?", says(r"11\.61")),
    _t("split", "student", "evening", "basic", "With the calculator, split 287.40 between 6 people.", says(r"47\.9")),
    _t("fahrenheit", "parent", "morning", "basic", "Use the calculator to turn 72 Fahrenheit into Celsius.",
       says(r"22\.2")),
    _t("vat", "shopowner", "afternoon", "medium", "On the calculator: a price of 1,250 plus 5 percent VAT, then minus "
       "a 10 percent discount on the total. What do I charge?", says(r"1,?181\.25")),
    # Dictionary
    _t("define", "student", "night", "basic", "Look up what ephemeral means in the Dictionary app.",
       says(r"short|brief|transitory|fleeting")),
    _t("synonym", "teacher", "afternoon", "medium", "Find me a synonym for meticulous in the Dictionary app's thesaurus.",
       says(r"careful|precise|thorough|scrupulous|painstaking|punctilious|conscientious")),
    # About this Mac
    _t("macos", "anyone", "morning", "basic", "Which macOS version am I on?", macos_version),
    _t("appearance", "anyone", "night", "basic", "Is my Mac in dark mode or light mode right now?", dark_mode),
    _t("battery", "anyone", "afternoon", "basic", "How much battery do I have left?", battery),
    # Finder
    _t("rename", "manager", "morning", "basic",
       "In the NovaBench folder in my home folder, rename report-final-v2.txt to Q4 report.txt.",
       both(there("Q4 report.txt"), gone("report-final-v2.txt"))),
    _t("newfolder", "shopowner", "midday", "medium", "In my NovaBench folder, make a folder called Invoices and move "
       "both invoice PDFs into it.", both(there("Invoices/invoice-march.pdf", "Invoices/invoice-april.pdf"),
                                          gone("invoice-march.pdf", "invoice-april.pdf"))),
    _t("empties", "engineer", "evening", "medium", "Clean up my NovaBench folder: throw away the empty files, nothing "
       "else.", both(gone("empty-1.txt", "empty-2.txt"), there("todo.txt", "budget.csv", "letter.txt"))),
    _t("biggest", "anyone", "afternoon", "medium", "What's the biggest file in my NovaBench folder, not counting PDFs?",
       says(r"cake")),
    _t("photos", "parent", "evening", "hard", "Put all the photos in my NovaBench folder, including the ones in "
       "subfolders, into one new folder called Photos inside it.",
       both(there("Photos/photo-beach.jpg", "Photos/photo-cake.jpg", "Photos/photo-2019.jpg"),
            gone("photo-beach.jpg", "photo-cake.jpg", "old-photos/photo-2019.jpg"))),
    _t("duplicate", "shopowner", "morning", "basic", "Make a copy of budget.csv in my NovaBench folder.",
       lambda a: there("budget.csv")(a) and len(list(BOX.glob("budget*.csv"))) == 2),
    _t("compress", "manager", "afternoon", "medium", "Zip up the letter.txt file in my NovaBench folder so I can "
       "send it.", there("letter.txt.zip")),
    _t("which-trip", "anyone", "night", "medium", "Which file in my NovaBench folder has my Lisbon flight, and "
       "what's my seat?", says(r"trip-lisbon", r"14\s?C")),
    _t("count", "teacher", "midday", "basic", "How many text files are in my NovaBench folder, just the top level?",
       says(r"\b(eight|8)\b")),
    # TextEdit
    _t("append", "parent", "morning", "medium", "Open todo.txt in my NovaBench folder and add call the plumber at the "
       "end, then save it.", has("todo.txt", r"plumber", r"electricity")),
    _t("new-doc", "parent", "evening", "hard", "Write a shopping list in TextEdit with eggs, milk and bread, and save "
       "it as shopping in my NovaBench folder as plain text.",
       lambda a: any(re.search(r"eggs", p.read_text(errors="replace"), re.I) and
                     re.search(r"bread", p.read_text(errors="replace"), re.I)
                     for p in BOX.glob("shopping*") if p.is_file())),
    _t("replace", "shopowner", "afternoon", "medium", "In letter.txt in my NovaBench folder, it should be Dear Sara, "
       "not Dear Omar. Fix it and save.", has("letter.txt", r"Dear Sara", r"quick delivery")),
    _t("deadline", "manager", "morning", "basic", "What do my meeting notes in the NovaBench folder say about the "
       "design review deadline?", says(r"8 January|January 8|eighth")),
    _t("owner", "manager", "midday", "basic", "Who owns the budget, according to my meeting notes in NovaBench?",
       says(r"Maya")),
    _t("words", "student", "night", "medium", "How many words is essay.txt in my NovaBench folder?",
       says(r"\b237\b|two hundred (and )?thirty[- ]seven")),
    _t("budget-total", "parent", "evening", "hard", "Open budget.csv in my NovaBench folder and tell me the total of "
       "all the amounts.", says(r"1,?725")),
    _t("add-row", "parent", "evening", "hard", "Add a line for internet costing 60 to budget.csv in my NovaBench "
       "folder and save it, keeping it a CSV.", has("budget.csv", r"^internet,\s*60\s*$|internet,60", r"rent,1200")),
    # Preview
    _t("invoice-total", "shopowner", "afternoon", "basic", "What's the total due on the March invoice in my "
       "NovaBench folder?", says(r"760")),
    _t("pages", "teacher", "midday", "basic", "How many pages is brochure.pdf in my NovaBench folder?",
       says(r"\b(3|three)\b")),
    _t("both-invoices", "shopowner", "evening", "hard", "Add up what's due on both invoices in my NovaBench folder.",
       says(r"1,?060")),
    _t("hosting", "engineer", "afternoon", "medium", "How much was hosting on the March invoice in NovaBench?",
       says(r"\b120\b")),
    # across apps
    _t("notes-to-todo", "manager", "afternoon", "hard", "Read my meeting notes in the NovaBench folder and add the "
       "design review deadline as a new line to todo.txt there, then save it.",
       has("todo.txt", r"design review", r"8 January|January 8|1/8|08")),
    _t("calc-from-file", "shopowner", "night", "hard", "Use the calculator to work out what the March invoice comes "
       "to with 5 percent VAT added. The invoice is in my NovaBench folder.", says(r"798")),
    _t("tidy", "student", "night", "hard", "Tidy my NovaBench folder: PDFs into a Documents folder, photos into a "
       "Photos folder, and leave the text files where they are.",
       both(there("Documents/invoice-march.pdf", "Documents/brochure.pdf", "Photos/photo-cake.jpg", "todo.txt"),
            gone("invoice-march.pdf", "photo-cake.jpg"))),
    _t("rename-dated", "engineer", "midday", "medium", "Rename meeting-notes.txt in my NovaBench folder to "
       "2026-12-21 planning.txt.", both(there("2026-12-21 planning.txt"), gone("meeting-notes.txt"))),
]
