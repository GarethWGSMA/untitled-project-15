"""CR50018 patterns: (1) a paragraph deleted and typed again, (2) a column inserted into an existing table.
Run:  python -m tests.test_tables_and_retype  (from ./backend)"""
import sys
import zipfile
import io

from lxml import etree

sys.path.insert(0, ".")
from app import docx_merge as dm  # noqa: E402
from tests.test_merge_regressions import AUTHOR, W, docx, q, run  # noqa: E402

D = f'w:author="{AUTHOR}" w:date="2025-10-01T00:00:00Z"'
LONG = "Work Items refer to any deliverable of an ISIG as defined in section "


def p_(t, style="Normal"):
    return f'<w:p><w:pPr><w:pStyle w:val="{style}"/></w:pPr>{run(t)}</w:p>'


def _doc(out):
    return etree.fromstring(zipfile.ZipFile(io.BytesIO(out)).read("word/document.xml"))


def test_deleted_then_retyped_paragraph_stays_in_the_draft_with_its_edit():
    target = docx(p_("4.1.1\t" + LONG + "3.3.") + p_("4.1.2\tDepending upon the granularity required."))
    gone = (f'<w:p><w:pPr><w:rPr><w:del w:id="1" {D}/></w:rPr></w:pPr><w:del w:id="2" {D}><w:r><w:delText xml:space="preserve">4.1.1\t{LONG}3.3.</w:delText></w:r></w:del></w:p>')
    retyped = (f'<w:p>{run("4.1.1\t" + LONG)}<w:ins w:id="3" {D}>{run("4.1.5")}</w:ins><w:del w:id="4" {D}>{run("3.3", "delText")}</w:del>{run(".")}</w:p>')
    cr = docx(gone + retyped + p_("4.1.2\tDepending upon the granularity required."))
    out, rep = dm.merge(target, [("cr.docx", cr)], apply=True)
    root = _doc(out)
    para = next(p for p in root.iter(q("p")) if dm._visible_text(p).startswith("4.1.1"))
    assert para.find(f"{q('pPr')}/{q('rPr')}/{q('del')}") is None, "paragraph must not be deleted"
    assert "4.1.5" in dm._visible_text(para) and "3.3" not in dm._visible_text(para)


def _tbl(rows, grid):
    g = "".join(f'<w:gridCol w:w="{w}"/>' for w in grid)
    return f'<w:tbl><w:tblPr/><w:tblGrid>{g}</w:tblGrid>{"".join(rows)}</w:tbl>'


def _tc(inner, w):
    return f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/></w:tcPr>{inner}</w:tc>'


def test_inserted_column_goes_into_the_target_table_cells():
    def row(a, b):
        return f"<w:tr>{_tc(p_(a), 1700)}{_tc(p_(b), 7500)}</w:tr>"
    target = docx(p_("4.1.5\tTypes.") + _tbl([row("Document", "Notes"), row("Normative", "Needs approval of the work item")], [1700, 7500]) + p_("After."))

    def crow(a, mid, b):
        ins = f'<w:p><w:pPr><w:rPr><w:ins w:id="9" {D}/></w:rPr></w:pPr><w:ins w:id="{10 + len(mid)}" {D}>{run(mid)}</w:ins></w:p>'
        return f"<w:tr>{_tc(p_(a), 1700)}{_tc(ins, 1800)}{_tc(p_(b), 5700)}</w:tr>"
    cr = docx(p_("4.1.5\tTypes.") + _tbl([crow("Document", "ISIG Deliverable", "Notes"), crow("Normative", "Industry Specification", "Needs approval of the work item")],
                                         [1700, 1800, 5700]) + p_("After."))
    out, rep = dm.merge(target, [("cr.docx", cr)], apply=True)
    root = _doc(out)
    tbl = next(root.iter(q("tbl")))
    rows = tbl.findall(q("tr"))
    assert all(len(r.findall(q("tc"))) == 3 for r in rows)
    assert [dm._visible_text(r.findall(q("tc"))[1].find(q("p"))) for r in rows] == ["ISIG Deliverable", "Industry Specification"]
    assert all(r.findall(q("tc"))[1].find(f"{q('tcPr')}/{q('cellIns')}") is not None for r in rows)
    assert len(tbl.find(q("tblGrid")).findall(q("gridCol"))) == 3
    body = root.find(q("body"))
    after = [dm._visible_text(p) for p in body.findall(q("p"))]
    assert "ISIG Deliverable" not in after and "Industry Specification" not in after, "text must not be loose after the table"


