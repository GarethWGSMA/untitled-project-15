"""Patterns found in the real change requests (CR50001R04 / CR50003R03). Run: python -m tests.test_real_cr_patterns (from ./backend)

1. "mMeans": the CR author typed an inserted "M" over the "m" of "means" WITHOUT a tracked deletion, so the CR's own
   text already lacks the "m". The merge used to insert "M" after the target's "m".
2. Text inserted by one reviewer and deleted by another (<w:ins><w:del>..) was treated as inserted text.
3. An untracked full stop removed next to a tracked insertion was left in place.
The last tests run the real CR files when they are present in the workspace.
"""
import glob
import io
import os
import re
import sys
import zipfile

from lxml import etree

sys.path.insert(0, ".")
from tests.test_merge_regressions import AUTHOR, W, docx, para, q, run  # noqa: E402
from app import docx_merge as dm  # noqa: E402

DEF1 = "means a Chair or Deputy Chair elected to complete the term of a Chair or Deputy Chair who has resigned their position."
DEF2 = "means a single group of entities comprised of Operator Members and their respective Affiliates."
TASK = "means an expressly defined task to be progressed in an ISIG. "
SUB = "means Subgroups within the ISAG created specifically for the purpose of decision making."
ANCHOR = "This is the paragraph that exists in both the target and the change request document."
TARGET = docx(para(ANCHOR) + para(DEF1) + para(DEF2) + para(TASK) + para(SUB))
DATE = 'w:date="2026-04-14T08:23:00Z"'


def ins(text, author=AUTHOR):
    return f'<w:ins w:id="{abs(hash((text, author))) % 9000 + 100}" w:author="{author}" {DATE}>{run(text)}</w:ins>'


def merge(cr_body):
    out, rep = dm.merge(TARGET, [("CR.docx", docx(para(ANCHOR) + cr_body))])
    root = etree.fromstring(zipfile.ZipFile(io.BytesIO(out)).read("word/document.xml"))
    return list(root.iter(q("p"))), rep


def views(p):
    """(original view, final view) of a paragraph: reject-all / accept-all."""
    rej, acc = [], []
    for r in p.iter(q("r")):
        chain = []
        for a in r.iterancestors():
            if a is p:
                break
            chain.append(etree.QName(a).localname)
        txt = "".join((c.text or "") if etree.QName(c).localname in ("t", "delText") else "\t" if etree.QName(c).localname == "tab" else "" for c in r)
        if not any(c in ("ins", "moveTo") for c in chain):
            rej.append(txt)
        if not any(c in ("del", "moveFrom") for c in chain):
            acc.append(txt)
    return "".join(rej), "".join(acc)


def find(paras, needle):
    return next(p for p in paras if needle in "".join(views(p)))


def kids(p):
    return [(etree.QName(c).localname, "".join(c.itertext())) for c in p if etree.QName(c).localname in ("r", "ins", "del")]


# ---------------------------------------------------------------- 1. "mMeans"
def test_untracked_removal_of_m_next_to_inserted_M_gives_Means():
    """The CR holds only <ins>M</ins> + "eans ...": its "m" was removed without tracking."""
    cr = f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/></w:pPr>{ins("M")}{run(DEF1[1:])}</w:p>'
    paras, rep = merge(cr)
    p = find(paras, "Deputy Chair elected")
    assert kids(p)[:3] == [("del", "m"), ("ins", "M"), ("r", DEF1[1:])], kids(p)
    original, final = views(p)
    assert original == DEF1 and final == "M" + DEF1[1:], (original, final)
    assert "mMeans" not in final
    assert rep["verification"]["not_verbatim"] == [] and rep["requests"][0]["unapplied"] == []


def test_the_usual_delete_m_insert_M_pair_still_works():
    cr = (f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/></w:pPr><w:del w:id="5" w:author="{AUTHOR}">{run("m", "delText")}</w:del>'
          f'{ins("M")}{run(DEF2[1:])}</w:p>')
    paras, _ = merge(cr)
    p = find(paras, "single group of entities")
    assert kids(p)[:3] == [("del", "m"), ("ins", "M"), ("r", DEF2[1:])]


def test_means_with_a_tracked_replacement_and_more_edits():
    """'means Subgroups ...' -> 'Means a set of members ...': several tracked edits plus the untracked 'm'."""
    cr = (f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/></w:pPr>{ins("M")}{run("eans ")}'
          f'<w:del w:id="6" w:author="{AUTHOR}">{run("Subgroups within the ISAG ", "delText")}</w:del>{ins("a set of members of ")}'
          f'{run("created specifically for the purpose of decision making.")}</w:p>')
    paras, rep = merge(cr)
    p = find(paras, "created specifically")
    original, final = views(p)
    assert original == SUB, original
    assert final == "Means a set of members of created specifically for the purpose of decision making.", final
    assert kids(p)[0] == ("del", "m") and kids(p)[1] == ("ins", "M")


