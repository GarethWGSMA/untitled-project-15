"""Document Management annex gets a tracked 'Doc history - application of CR's' table, formatted like the annex's own tables.
Run:  python -m tests.test_history_table  (from ./backend)"""
import io
import sys
import zipfile

from lxml import etree

sys.path.insert(0, ".")
from app import docx_merge as dm  # noqa: E402
from tests.test_merge_regressions import AUTHOR, docx, q, run  # noqa: E402

D = f'w:author="{AUTHOR}" w:date="2025-10-01T00:00:00Z"'


def p_(t, style="NormalParagraph"):
    return f'<w:p><w:pPr><w:pStyle w:val="{style}"/></w:pPr>{run(t)}</w:p>'


def cell(t, w, fill=None, span=None):
    pr = f'<w:tcW w:w="{w}" w:type="dxa"/>' + (f'<w:gridSpan w:val="{span}"/>' if span else "") + (f'<w:shd w:val="clear" w:color="auto" w:fill="{fill}"/>' if fill else "")
    return f'<w:tc><w:tcPr>{pr}</w:tcPr><w:p><w:pPr><w:spacing w:before="60"/></w:pPr><w:r><w:rPr><w:b/></w:rPr><w:t>{t}</w:t></w:r></w:p></w:tc>'


HIST = ('<w:tbl><w:tblPr><w:tblW w:w="9000" w:type="dxa"/><w:tblBorders><w:top w:val="single" w:sz="4"/></w:tblBorders></w:tblPr>'
        '<w:tblGrid><w:gridCol w:w="1000"/><w:gridCol w:w="2000"/><w:gridCol w:w="6000"/></w:tblGrid>'
        f'<w:tr>{cell("Version", 1000, "C00000")}{cell("Date", 2000, "C00000")}{cell("Additions", 6000, "C00000")}</w:tr>'
        f'<w:tr>{cell("Draft 0", 1000)}{cell("3rd December", 2000)}{cell("Initial draft", 6000)}</w:tr></w:tbl>')

TARGET_BODY = (p_("Meetings are held twice a year.") + p_("Annex K", "Annex") + p_("Document Management", "Annex")
               + p_("Detailed Document History", "ANNEXheading1") + HIST + p_("Other Information"))