def test_sample_cr_pack_merges_fully_with_three_ai_decisions():
    from tests import make_ai_sample_cr as m
    out, rep = dm.merge(m.TARGET, [("c.docx", m.CR)], True, lambda case: {"choice": "A", "reasoning": "same clause", "model": "GPT-4.1"})
    assert rep["totals"]["ai_decisions"] == 3 and rep["ai_use"]["used"] is True
    text = "".join(_doc(out).itertext())
    for needle in ("three times", "ten ", "or lose voting rights", "All decisions are recorded"):
        assert needle in text, needle


def test_renamed_section_is_flagged_ambiguous_and_the_ai_is_not_asked():
    from tests import make_ai_sample_cr as m
    from tests.make_sample_cr import H, edit
    from tests.test_merge_regressions import docx as mk
    cr = mk(H("2 Complaints and appeals")
            + edit("Operators are obliged to notify the committee of incidents within ", "", "ten ", "days.", 20))
    calls = []
    out, rep = dm.merge(m.TARGET, [("c.docx", cr)], True, lambda case: calls.append(case) or {"choice": "A", "model": "GPT-4.1"})
    assert calls == [] and rep["ai_decisions"] == []
    amb = rep["ambiguous_sections"]
    assert len(amb) == 1 and amb[0]["candidates"][0]["number"] == "2"
    assert "ten " not in "".join(_doc(out).itertext())


def _two_level_target():
    from tests import make_ai_sample_cr as m
    from tests.make_sample_cr import p
    from tests.test_merge_regressions import docx as mk
    return mk(m.H("1 Meetings") + p("1.1\tAn unrelated clause.") + m.H("2 Reporting")
              + p("2.1 Reporting rules", "Heading2")
              + p("2.1.1\tThe operator shall report every incident to the committee within thirty days of discovery.")
              + p("2.1.2\tEach member must pay the annual subscription fee before the end of the first quarter."))


def test_bold_numbered_heading_without_heading_style_sets_the_section():
    from tests.make_sample_cr import edit, p
    from tests.test_merge_regressions import docx as mk
    cr = mk(p("2.1 Reporting rules")  # no Heading style
            + edit("Operators are obliged to notify the committee of incidents within ", "", "ten ", "days.", 20))
    seen = []
    out, rep = dm.merge(_two_level_target(), [("c.docx", cr)], True, lambda case: seen.append(case) or {"choice": "A", "model": "GPT-4.1"})
    assert seen and seen[0]["cr_section"].startswith("2.1"), seen
    assert rep["requests"][0]["changes"][0]["section_rule"] == "Numbered heading text (no Heading style)"
    assert rep["ambiguous_sections"] == []


def test_title_only_section_match_goes_to_review_and_is_not_placed():
    from tests.make_sample_cr import edit, p
    from tests.test_merge_regressions import docx as mk
    cr = mk(p("7.9 Reporting rules")  # number not in the target, title matches
            + edit("Operators are obliged to notify the committee of incidents within ", "", "ten ", "days.", 20))
    calls = []
    out, rep = dm.merge(_two_level_target(), [("c.docx", cr)], True, lambda case: calls.append(case) or {"choice": "A"})
    amb = rep["ambiguous_sections"]
    assert calls == [] and len(amb) == 1 and amb[0]["rule"] == "title only"
    assert amb[0]["candidates"][0]["label"] == "by title"
    assert "ten " not in "".join(_doc(out).itertext())


def test_each_placed_change_records_the_rule_and_target_section():
    from tests import make_ai_sample_cr as m
    out, rep = dm.merge(m.TARGET, [("c.docx", m.CR)], True, lambda case: {"choice": "A", "model": "GPT-4.1"})
    ch = [c for c in rep["requests"][0]["changes"] if c.get("target_rule")]
    assert ch and all(c["target_section"] for c in ch)
    rules = {c["target_rule"] for c in ch}
    assert "AI-assisted choice among candidates" in rules and any("text match" in r for r in rules), rules


def test_a_similar_paragraph_in_another_section_does_not_beat_the_one_in_the_cr_section():
    from tests.make_sample_cr import H, edit, p
    from tests.test_merge_regressions import docx as mk
    same = "The operator shall keep the logs for a period of ninety days after the incident."
    tgt = mk(H("1 Meetings") + p(same) + H("2 Reporting") + p(same))  # identical text in both sections
    cr = mk(H("2 Reporting") + edit("The operator shall keep the logs for a period of ", "ninety", "sixty", " days after the incident.", 10))
    out, rep = dm.merge(tgt, [("c.docx", cr)], True, None)
    ch = rep["requests"][0]["changes"][0]
    assert ch["target_section"].startswith("2 Reporting"), ch
    assert ch["target_rule"] == "exact text match in the CR's section", ch["target_rule"]