# ----------------------------------------------- 2. inserted by one reviewer, deleted by another
def test_text_inserted_then_deleted_by_another_reviewer_is_not_in_the_draft():
    cr = (f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/></w:pPr>{run(DEF1[:40])}'
          f'<w:ins w:id="7" w:author="Alessio Casati"><w:del w:id="8" w:author="Nokia">{run("and ISIG ", "delText")}</w:del></w:ins>'
          f'{ins("added words ")}{run(DEF1[40:])}</w:p>')
    paras, _ = merge(cr)
    p = find(paras, "Deputy Chair elected")
    original, final = views(p)
    assert "and ISIG" not in original + final, "nothing that was inserted and then deleted may appear"
    assert "added words " in final and original == DEF1


# --------------------------------------- 3. untracked full stop removed next to a tracked insertion
def test_untracked_full_stop_removed_next_to_an_insertion():
    """Target: '...in an ISIG. '   CR: '...in an ISIG ' + inserted 'or a Subgroup of an ISIG.'  (its '.' was removed untracked)."""
    cr = f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/></w:pPr>{run(TASK[:-2])}{run(" ")}{ins("or a Subgroup of an ISIG.")}</w:p>'
    paras, _ = merge(cr)
    p = find(paras, "expressly defined task")
    original, final = views(p)
    assert original.strip() == TASK.strip(), original
    assert final.strip() == "means an expressly defined task to be progressed in an ISIG or a Subgroup of an ISIG.", final
    assert ". or" not in final


# ------------------------------------------------------------- spacing next to an inserted space
SCOPE = "6.8.2 The scope of an ISIG Subgroup has to fit under the existing scope."


def _spacing_case(cr_pieces):
    cr = f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/></w:pPr>{cr_pieces}</w:p>'
    target = docx(para(ANCHOR) + para(SCOPE))
    out, rep = dm.merge(target, [("CR.docx", docx(para(ANCHOR) + cr))])
    root = etree.fromstring(zipfile.ZipFile(io.BytesIO(out)).read("word/document.xml"))
    p = next(p for p in root.iter(q("p")) if "ISIG Subgroup" in "".join(views(p)))
    return views(p), rep


def test_inserted_space_the_target_already_has_is_not_doubled():
    """The CR (from 'scopeof') inserts a space; the target already has it, and the CR's final wording has ONE space."""
    (orig, final), rep = _spacing_case(run("6.8.2 The scope") + ins(" ") + run("of an ISIG Subgroup has to fit under the existing scope."))
    # target: 'The scope of'  CR original: 'The scopeof'  -> CR final 'The scope of'
    assert "scope  of" not in final and "scope of" in final, final
    assert orig == SCOPE, orig
    assert rep["verification"]["result_mismatches"] == []


def test_a_double_space_the_cr_really_has_is_kept_exactly():
    """If the CR's own final wording has two spaces, the draft must reproduce them: the CR's text is not 'corrected'."""
    (orig, final), rep = _spacing_case(run("6.8.2 The scope ") + ins(" ") + run("of an ISIG Subgroup has to fit under the existing scope."))
    assert "scope  of" in final, final
    assert rep["verification"]["result_mismatches"] == []


# ------------------------------------------- the safety net: compare the result with the CR's own final wording
def test_result_check_repairs_mMeans_even_if_the_gap_rule_misses_it():
    """Switch the gap rule off: the independent result check must still strike the leftover 'm' in front of the 'M'."""
    cr = f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/></w:pPr>{ins("M")}{run(DEF1[1:])}</w:p>'
    dm._GAP_RULE = False
    try:
        paras, rep = merge(cr)
    finally:
        dm._GAP_RULE = True
    p = find(paras, "Deputy Chair elected")
    original, final = views(p)
    assert final == "M" + DEF1[1:], final
    assert original == DEF1
    assert ("del", "m") in kids(p)
    assert any(d["kind"] == "result check" and d["decision"].startswith("Also struck") for d in rep["decisions"])
    assert rep["verification"]["result_mismatches"] == []


def test_result_check_reports_what_it_cannot_repair():
    """The CR has text next to a tracked insertion that is neither tracked nor in the target: it cannot be guessed."""
    cr = f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/></w:pPr>{run(DEF2[:6])}{run("brave ")}{ins("big ")}{run(DEF2[6:])}</w:p>'
    paras, rep = merge(cr)
    mm = rep["verification"]["result_mismatches"]
    assert mm and "brave" in mm[0]["cr_wording"], mm
    assert "do not read exactly like" in rep["tool_added"]["statement"]


