"""Documents read and written directly, with no app and no screen: the document tool.

docx, xlsx, pptx and csv are read and written, pdf is read (text, and the tables its layout shows), text and markdown
both ways. Every write is read back from the file and what is there now is returned, so the model sees the result and
not a promise. A read longer than READ_CHARS returns the start and the path of a text file with all of it.
This is the one path for documents: the model does not drive Word, Excel or Keynote on the screen for this.
"""
from __future__ import annotations

import csv
import hashlib
import os
import re
from pathlib import Path

from novakit.core import paths

OPS = ("read", "create", "replace", "append", "set_cell", "add_slide", "add_sheet")
READ_CHARS = 6000           # a read longer than this returns its start and a path to all of it
BACK_CHARS = 1500           # what a write reads back
MAX_ROWS = 2000             # rows of a sheet or csv read
TEXT_KINDS = (".txt", ".md", ".markdown", ".text", ".log", ".json", ".yaml", ".yml", ".xml", ".html")

DOCUMENT_TOOL = {
    "name": "document",
    "description": "Work with a document file directly: docx, xlsx, pptx, csv, txt, md, and pdf (read only). This is the way "
                   "to read or change a document, much cheaper and faster than opening Word, Excel or Keynote and using "
                   "the screen. do: read (text, tables, cells with formulas, slide text), create, replace (find, "
                   "replace_with), append (text lines or rows), set_cell (cell A1, value; =SUM(A1:A3) is a formula), "
                   "add_slide (title, text lines), add_sheet (sheet, rows). create takes text (docx, txt, md; '# ' starts a "
                   "heading), rows (xlsx, csv) or slides (pptx: title and text each). It returns what is in the file now.",
    "strict": False,
    "eager_input_streaming": True,
    "input_schema": {"type": "object", "properties": {
        "do": {"type": "string", "enum": list(OPS)},
        "path": {"type": "string", "description": "The file (~ works)."},
        "sheet": {"type": "string", "description": "xlsx sheet; the first one when empty."},
        "text": {"type": "string", "description": "Lines, one paragraph or line of text each."},
        "rows": {"type": "array", "items": {"type": "array", "items": {}}},
        "slides": {"type": "array", "items": {"type": "object", "properties": {"title": {"type": "string"},
                                                                               "text": {"type": "string"}}}},
        "title": {"type": "string"},
        "find": {"type": "string"}, "replace_with": {"type": "string"},
        "cell": {"type": "string", "description": "A1-style."}, "value": {}},
        "required": ["do", "path"], "additionalProperties": False},
}


class DocError(Exception):
    """A request the tool cannot do: its message is what the model is told."""


def resolve(path: str) -> Path:
    p = Path(os.path.expanduser(str(path or "").strip()))
    if not str(path or "").strip():
        raise DocError("Give the path of the file.")
    return p if p.is_absolute() else Path.home() / p


def _rows_text(rows: list) -> str:
    return "\n".join(" | ".join("" if c is None else str(c) for c in r) for r in rows)


# ------------------------------------------------------------------------------------------------ reading

def _read_docx(p: Path) -> str:
    from docx import Document
    d = Document(str(p))
    out = []
    for para in d.paragraphs:
        if para.text.strip():
            style = para.style.name if para.style is not None else ""
            m = re.match(r"Heading (\d)", style)
            out.append(("#" * int(m.group(1)) + " " if m else "") + para.text)
    for n, t in enumerate(d.tables, 1):
        out.append(f"[table {n}]\n" + _rows_text([[c.text for c in r.cells] for r in t.rows]))
    return "\n".join(out)


def _read_xlsx(p: Path, sheet: str = "") -> str:
    import openpyxl
    book = openpyxl.load_workbook(str(p))
    shown = openpyxl.load_workbook(str(p), data_only=True)
    names = [sheet] if sheet else book.sheetnames
    out = []
    for name in names:
        if name not in book.sheetnames:
            raise DocError(f"No sheet {name!r}. Sheets: {', '.join(book.sheetnames)}.")
        ws, vs = book[name], shown[name]
        out.append(f"[sheet {name}: {ws.max_row} rows x {ws.max_column} columns]")
        for r, row in enumerate(ws.iter_rows(max_row=MAX_ROWS), 1):
            cells = []
            for c in row:
                if c.value is None:
                    continue
                v = vs[c.coordinate].value
                cells.append(f"{c.coordinate}={c.value}" + (f" [{v}]" if isinstance(c.value, str) and c.value.startswith("=") and v is not None else ""))
            if cells:
                out.append("  ".join(cells))
    return "\n".join(out)