def cr(text_before, ins, text_after):
    return docx(f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/></w:pPr>{run(text_before)}<w:ins w:id="5" {D}>{run(ins)}</w:ins>{run(text_after)}</w:p>')


def _root(out):
    return etree.fromstring(zipfile.ZipFile(io.BytesIO(out)).read("word/document.xml"))


def _cells(tbl):
    return [[dm._blk_text(tc) for tc in tr.findall(q("tc"))] for tr in tbl.findall(q("tr"))]


def run_merge(crs):
    return dm.merge(docx(TARGET_BODY), crs, apply=True, target_name="Std_v1.docx", draft_title="Std_v1_merged_draft")


def test_table_added_with_columns_values_and_order():
    c = cr("Meetings are held ", "only ", "twice a year.")
    out, rep = run_merge([("CR1_a.docx", c), ("CR2_b.docx", c)])
    assert rep["history_table"]["added"]
    root = _root(out)
    tbls = list(root.iter(q("tbl")))
    assert len(tbls) == 2
    rows = _cells(tbls[1])
    assert rows[0] == ["Version", "Date", "Additions", "Target"]
    assert rows[1][0] == "Std_v1_merged_draft" and rows[1][3] == "Std_v1.docx"
    assert rows[1][1] and rows[1][1][0].isdigit()
    adds = [dm._blk_text(p) for p in tbls[1].findall(q("tr"))[1].findall(q("tc"))[2].findall(q("p"))]
    assert adds[0] == "CR1_a.docx"
    head = [p for p in root.iter(q("p")) if dm._blk_text(p) == dm.HISTORY_TITLE]
    assert head and dm._pstyle(head[0]) == "ANNEXheading1"
    assert head[0].getnext() is tbls[1] and tbls[0].getnext() is head[0]


def test_table_copies_the_look_of_the_annex_tables_and_is_tracked():
    out, rep = run_merge([("CR1.docx", cr("Meetings are held ", "only ", "twice a year."))])
    tbls = list(_root(out).iter(q("tbl")))
    new = tbls[1]
    assert new.find(f"{q('tblPr')}/{q('tblBorders')}") is not None
    widths = [int(g.get(q("w"))) for g in new.findall(f"{q('tblGrid')}/{q('gridCol')}")]
    assert len(widths) == 4 and sum(widths) == 9000
    hdr = new.findall(q("tr"))[0].findall(q("tc"))
    assert all(tc.find(f"{q('tcPr')}/{q('shd')}").get(q("fill")) == "C00000" for tc in hdr)
    assert all(tc.find(f"{q('tcPr')}/{q('gridSpan')}") is None for tc in hdr)
    assert all(tr.find(f"{q('trPr')}/{q('ins')}") is not None for tr in new.findall(q("tr")))
    assert all(t.getparent().getparent().tag == q("ins") for t in new.iter(q("t")))


def test_no_table_when_nothing_was_applied_or_no_annex():
    out, rep = dm.merge(docx(TARGET_BODY), [("CR1.docx", cr("Nothing like this ", "x", "anywhere in the target at all."))], apply=True,
                        target_name="T.docx", draft_title="T_merged_draft")
    assert not rep["history_table"]["added"] and len(list(_root(out).iter(q("tbl")))) == 1
    plain = docx(p_("Meetings are held twice a year."))
    out, rep = dm.merge(plain, [("CR1.docx", cr("Meetings are held ", "only ", "twice a year."))], apply=True,
                        target_name="T.docx", draft_title="T_merged_draft")
    assert not rep["history_table"]["added"] and "Document Management" in rep["history_table"]["reason"]


def test_annex_heading_with_annex_letter_and_spaced_colon():
    """AA.35 layout: one heading 'Annex E : Document Management', then 'Document History' and the table."""
    for head in ("Annex E : Document Management", "Annex E: Document Management", "Annex E \u2013 Document Management", "Document  Management"):
        body = (p_("Meetings are held twice a year.") + p_(head, "Annex") + p_("Document History", "ANNEXheading1") + HIST + p_("Other Information"))
        out, rep = dm.merge(docx(body), [("CR1.docx", cr("Meetings are held ", "only ", "twice a year."))], apply=True,
                            target_name="AA.35.docx", draft_title="AA.35_merged_draft")
        assert rep["history_table"]["added"], (head, rep["history_table"])
        assert len(list(_root(out).iter(q("tbl")))) == 2
    assert dm._is_docman_heading("Annex E : Document Management") and not dm._is_docman_heading("Document Management Plan for the year")


def test_any_annex_label_and_any_paragraph_style():
    for head in ("Annex A Document Management", "Annex 12 - Document Management", "Annex AB.1: Document Management", "ANNEX Z \u2014 DOCUMENT MANAGEMENT",
                 "Annex (Informative) : Document Management", "Document Management:"):
        assert dm._is_docman_heading(head), head
    for bad in ("See Annex E for Document Management", "Annex E : Document Management Plan", "Document Management Plan", "Annex E : Document History"):
        assert not dm._is_docman_heading(bad), bad
    body = p_("Meetings are held twice a year.") + p_("Annex Q : Document Management", "NormalParagraph") + HIST + p_("Other Information")
    out, rep = dm.merge(docx(body), [("CR1.docx", cr("Meetings are held ", "only ", "twice a year."))], apply=True,
                        target_name="T.docx", draft_title="T_merged_draft")
    assert rep["history_table"]["added"], rep["history_table"]


def test_shown_in_preview_but_not_written():
    out, rep = dm.merge(docx(TARGET_BODY), [("CR1.docx", cr("Meetings are held ", "only ", "twice a year."))], apply=False,
                        target_name="T.docx", draft_title="T_merged_draft")
    h = rep["history_table"]
    assert h["added"] and h["preview"] and h["additions"] == ["CR1.docx"] and h["target"] == "T.docx"


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
            print("ok", n)
