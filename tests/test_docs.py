"""The document tool: real small files in tmp_path, read and written directly; the safety rule for paths."""
import csv

import openpyxl
from docx import Document
from pptx import Presentation

from novakit.hands import docs
from novakit.safety import rules


def call(**kw):
    return docs.run(kw)


def test_docx_create_read_replace_append(tmp_path):
    p = str(tmp_path / "a.docx")
    out = call(do="create", path=p, text="# Plan\nHello world\nSecond line")
    assert "# Plan" in out and "Hello world" in out
    out = call(do="replace", path=p, find="Hello", replace_with="Goodbye")
    assert "Goodbye world" in out and "Hello" not in out
    out = call(do="append", path=p, text="Last one")
    assert out.rstrip().endswith("Last one")
    assert [x.text for x in Document(p).paragraphs][-1] == "Last one"


def test_docx_replace_across_runs_and_tables(tmp_path):
    p = tmp_path / "b.docx"
    d = Document()
    para = d.add_paragraph()
    para.add_run("Dear ").bold = True
    para.add_run("Na")
    para.add_run("me, hi")
    d.add_table(rows=1, cols=2).rows[0].cells[1].text = "Name here"
    d.save(p)
    out = call(do="replace", path=str(p), find="Name", replace_with="Sam")
    assert "Dear Same, hi" not in out and "Dear " in out and "Sam here" in out and "[table 1]" in out
    assert "not in" in call(do="replace", path=str(p), find="zzz")


def test_xlsx_cells_formulas_sheets(tmp_path):
    p = str(tmp_path / "c.xlsx")
    call(do="create", path=p, rows=[["item", "n"], ["a", 1], ["b", 2]], sheet="Data")
    out = call(do="set_cell", path=p, sheet="Data", cell="B4", value="=SUM(B2:B3)")
    assert "B4==SUM(B2:B3)" in out
    out = call(do="append", path=p, sheet="Data", rows=[["c", 5]])
    assert "A5=c" in out and "B5=5" in out
    out = call(do="add_sheet", path=p, sheet="More", rows=[["x"]])
    assert "[sheet Data" in out and "[sheet More" in out
    assert openpyxl.load_workbook(p).sheetnames == ["Data", "More"]
    assert "No sheet" in call(do="read", path=p, sheet="Nope")
    assert "x" in call(do="replace", path=p, sheet="Data", find="a", replace_with="x")


def test_xlsx_bad_cell(tmp_path):
    p = str(tmp_path / "c.xlsx")
    call(do="create", path=p, rows=[["a"]])
    assert "not a cell" in call(do="set_cell", path=p, cell="??", value=1)


def test_pptx_create_add_slide_replace(tmp_path):
    p = str(tmp_path / "d.pptx")
    out = call(do="create", path=p, slides=[{"title": "Intro", "text": "one\ntwo"}])
    assert "[slide 1]" in out and "Intro" in out and "one" in out
    out = call(do="add_slide", path=p, title="Next", text="more")
    assert "[slide 2]" in out and "Next" in out
    out = call(do="replace", path=p, find="Intro", replace_with="Start")
    assert "Start" in out and len(Presentation(p).slides) == 2


def test_csv_and_text(tmp_path):
    p = str(tmp_path / "e.csv")
    call(do="create", path=p, rows=[["a", "b"], ["1", "2"]])
    out = call(do="append", path=p, rows=[["3", "4"]])
    assert "3 | 4" in out
    out = call(do="set_cell", path=p, cell="B2", value="9")
    assert "1 | 9" in out
    assert list(csv.reader(open(p)))[1] == ["1", "9"]
    t = str(tmp_path / "n.md")
    call(do="create", path=t, text="# Hi")
    assert "# Hi\nmore" in call(do="append", path=t, text="more")
    assert "Bye" in call(do="replace", path=t, find="Hi", replace_with="Bye")


def _pdf(path, lines):
    stream = "BT /F1 10 Tf " + " ".join(f"1 0 0 1 {x} {y} Tm ({t}) Tj" for x, y, t in lines) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream", "<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    open(path, "wb").write(out)


def test_pdf_text_and_table_read_only(tmp_path):
    p = str(tmp_path / "f.pdf")
    _pdf(p, [(20, 260, "Report"), (20, 220, "name"), (150, 220, "qty"), (20, 205, "apple"), (150, 205, "3"),
             (20, 190, "pear"), (150, 190, "5")])
    out = call(do="read", path=p)
    assert "Report" in out and "apple" in out and "[page 1 table 1]" in out and "apple | 3" in out
    assert "only be read" in call(do="append", path=p, text="x")


def test_large_read_returns_summary_and_path(tmp_path):
    p = str(tmp_path / "big.txt")
    open(p, "w").write("line\n" * 5000)
    out = call(do="read", path=p)
    assert len(out) < docs.READ_CHARS + 500 and "25000 characters in all" in out
    full = out.rsplit(": ", 1)[1]
    assert open(full).read() == "line\n" * 5000


def test_errors_are_plain(tmp_path):
    assert "no file" in call(do="read", path=str(tmp_path / "x.docx"))
    assert "one of" in call(do="explode", path="x")
    assert "not supported" in call(do="create", path=str(tmp_path / "x.exe"), text="a")
    (tmp_path / "x.txt").write_text("a")
    assert "needs find" in call(do="replace", path=str(tmp_path / "x.txt"))


def test_path_rule(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "Documents").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    check = lambda path, task="", do="append": rules._document({"do": do, "path": path}, {"task": task})["verdict"]
    assert check("/etc/x.txt", do="create") == "ask"                          # outside home
    assert check(str(tmp_path / "other.txt"), do="create") == "ask"
    assert check("~/Documents/new.docx", do="create") == "allow"              # a new file at home
    assert check("~/x.docx", do="read") == "allow"
    old = home / "Documents" / "budget.xlsx"
    old.write_text("x")
    assert check(str(old), "add a row") == "ask"                              # existing, not named
    assert check(str(old), "add a row to Budget.xlsx") == "allow"             # named
    assert rules.check_action("document", {"do": "create", "path": "/etc/x"}, {})["verdict"] == "ask"
