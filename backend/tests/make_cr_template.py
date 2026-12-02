"""Builds frontend/public/test-files/CR-template.docx - the fixed layout change-request authors must follow.
Run from ./backend:  python -m tests.make_cr_template"""
import copy
import os
from datetime import datetime, timezone

from docx import Document
from docx.enum.text import WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

AUTHOR = "Author Name"
DATE = datetime(2026, 1, 1, tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
_id = [100]


def _tc(kind, text):
    _id[0] += 1
    e = OxmlElement("w:ins" if kind == "ins" else "w:del")
    e.set(qn("w:id"), str(_id[0])); e.set(qn("w:author"), AUTHOR); e.set(qn("w:date"), DATE)
    r = OxmlElement("w:r")
    t = OxmlElement("w:t" if kind == "ins" else "w:delText")
    t.set(qn("xml:space"), "preserve"); t.text = text
    r.append(t); e.append(r)
    return e


def _plain(text):
    r = OxmlElement("w:r"); t = OxmlElement("w:t")
    t.set(qn("xml:space"), "preserve"); t.text = text; r.append(t)
    return r


def cell_edit(cell, parts):
    """parts: list of (kind, text) where kind is 'plain' | 'ins' | 'del' - written as real tracked changes."""
    p = cell.paragraphs[0]
    for kind, text in parts:
        p._p.append(_plain(text) if kind == "plain" else _tc(kind, text))


def shade(cell, fill="D9E2F3"):
    sh = OxmlElement("w:shd"); sh.set(qn("w:val"), "clear"); sh.set(qn("w:fill"), fill)
    cell._tc.get_or_add_tcPr().append(sh)


def header_row(tbl, labels):
    for c, l in zip(tbl.rows[0].cells, labels):
        c.text = ""
        c.paragraphs[0].add_run(l).bold = True
        shade(c)


def build():
    d = Document()
    d.styles["Normal"].font.name = "Arial"; d.styles["Normal"].font.size = Pt(10)

    # 1. Cover page + metadata table
    d.add_heading("Change Request", 0)
    d.add_paragraph("Template version 1.0 - copy this file, fill it in, and do not change the layout.")
    d.add_paragraph()
    meta = d.add_table(rows=1, cols=2); meta.style = "Table Grid"
    header_row(meta, ["Field", "Value"])
    for k, v in [("CR number", "CR0000"), ("Revision", "R01"), ("Target document", "e.g. TS.43 v1.0"),
                 ("Target version", "e.g. v1.0"), ("Author", "Name"), ("Organisation", "Company"),
                 ("Date", "YYYY-MM-DD"), ("Title of change", "Short title"),
                 ("Reason for change", "One or two sentences")]:
        r = meta.add_row().cells; r[0].text = k; r[1].text = v
    d.add_paragraph().add_run().add_break(WD_BREAK.PAGE)

    # 2. Change table
    d.add_heading("Changes", 1)
    d.add_paragraph("One row per change. Every row names its section by number AND title, copied exactly from the target document.")
    ct = d.add_table(rows=1, cols=4); ct.style = "Table Grid"
    header_row(ct, ["Ref", "Section number", "Section title", "Change (tracked)"])

    # 3. Worked examples (real tracked changes in the Change cell)
    rows = [
        ("1", "2.1", "Reporting", [("plain", "The operator shall report every incident within "), ("del", "thirty"), ("ins", "ten"), ("plain", " days.")]),
        ("2", "2.3", "Membership", [("plain", "Existing sentence stays. "), ("ins", "A new sentence that is added at the end.")]),
        ("3", "3.4", "Retention", [("del", "This whole sentence is deleted.")]),
    ]
    for ref, num, title, parts in rows:
        c = ct.add_row().cells
        c[0].text, c[1].text, c[2].text = ref, num, title
        cell_edit(c[3], parts)
    d.add_paragraph()
    d.add_paragraph("Examples above: row 1 is a replacement (delete + insert), row 2 is an insertion, row 3 is a deletion. "
                    "Delete these example rows before submitting.").runs[0].italic = True
    d.add_paragraph().add_run().add_break(WD_BREAK.PAGE)

    # 4. Instructions page
    d.add_heading("Rules for authors (mandatory)", 1)
    for rule in [
        "Turn on Track Changes (Review > Track Changes) BEFORE typing in the Change column. Never use highlighting, colour or strikethrough to mark a change.",
        "Use one row per change. Do not merge cells and do not split one change across rows.",
        "Section number: the number exactly as in the target document (e.g. 4.1.5). Type it as plain text in its own cell.",
        "Section title: the title exactly as in the target document. Number and title must both be given and must match the same section.",
        "Replacement: delete the old words and insert the new ones in the same cell, in the same sentence.",
        "Quote the whole sentence in the Change cell, with only the changed words tracked, so the surrounding words show where the change goes.",
        "New section or new paragraph: put the new text in the Change cell as a tracked insertion and give the section it belongs in (or its parent).",
        "Do not put tables, diagrams or images inside the Change cell. Attach them in a separate Annex heading in this file and refer to them by row Ref.",
        "Do not edit the target section text anywhere else in this file; the Changes table is the only place edits are read from.",
        "Do not rename, reorder or remove the table columns. Keep this file as .docx.",
        "Name the file CRnnnnRnn_short-title.docx.",
    ]:
        d.add_paragraph(rule, style="List Number")

    out = os.path.join("..", "frontend", "public", "test-files")
    os.makedirs(out, exist_ok=True)
    d.save(os.path.join(out, "CR-template.docx"))


if __name__ == "__main__":
    build()
    print("wrote CR-template.docx")