def test_result_check_is_quiet_when_everything_matches():
    cr = f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/></w:pPr>{ins("M")}{run(DEF1[1:])}</w:p>'
    _, rep = merge(cr)
    assert rep["verification"]["result_mismatches"] == []
    assert not any(d["kind"] == "result check" for d in rep["decisions"])


# ------------------------------------------------------------------- the real CR files
HERE = os.path.dirname(os.path.abspath(__file__))
ATT = os.path.normpath(os.path.join(HERE, "..", "..", ".appbuilder", "attachments"))


def _real():
    target = glob.glob(os.path.join(ATT, "*", "AA.35_v5.0_5_.docx"))
    crs = sorted(glob.glob(os.path.join(ATT, "*", "CR5000*.docx")))
    if not target or not crs:
        return None
    return open(target[0], "rb").read(), [(os.path.basename(f), open(f, "rb").read()) for f in crs]


def _norm(s):
    return re.sub(r"\s+", " ", s).strip()


def test_real_crs_merge_cleanly_and_every_changed_paragraph_is_in_the_draft():
    real = _real()
    if real is None:
        print("   (real CR files not present: skipped)")
        return
    target, crs = real
    out, rep = dm.merge(target, crs, apply=True)
    assert all(r["unapplied"] == [] for r in rep["requests"]), [r["unapplied"] for r in rep["requests"]]
    assert rep["verification"]["not_verbatim"] == [] and not rep["conflicts"]
    draft = etree.fromstring(zipfile.ZipFile(io.BytesIO(out)).read("word/document.xml"))
    finals = {_norm(views(p)[1]) for p in draft.iter(q("p"))}
    dviews = [views(p) for p in draft.iter(q("p"))]
    # 1. every definition a CR changes from "means" to "Means" appears in the draft with the original "m" struck and the
    #    "M" inserted (Word records the pair in either order). The expected number is counted from the CR files.
    expected = 0
    for _, data in crs:
        for p in etree.fromstring(zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml")).iter(q("p")):
            rej, acc = views(p)
            expected += acc.startswith("Means") and (rej.startswith("means") or rej.startswith("eans"))
    got = [p for p in draft.iter(q("p")) if views(p)[1].startswith("Means") and views(p)[0].startswith("means")
           and {k for k, _ in kids(p)[:2]} == {"del", "ins"}]
    assert expected >= 10 and len(got) == expected, (expected, len(got))
    assert not any(re.search(r"mMeans", _norm(views(p)[1])) for p in draft.iter(q("p"))), "final text must never read mMeans"
    assert not any("of a and ISIG" in v[1] for v in dviews), "text inserted then deleted by another reviewer must not appear"
    # 2. each CR paragraph that carries tracked text changes has its final wording in the draft
    for name, data in crs:
        root = etree.fromstring(zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml"))
        paras = list(root.iter(q("p")))
        for p in paras[44:]:  # the cover page is ignored on purpose
            has = any(etree.QName(e.getparent()).localname not in ("rPr", "trPr") for e in p.iter(q("ins"), q("del")))
            rej, acc = views(p)
            if has and len(_norm(acc)) > 3:
                assert _norm(acc) in finals, f"{name}: {_norm(rej)[:50]!r} => {_norm(acc)[:70]!r} is missing from the draft"


def test_real_crs_result_check_finds_no_wording_problems():
    real = _real()
    if real is None:
        print("   (real CR files not present: skipped)")
        return
    target, crs = real
    _, rep = dm.merge(target, crs, apply=False)
    for m in rep["verification"]["result_mismatches"]:
        assert _norm(m["draft"]) == _norm(m["cr_wording"]), f"a wording difference, not just spacing: {m}"
        assert "mMeans" not in m["draft"]


def test_real_crs_report_every_tracked_change():
    real = _real()
    if real is None:
        print("   (real CR files not present: skipped)")
        return
    target, crs = real
    _, rep = dm.merge(target, crs, apply=False)
    for r in rep["requests"]:
        rec = r["reconciliation"]
        assert rec["tracked_elements"] == (rec["front_page_ignored"] + rec["text_changes_in_body"]
                                           + rec["paragraph_or_row_marks"] + rec["formatting_changes_in_body"]), rec
        assert len([n for n in r["notes"] if n.startswith("Formatting change not applied")]) == rec["formatting_changes_in_body"]


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]

if __name__ == "__main__":
    failed = 0
    for t in TESTS:
        try:
            t()
            print("PASS", t.__name__)
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print("FAIL", t.__name__, "->", repr(exc)[:300])
    print(f"{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
