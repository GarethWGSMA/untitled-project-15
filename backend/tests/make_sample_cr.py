"""Builds a matched sample target + change request for an end-to-end test of the merge and the AI step.
Run:  python -m tests.make_sample_cr  (from ./backend)  -> ../frontend/public/test-files/
"""
import io
import os
import sys
import zipfile

sys.path.insert(0, ".")
from tests.test_merge_regressions import AUTHOR, docx, run  # noqa: E402

D = lambda n, a=AUTHOR, day="2025-10-01": f'w:id="{n}" w:author="{a}" w:date="{day}T09:00:00Z"'  # noqa: E731


def p(t, style="NormalParagraph"):
    return f'<w:p><w:pPr><w:pStyle w:val="{style}"/></w:pPr>{run(t)}</w:p>'


def edit(pre, dele, ins, post, n, a=AUTHOR):
    out = f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/></w:pPr>{run(pre)}'
    if dele:
        out += f'<w:del {D(n, a)}>{run(dele, "delText")}</w:del>'
    if ins:
        out += f'<w:ins {D(n + 1, a)}>{run(ins)}</w:ins>'
    return out + f'{run(post)}</w:p>'


def new_p(t, n, style="NormalParagraph", a=AUTHOR):
    return (f'<w:p><w:pPr><w:pStyle w:val="{style}"/><w:rPr><w:ins {D(n, a)}/></w:rPr></w:pPr><w:ins {D(n + 1, a)}>{run(t)}</w:ins></w:p>')


def tc(inner, w):
    return f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/></w:tcPr>{inner}</w:tc>'


def tbl(rows, grid):
    g = "".join(f'<w:gridCol w:w="{w}"/>' for w in grid)
    return f'<w:tbl><w:tblPr/><w:tblGrid>{g}</w:tblGrid>{"".join(rows)}</w:tbl>'


H = lambda t: p(t, "Heading1")  # noqa: E731

AI_TARGET = "1.3\tThe operator shall report every incident to the committee within thirty days of discovery."

TARGET = docx(
    H("1 Governance")
    + p("1.1\tThe chair shall convene meetings at least twice a year.")
    + p("1.2\tMembers must submit documents ten days before a meeting, unless the chair agrees otherwise.")
    + p(AI_TARGET)
    + p("1.4\tQuorum is half of the members.")
    + H("2 Documents")
    + p("2.1\tNormative documents require approval of the work item before drafting starts.")
    + p("2.2\tThe following document types may be proposed:")
    + tbl([f"<w:tr>{tc(p('Document'), 2400)}{tc(p('Notes'), 6600)}</w:tr>",
           f"<w:tr>{tc(p('Normative'), 2400)}{tc(p('Requires approval of the work item'), 6600)}</w:tr>",
           f"<w:tr>{tc(p('Non-Normative'), 2400)}{tc(p('Requires approval of the group'), 6600)}</w:tr>"], [2400, 6600])
    + p("2.3\tThis paragraph will be deleted and typed again in the change request.")
    + p("2.4\tA closing clause that no change request touches."))


def crow(a, mid, b, n):
    ins = f'<w:p><w:pPr><w:rPr><w:ins {D(n, "Bob")}/></w:rPr></w:pPr><w:ins {D(n + 1, "Bob")}>{run(mid)}</w:ins></w:p>'
    return f"<w:tr>{tc(p(a), 2400)}{tc(ins, 2000)}{tc(p(b), 4600)}</w:tr>"


RETYPE = "2.3\tThis paragraph will be deleted and typed again in the change request."
CR = docx(
    H("1 Governance")
    + edit("1.1\tThe chair shall convene meetings at least ", "twice", "three times", " a year.", 10)                    # replace (rules)
    + edit("1.2\tMembers must submit documents ten days before a meeting", ", unless the chair agrees otherwise", "", ".", 20)  # delete (rules)
    + edit("Operators are obliged to notify the committee of incidents within ", "", "ten ", "days.", 30)               # AI: reworded
    + edit("1.4\tQuorum is half of the ", "", "voting ", "members.", 40, "Bob")                                        # insert, 2nd author
    + H("2 Documents")
    + p("2.1\tNormative documents require approval of the work item before drafting starts.")
    + new_p("2.1A\tAdministrative documents need no work item approval.", 50)                                           # new paragraph
    + p("2.2\tThe following document types may be proposed:")
    + tbl([crow("Document", "Deliverable", "Notes", 60), crow("Normative", "Industry Specification", "Requires approval of the work item", 64),
           crow("Non-Normative", "White Paper", "Requires approval of the group", 68)], [2400, 2000, 4600])           # new table column
    + f'<w:p><w:pPr><w:rPr><w:del {D(80)}/></w:rPr></w:pPr><w:del {D(81)}>{run(RETYPE, "delText")}</w:del></w:p>'      # delete ...
    + p(RETYPE)                                                                                                       # ... and type again
    + p("2.4\tA closing clause that no change request touches.")
    + new_p("3 Transparency", 90, "Heading1")                                                                          # new section
    + new_p("3.1\tMinutes shall be published within thirty days of each meeting.", 94))


def main():
    out = os.path.join("..", "frontend", "public", "test-files")
    os.makedirs(out, exist_ok=True)
    open(os.path.join(out, "sample-target.docx"), "wb").write(TARGET)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("CR9001R01_sample.docx", CR)
    open(os.path.join(out, "sample-change-requests.zip"), "wb").write(buf.getvalue())
    print("written to", out)


if __name__ == "__main__":
    main()