def test_identical_paragraphs_in_the_same_section_are_flagged_as_possible_duplicates():
    from tests.make_sample_cr import H, edit, p
    from tests.test_merge_regressions import docx as mk
    same = "The operator shall keep the logs for a period of ninety days after the incident."
    tgt = mk(H("1 Meetings") + p(same) + p(same) + H("2 Other") + p(same))
    cr = mk(H("1 Meetings") + edit("The operator shall keep the logs for a period of ", "ninety", "sixty", " days after the incident.", 10))
    out, rep = dm.merge(tgt, [("c.docx", cr)], True, None)
    assert rep["requests"][0]["changes"][0]["duplicate_candidates"] == 2  # two in section 1; the copy in section 2 is not counted
    # a unique paragraph is not flagged
    tgt2 = mk(H("1 Meetings") + p(same) + H("2 Other") + p(same))
    out, rep = dm.merge(tgt2, [("c.docx", cr)], True, None)
    assert "duplicate_candidates" not in rep["requests"][0]["changes"][0]



def _req_row(i, t, inserted=False, marked=True):
    mark = f'<w:trPr><w:ins w:id="50" {D}/></w:trPr>' if inserted and marked else ""
    def cell(txt, w):
        if not inserted:
            return _tc(p_(txt), w)
        return _tc(f'<w:p><w:pPr><w:rPr><w:ins w:id="51" {D}/></w:rPr></w:pPr><w:ins w:id="52" {D}>{run(txt)}</w:ins></w:p>', w)
    return f"<w:tr>{mark}{cell(i, 1700)}{cell(t, 7500)}</w:tr>"


def test_inserted_row_becomes_a_real_row_in_the_existing_table():
    target = docx(p_("4.14.6\tCertificates.") + _tbl([_req_row("CERTPK10", "As per CERTPK9."), _req_row("CERTPK11", "The eUICC SHALL have knowledge of the CI.")], [1700, 7500]) + p_("Table 4.14.6.1"))
    cr = docx(p_("4.14.6\tCertificates.") + _tbl([_req_row("CERTPK10", "As per CERTPK9."), _req_row("CERTPK11", "The eUICC SHALL have knowledge of the CI."),
                                                _req_row("CERTPKxy", "As per CERTPK10, the SM-DP+ SHALL verify.", inserted=True)], [1700, 7500]) + p_("Table 4.14.6.1"))
    out, rep = dm.merge(target, [("cr.docx", cr)], apply=True)
    root = _doc(out)
    tbl = next(root.iter(q("tbl")))
    rows = tbl.findall(q("tr"))
    assert len(rows) == 3, "the new row must be inside the table"
    last = rows[-1]
    cells = [dm._cell_text(c, False) for c in last.findall(q("tc"))]
    assert cells == ["CERTPKxy", "As per CERTPK10, the SM-DP+ SHALL verify."], cells
    mk = last.find(f"{q('trPr')}/{q('ins')}")
    assert mk is not None and mk.get(q("author")) == AUTHOR, "the row is a tracked insertion"
    assert last.find(f".//{q('tc')}/{q('p')}/{q('ins')}") is not None, "cell text is a tracked insertion"
    body_text = [dm._visible_text(p) for p in root.find(q("body")).findall(q("p"))]
    assert not any("CERTPKxy" in t for t in body_text), "no loose paragraph outside the table"
    assert rep["unapplied"] == [] if "unapplied" in rep else True


def test_inserted_row_in_the_middle_goes_after_the_row_above_it():
    target = docx(_tbl([_req_row("A1", "First."), _req_row("A3", "Third.")], [1700, 7500]))
    cr = docx(_tbl([_req_row("A1", "First."), _req_row("A2", "Second.", inserted=True), _req_row("A3", "Third.")], [1700, 7500]))
    out, _ = dm.merge(target, [("cr.docx", cr)], apply=True)
    rows = next(_doc(out).iter(q("tbl"))).findall(q("tr"))
    assert [dm._cell_text(r.findall(q("tc"))[0], False) for r in rows] == ["A1", "A2", "A3"]


def test_inserted_row_is_reported_in_review_without_changing_anything():
    target = docx(_tbl([_req_row("A1", "First.")], [1700, 7500]))
    cr = docx(_tbl([_req_row("A1", "First."), _req_row("A2", "Second.", inserted=True)], [1700, 7500]))
    _, rep = dm.merge(target, [("cr.docx", cr)], apply=False)
    assert any(c["paragraph"] == "New table row" for r in rep["requests"] for c in r["changes"])