def _read_pptx(p: Path) -> str:
    from pptx import Presentation
    out = []
    for n, slide in enumerate(Presentation(str(p)).slides, 1):
        out.append(f"[slide {n}]")
        for sh in slide.shapes:
            if sh.has_text_frame and sh.text_frame.text.strip():
                out.append(sh.text_frame.text)
            if getattr(sh, "has_table", False) and sh.has_table:
                out.append(_rows_text([[c.text for c in r.cells] for r in sh.table.rows]))
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame.text.strip():
            out.append("notes: " + slide.notes_slide.notes_text_frame.text)
    return "\n".join(out)


def _pdf_tables(page_text: str) -> list[list[list[str]]]:
    """Runs of two or more lines the layout splits into the same number (2+) of cells by wide gaps."""
    tables, run = [], []
    for line in page_text.splitlines() + [""]:
        cells = [c for c in re.split(r"\s{2,}", line.strip()) if c]
        if len(cells) >= 2 and (not run or len(cells) == len(run[-1])):
            run.append(cells)
            continue
        if len(run) >= 2:
            tables.append(run)
        run = [cells] if len(cells) >= 2 else []
    return tables


def _read_pdf(p: Path) -> str:
    from pypdf import PdfReader
    out = []
    for n, page in enumerate(PdfReader(str(p)).pages, 1):
        out.append(f"[page {n}]\n" + (page.extract_text() or "").strip())
        for t, rows in enumerate(_pdf_tables(page.extract_text(extraction_mode="layout") or ""), 1):
            out.append(f"[page {n} table {t}]\n" + _rows_text(rows))
    return "\n".join(out)


def _read_csv(p: Path) -> str:
    with open(p, newline="", encoding="utf-8-sig") as f:
        return _rows_text([r for _, r in zip(range(MAX_ROWS), csv.reader(f))])


def read_all(p: Path, sheet: str = "") -> str:
    if not p.is_file():
        raise DocError(f"There is no file at {p}.")
    kind = p.suffix.lower()
    try:
        if kind == ".docx":
            return _read_docx(p)
        if kind in (".xlsx", ".xlsm"):
            return _read_xlsx(p, sheet)
        if kind == ".pptx":
            return _read_pptx(p)
        if kind == ".pdf":
            return _read_pdf(p)
        if kind == ".csv":
            return _read_csv(p)
        if kind in (".doc", ".xls", ".ppt", ".pages", ".numbers", ".key"):
            raise DocError(f"{kind} files are not readable directly: export it as docx, xlsx, pptx or pdf first.")
        return p.read_text(encoding="utf-8", errors="replace")
    except DocError:
        raise
    except Exception as exc:
        raise DocError(f"{p.name} could not be read ({type(exc).__name__}: {str(exc)[:120]}).")


def read(p: Path, sheet: str = "", limit: int = READ_CHARS) -> str:
    """The file's text; past limit, the start, with the path of a text file that holds all of it."""
    text = read_all(p, sheet)
    if len(text) <= limit:
        return text
    key = hashlib.sha1(f"{p}{sheet}".encode()).hexdigest()[:10]
    full = paths.data_dir() / "tmp" / "docs" / f"{p.stem}-{key}.txt"      # forget reaches it (novakit/brain/memory/forget.py)
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(text, encoding="utf-8")
    return f"{text[:limit]}\n... ({len(text)} characters in all, {len(text.splitlines())} lines). All of it as text: {full}"


# ------------------------------------------------------------------------------------------------ writing

def _add_docx_lines(d, text) -> None:
    for ln in str(text or "").split("\n"):
        m = re.match(r"(#{1,6}) (.*)", ln)
        d.add_heading(m.group(2), len(m.group(1))) if m else d.add_paragraph(ln)


def _replace_in_paragraph(para, find: str, new: str) -> int:
    n = para.text.count(find)
    if not n:
        return 0
    for r in para.runs:
        if find in r.text:
            r.text = r.text.replace(find, new)
            return n
    runs = para.runs                      # the text spans runs: it goes into the first, the rest is emptied
    runs[0].text = para.text.replace(find, new)
    for r in runs[1:]:
        r.text = ""
    return n


def _docx_paragraphs(d):
    yield from d.paragraphs
    for t in d.tables:
        for row in t.rows:
            for c in row.cells:
                yield from c.paragraphs


def _need(inp: dict, *keys) -> None:
    missing = [k for k in keys if inp.get(k) in (None, "")]
    if missing:
        raise DocError(f"This needs {', '.join(missing)}.")


def _cell_parts(cell: str) -> tuple[int, int]:
    from openpyxl.utils.cell import coordinate_from_string, column_index_from_string
    try:
        col, row = coordinate_from_string(str(cell).upper())
        return row, column_index_from_string(col)
    except Exception:
        raise DocError(f"{cell!r} is not a cell like B3.")


def _rows(inp: dict) -> list:
    rows = inp.get("rows")
    if not isinstance(rows, list) or not all(isinstance(r, list) for r in rows):
        raise DocError("rows is a list of rows, each a list of values.")
    return rows


def _slides(inp: dict) -> list[dict]:
    s = inp.get("slides") or []
    if not isinstance(s, list) or not all(isinstance(x, dict) for x in s):
        raise DocError("slides is a list of {title, text}.")
    return s


def _add_slide(pres, title, text) -> None:
    layout = pres.slide_layouts[1] if len(pres.slide_layouts) > 1 else pres.slide_layouts[0]
    slide = pres.slides.add_slide(layout)
    if slide.shapes.title is not None:
        slide.shapes.title.text = str(title or "")
    body = [s for s in slide.placeholders if s.placeholder_format.idx == 1]
    if body:
        body[0].text_frame.text = str(text or "")


def _write_text_kind(p: Path, op: str, inp: dict) -> None:
    if op == "create":
        p.write_text(str(inp.get("text") or ""), encoding="utf-8")
    elif op == "append":
        old = p.read_text(encoding="utf-8")
        p.write_text(old + ("" if not old or old.endswith("\n") else "\n") + str(inp.get("text") or "") + "\n", encoding="utf-8")
    elif op == "replace":
        old = p.read_text(encoding="utf-8")
        if str(inp["find"]) not in old:
            raise DocError(f"{inp['find']!r} is not in the file.")
        p.write_text(old.replace(str(inp["find"]), str(inp.get("replace_with") or "")), encoding="utf-8")
    else:
        raise DocError(f"{op} does not apply to a text file.")


def _write_csv(p: Path, op: str, inp: dict) -> None:
    rows = []
    if op != "create":
        with open(p, newline="", encoding="utf-8-sig") as f:
            rows = list(csv.reader(f))
    if op in ("create", "append"):
        rows += _rows(inp)
    elif op == "set_cell":
        r, c = _cell_parts(inp["cell"])
        while len(rows) < r:
            rows.append([])
        rows[r - 1] += [""] * (c - len(rows[r - 1]))
        rows[r - 1][c - 1] = str(inp.get("value", ""))
    elif op == "replace":
        hit = [any(str(inp["find"]) in x for x in r) for r in rows]
        if not any(hit):
            raise DocError(f"{inp['find']!r} is not in the file.")
        rows = [[x.replace(str(inp["find"]), str(inp.get("replace_with") or "")) for x in r] for r in rows]
    else:
        raise DocError(f"{op} does not apply to a csv file.")
    with open(p, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows)


def _write_docx(p: Path, op: str, inp: dict) -> None:
    from docx import Document
    d = Document() if op == "create" else Document(str(p))
    if op in ("create", "append"):
        _add_docx_lines(d, inp.get("text"))
    elif op == "replace":
        n = sum(_replace_in_paragraph(para, str(inp["find"]), str(inp.get("replace_with") or ""))
                for para in _docx_paragraphs(d))
        if not n:
            raise DocError(f"{inp['find']!r} is not in the document.")
    else:
        raise DocError(f"{op} does not apply to a docx file.")
    d.save(str(p))