def test_row_whose_text_is_all_tracked_but_has_no_row_marker_is_still_a_new_row():
    """Word often tracks only the text of a new row (CR28001R02 CERTPKxy), leaving the row itself unmarked."""
    target = docx(_tbl([_req_row("CERTPK10", "As per CERTPK9."), _req_row("CERTPK11", "The eUICC SHALL have knowledge of the CI.")], [1700, 7500]) + p_("Table 4.14.6.1"))
    cr = docx(_tbl([_req_row("CERTPK10", "As per CERTPK9."), _req_row("CERTPK11", "The eUICC SHALL have knowledge of the CI."),
                    _req_row("CERTPKxy", "As per CERTPK10, the SM-DP+ SHALL verify.", inserted=True, marked=False)], [1700, 7500]) + p_("Table 4.14.6.1"))
    out, _ = dm.merge(target, [("cr.docx", cr)], apply=True)
    root = _doc(out)
    rows = next(root.iter(q("tbl"))).findall(q("tr"))
    assert len(rows) == 3
    assert [dm._cell_text(c, False) for c in rows[-1].findall(q("tc"))] == ["CERTPKxy", "As per CERTPK10, the SM-DP+ SHALL verify."]
    assert rows[-1].find(f"{q('trPr')}/{q('ins')}") is not None, "the draft row is marked as a tracked insertion"
    assert not any("CERTPKxy" in dm._visible_text(p) for p in root.find(q("body")).findall(q("p")))


def _cell_paras(root, row_id):
    for tr in root.iter(q("tr")):
        tcs = tr.findall(q("tc"))
        if tcs and dm._cell_text(tcs[0], False) == row_id:
            return [dm._visible_text(p) for p in tcs[1].findall(q("p"))]
    return None


def test_note_added_inside_a_table_cell_goes_in_that_cell_not_after_the_table():
    """CR28001R02: a NOTE is typed as the last paragraph of the CERTPK10 requirement cell."""
    last = "If any of these applicable verifications fail, the Public Key Certificate SHALL be considered as invalid."
    note = "NOTE: More than one GSMA CI may exist. The list is provided by the GSMA."
    def tc_t(paras, w):
        return _tc("".join(paras), w)
    target = docx(p_("4.14.6\tCertificates.") + _tbl([
        f"<w:tr>{_tc(p_('CERTPK10'), 1700)}{tc_t([p_('The Public Key Certificate is valid if:'), p_(last)], 7500)}</w:tr>",
        _req_row("CERTPK11", "The eUICC SHALL have knowledge of the CI."),
    ], [1700, 7500]) + p_("Table 4.14.6.1"))
    split_mark = f'<w:p><w:pPr><w:rPr><w:ins w:id="60" {D}/></w:rPr></w:pPr>{run(last)}</w:p>'
    blank = f'<w:p><w:pPr><w:rPr><w:ins w:id="61" {D}/></w:rPr></w:pPr></w:p>'
    note_p = f'<w:p><w:pPr/><w:ins w:id="62" {D}>{run(note)}</w:ins></w:p>'
    cr = docx(p_("4.14.6\tCertificates.") + _tbl([
        f"<w:tr>{_tc(p_('CERTPK10'), 1700)}{tc_t([p_('The Public Key Certificate is valid if:'), split_mark, blank, note_p], 7500)}</w:tr>",
        _req_row("CERTPK11", "The eUICC SHALL have knowledge of the CI."),
    ], [1700, 7500]) + p_("Table 4.14.6.1"))
    out, rep = dm.merge(target, [("cr.docx", cr)], apply=True)
    root = _doc(out)
    paras = _cell_paras(root, "CERTPK10")
    assert paras is not None and paras[-1] == note, paras
    assert paras[-2] == last, paras
    note_el = next(p for p in root.iter(q("p")) if dm._visible_text(p) == note)
    assert note_el.find(f"{q('pPr')}/{q('rPr')}/{q('ins')}") is not None and note_el.find(q("ins")) is not None, "tracked insertion"
    assert not any(note in dm._visible_text(p) for p in root.find(q("body")).findall(q("p"))), "not loose after the table"
    assert len(next(root.iter(q("tbl"))).findall(q("tr"))) == 2

if __name__ == "__main__":
    n = 0
    for k, v in list(globals().items()):
        if k.startswith("test_"):
            v(); n += 1; print("ok", k)
    print(f"{n}/{n} passed")