def _write_xlsx(p: Path, op: str, inp: dict) -> None:
    import openpyxl
    book = openpyxl.Workbook() if op == "create" else openpyxl.load_workbook(str(p))
    name = str(inp.get("sheet") or "")
    if op == "create":
        ws = book.active
        if name:
            ws.title = name[:31]
        for r in _rows(inp):
            ws.append(r)
    elif op == "add_sheet":
        _need(inp, "sheet")
        if name in book.sheetnames:
            raise DocError(f"There is a sheet {name!r} already.")
        ws = book.create_sheet(name[:31])
        for r in inp.get("rows") and _rows(inp) or []:
            ws.append(r)
    else:
        if name and name not in book.sheetnames:
            raise DocError(f"No sheet {name!r}. Sheets: {', '.join(book.sheetnames)}.")
        ws = book[name] if name else book.worksheets[0]
        if op == "append":
            for r in _rows(inp):
                ws.append(r)
        elif op == "set_cell":
            r, c = _cell_parts(inp["cell"])
            ws.cell(row=r, column=c).value = inp.get("value")
        elif op == "replace":
            n = 0
            for row in ws.iter_rows():
                for c in row:
                    if isinstance(c.value, str) and str(inp["find"]) in c.value:
                        c.value = c.value.replace(str(inp["find"]), str(inp.get("replace_with") or ""))
                        n += 1
            if not n:
                raise DocError(f"{inp['find']!r} is not in sheet {ws.title}.")
        else:
            raise DocError(f"{op} does not apply to an xlsx file.")
    book.save(str(p))


def _write_pptx(p: Path, op: str, inp: dict) -> None:
    from pptx import Presentation
    pres = Presentation() if op == "create" else Presentation(str(p))
    if op == "create":
        for s in _slides(inp):
            _add_slide(pres, s.get("title"), s.get("text"))
    elif op == "add_slide":
        _add_slide(pres, inp.get("title"), inp.get("text"))
    elif op == "replace":
        n = 0
        for slide in pres.slides:
            for sh in slide.shapes:
                if sh.has_text_frame:
                    for para in sh.text_frame.paragraphs:
                        if para.runs:
                            n += _replace_in_paragraph(para, str(inp["find"]), str(inp.get("replace_with") or ""))
        if not n:
            raise DocError(f"{inp['find']!r} is not on any slide.")
    else:
        raise DocError(f"{op} does not apply to a pptx file.")
    pres.save(str(p))


def write(inp: dict) -> str:
    """Create or edit one file, then read it back: what the file holds now."""
    op = str(inp.get("do") or "")
    p = resolve(inp.get("path"))
    kind = p.suffix.lower()
    if kind == ".pdf":
        raise DocError("A pdf can only be read here. Make a docx and export it, or write the text file.")
    if kind not in (".docx", ".xlsx", ".pptx", ".csv") + TEXT_KINDS:
        raise DocError(f"{kind or 'this'} files are not supported: docx, xlsx, pptx, csv, txt, md (pdf read only).")
    if op == "create":
        p.parent.mkdir(parents=True, exist_ok=True)
    elif not p.is_file():
        raise DocError(f"There is no file at {p}.")
    if op == "replace":
        _need(inp, "find")
    if op == "set_cell":
        _need(inp, "cell")
    try:
        if kind == ".docx":
            _write_docx(p, op, inp)
        elif kind == ".xlsx":
            _write_xlsx(p, op, inp)
        elif kind == ".pptx":
            _write_pptx(p, op, inp)
        elif kind == ".csv":
            _write_csv(p, op, inp)
        else:
            _write_text_kind(p, op, inp)
    except DocError:
        raise
    except Exception as exc:
        raise DocError(f"{p.name} could not be changed ({type(exc).__name__}: {str(exc)[:120]}).")
    back = read(p, str(inp.get("sheet") or "") if kind == ".xlsx" and op != "add_sheet" else "", BACK_CHARS)
    return f"Done: {op} {p}. It now holds:\n{back}"


def run(inp: dict) -> str:
    """The tool: one operation, its result or what is wrong, as text for the model."""
    op = str(inp.get("do") or "")
    if op not in OPS:
        return f"do is one of: {', '.join(OPS)}."
    try:
        if op == "read":
            return read(resolve(inp.get("path")), str(inp.get("sheet") or ""))
        return write(inp)
    except DocError as exc:
        return str(exc)
