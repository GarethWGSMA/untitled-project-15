"""New clauses / sections must look like the target. Run: python -m tests.test_formatting  (from ./backend)"""
import io
import sys
import zipfile

from lxml import etree

sys.path.insert(0, ".")
from tests.test_merge_regressions import AUTHOR, INS_MARK, W, docx, q, run  # noqa: E402
from app import docx_merge as dm  # noqa: E402

# Target look: headings are bold and large; body text is plain 11pt.
STYLES = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{W}">
  <w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
  <w:style w:type="paragraph" w:styleId="NormalParagraph"><w:name w:val="Normal Paragraph"/><w:basedOn w:val="Normal"/><w:rPr><w:sz w:val="22"/></w:rPr></w:style>
  <w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:rPr><w:b/><w:sz w:val="32"/></w:rPr></w:style>
  <w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Heading1"/><w:pPr><w:outlineLvl w:val="1"/></w:pPr><w:rPr><w:sz w:val="28"/></w:rPr></w:style>
  <w:style w:type="paragraph" w:styleId="Heading3"><w:name w:val="heading 3"/><w:basedOn w:val="Heading2"/><w:pPr><w:outlineLvl w:val="2"/></w:pPr><w:rPr><w:sz w:val="26"/></w:rPr></w:style>
</w:styles>"""


def p_(text, style="NormalParagraph"):
    return f'<w:p><w:pPr><w:pStyle w:val="{style}"/></w:pPr>{run(text)}</w:p>'


def dsp(text, style="NormalParagraph", rpr=""):
    """A CR paragraph that is a tracked insertion, optionally with direct run formatting carried from the CR."""
    return (f'<w:p><w:pPr><w:pStyle w:val="{style}"/>{INS_MARK}</w:pPr><w:ins w:id="91" w:author="{AUTHOR}" w:date="2025-10-01T00:00:00Z">'
            f'<w:r><w:rPr>{rpr}</w:rPr><w:t xml:space="preserve">{text}</w:t></w:r></w:ins></w:p>')


BOLD_BIG = '<w:b/><w:bCs/><w:sz w:val="32"/><w:szCs w:val="32"/>'
T81 = "8.1.3\tEach Company Group participating in an ISIG shall have one vote."
TARGET = docx(p_("ISIG", "Heading1") + p_("Principles", "Heading2") + p_("8.1.1\tAll material decisions shall be documented.")
              + p_("8.1.2\tIn each case requiring a decision the ISIG shall act.") + p_(T81) + p_("Next paragraph of the target."), styles=STYLES)


def merge(cr_body):
    cr = docx(p_("Principles", "Heading2") + p_(T81) + cr_body + p_("Next paragraph of the target."), styles=STYLES)
    out, rep = dm.merge(TARGET, [("CR.docx", cr)])
    root = etree.fromstring(zipfile.ZipFile(io.BytesIO(out)).read("word/document.xml"))
    return list(root.iter(q("p"))), rep


def find(paras, needle):
    return next(p for p in paras if needle in "".join(p.itertext()))


def style(p):
    return p.find(f"{q('pPr')}/{q('pStyle')}").get(q("val"))


def direct(p, *tags):
    return [t for t in tags if p.find(f".//{q('r')}/{q('rPr')}/{q(t)}") is not None]


def test_short_numbered_clauses_are_body_text_not_headings():
    """8.1.4 to 8.1.6 are clauses (number typed in the text, as 8.1.1 to 8.1.3 are): they must not become headings."""
    cr_body = "".join(dsp(f"8.1.{n}\tShort clause number {n}", rpr=BOLD_BIG) for n in (4, 5, 6))
    paras, rep = merge(cr_body)
    neighbour = find(paras, "8.1.3\t")
    for n in (4, 5, 6):
        p = find(paras, f"Short clause number {n}")
        assert style(p) == style(neighbour) == "NormalParagraph", style(p)
        assert direct(p, "b", "bCs", "sz", "szCs") == [], "CR bold / size overrides must not be carried onto new clauses"
        ins = p.find(q("ins"))
        assert dm._ins_text(ins) == "8.1.%d\tShort clause number %d" % (n, n), dm._ins_text(ins)  # number, tab and text exact
    assert not rep["section_plan"]["sections"], "clauses are not sections, so no section plan / structural errors"
    assert rep["verification"]["not_verbatim"] == []


def test_clause_with_a_space_after_its_number_is_still_a_clause_when_the_target_types_numbers():
    paras, _ = merge(dsp("8.1.4 Short clause with a space", rpr=BOLD_BIG))
    assert style(find(paras, "Short clause with a space")) == "NormalParagraph"


def test_clauses_the_cr_styled_as_headings_still_match_the_targets_clauses():
    """The CR gave 8.1.4 to 8.1.6 a heading style (bold, large). The target writes such clauses as plain body text."""
    cr_body = "".join(dsp(f"8.1.{n}\tShort clause number {n}", style="Heading3", rpr=BOLD_BIG) for n in (4, 5, 6))
    paras, rep = merge(cr_body)
    for n in (4, 5, 6):
        p = find(paras, f"Short clause number {n}")
        assert style(p) == "NormalParagraph", style(p)
        assert direct(p, "b", "bCs", "sz", "szCs") == []
    assert not rep["section_plan"]["errors"]


def test_new_body_text_drops_cr_bold_and_size():
    paras, _ = merge(dsp("A plain new body paragraph.", rpr=BOLD_BIG))
    p = find(paras, "A plain new body paragraph.")
    assert style(p) == "NormalParagraph" and direct(p, "b", "bCs", "sz", "szCs") == []


def test_real_headings_keep_the_targets_heading_look():
    """A genuine new section heading (numbered, no clauses around it) still gets the target's heading style."""
    cr = docx(p_("ISIG", "Heading1") + dsp("1.2 A genuinely new heading") + dsp("Body under the heading.") , styles=STYLES)
    out, rep = dm.merge(TARGET, [("CR.docx", cr)])
    root = etree.fromstring(zipfile.ZipFile(io.BytesIO(out)).read("word/document.xml"))
    p = find(list(root.iter(q("p"))), "A genuinely new heading")
    assert style(p).startswith("Heading"), style(p)
    assert direct(p, "b", "sz") == [], "the look comes from the heading style, not from direct formatting"


ARIAL = '<w:rFonts w:ascii="Arial" w:hAnsi="Arial"/><w:sz w:val="40"/>'
CAL = '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri"/><w:sz w:val="22"/>'


def _fmt_merge(target_run_rpr, cr_ins_rpr):
    """Edit inside an existing sentence: the CR's inserted word carries its own font/size."""
    t_p = (f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/></w:pPr><w:r><w:rPr>{target_run_rpr}</w:rPr>'
           f'<w:t xml:space="preserve">Members shall vote by majority.</w:t></w:r></w:p>')
    cr_p = (f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/></w:pPr><w:r><w:t xml:space="preserve">Members shall vote by </w:t></w:r>'
            f'<w:ins w:id="7" w:author="{AUTHOR}" w:date="2025-10-01T00:00:00Z"><w:r><w:rPr>{cr_ins_rpr}</w:rPr><w:t xml:space="preserve">simple </w:t></w:r></w:ins>'
            f'<w:r><w:t>majority.</w:t></w:r></w:p>')
    out, rep = dm.merge(docx(t_p, styles=STYLES), [("CR.docx", docx(cr_p, styles=STYLES))])
    root = etree.fromstring(zipfile.ZipFile(io.BytesIO(out)).read("word/document.xml"))
    return root, rep


def test_inserted_word_takes_the_targets_font_and_size_not_the_crs():
    root, rep = _fmt_merge(CAL, ARIAL)
    ins = [r for i in root.iter(q("ins")) for r in i.iter(q("r"))]
    assert ins, "the insertion should be in the draft"
    for r in ins:
        assert dm._run_look(r) == ("Calibri", "22"), dm._run_look(r)
    assert rep["format_check"]["checked_runs"] >= 1 and rep["format_check"]["off_target"] == []


def test_format_check_flags_a_run_with_a_font_the_target_never_uses():
    root, _ = _fmt_merge(CAL, CAL)
    looks = dm.target_looks(root)
    bad = etree.fromstring(f'<w:ins xmlns:w="{W}" w:id="999" w:author="X"><w:r><w:rPr><w:rFonts w:ascii="Arial"/><w:sz w:val="40"/></w:rPr><w:t>oops</w:t></w:r></w:ins>')
    root.find(q("body")).append(bad)
    res = dm.check_inserted_formatting(root, set(), looks)
    assert [o["font"] for o in res["off_target"]] == ["Arial"] and res["off_target"][0]["size"] == "20 pt"



def _with_numbering(data: bytes, numbering_xml: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as zin, zipfile.ZipFile(buf, "w") as zout:
        for i in zin.infolist():
            zout.writestr(i, zin.read(i.filename))
        zout.writestr("word/numbering.xml", numbering_xml)
    return buf.getvalue()


def test_cr_roman_list_keeps_its_labels_and_indent_instead_of_the_target_styles():
    """A CR list numbered (i), (ii) with its own indent must not turn into the target style's digits and big indent (7.3.7)."""
    ns = f'xmlns:w="{W}"'
    t_num = (f'<?xml version="1.0"?><w:numbering {ns}><w:abstractNum w:abstractNumId="1"><w:lvl w:ilvl="0"><w:numFmt w:val="decimal"/>'
             '<w:lvlText w:val="%1."/></w:lvl></w:abstractNum><w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num></w:numbering>')
    c_num = (f'<?xml version="1.0"?><w:numbering {ns}><w:abstractNum w:abstractNumId="5"><w:lvl w:ilvl="0"><w:numFmt w:val="lowerRoman"/>'
             '<w:lvlText w:val="(%1)"/><w:pPr><w:ind w:left="1440" w:hanging="720"/></w:pPr></w:lvl></w:abstractNum>'
             '<w:num w:numId="4"><w:abstractNumId w:val="5"/></w:num></w:numbering>')
    styles = STYLES.replace("</w:styles>", '<w:style w:type="paragraph" w:styleId="ListParagraph"><w:name w:val="List Paragraph"/><w:basedOn w:val="Normal"/>'
                            '<w:pPr><w:numPr><w:numId w:val="2"/></w:numPr><w:ind w:left="4046"/></w:pPr></w:style></w:styles>')
    target = _with_numbering(docx(p_("ISIG", "Heading1") + p_("8.1.1\tFirst clause.") + p_("Next paragraph of the target."), styles=styles), t_num)

    def item(text, n):
        return (f'<w:p><w:pPr><w:pStyle w:val="ListParagraph"/><w:numPr><w:ilvl w:val="0"/><w:numId w:val="4"/></w:numPr>{INS_MARK}</w:pPr>'
                f'<w:ins w:id="{n}" w:author="{AUTHOR}" w:date="2025-10-01T00:00:00Z">{run(text)}</w:ins></w:p>')
    cr = _with_numbering(docx(p_("ISIG", "Heading1") + p_("8.1.1\tFirst clause.") + item("Alpha item.", 91) + item("Beta item.", 92)
                              + p_("Next paragraph of the target."), styles=styles), c_num)
    out, rep = dm.merge(target, [("CR.docx", cr)])
    z = zipfile.ZipFile(io.BytesIO(out))
    root = etree.fromstring(z.read("word/document.xml"))
    paras = list(root.iter(q("p")))
    a, b = find(paras, "Alpha item."), find(paras, "Beta item.")
    nid = lambda p: p.find(f"{q('pPr')}/{q('numPr')}/{q('numId')}").get(q("val"))
    assert nid(a) == nid(b) and nid(a) not in ("0", "2"), "both items join one new list, not the target style's list"
    ind = a.find(f"{q('pPr')}/{q('ind')}")
    assert ind.get(q("left")) == "1440" and ind.get(q("hanging")) == "720", "the CR's indent, not the style's 4046"
    num = etree.fromstring(z.read("word/numbering.xml"))
    n = next(x for x in num.iter(q("num")) if x.get(q("numId")) == nid(a))
    aid = n.find(q("abstractNumId")).get(q("val"))
    absn = next(x for x in num.iter(q("abstractNum")) if x.get(q("abstractNumId")) == aid)
    assert absn.find(f".//{q('numFmt')}").get(q("val")) == "lowerRoman" and absn.find(f".//{q('lvlText')}").get(q("val")) == "(%1)"
    kinds = [c.tag.split("}")[1] for c in num]
    assert kinds.index("num") > max(i for i, k in enumerate(kinds) if k == "abstractNum"), "abstractNum elements stay before num elements"
    assert not any(e.tag == q("jc") for e in a.iter()), "no alignment is forced"


def test_draft_package_is_clean_no_lock_files_unique_parts_valid_xml_unique_revision_ids():
    """The draft must be a plain, well-formed package: no ~$ owner/lock files, no duplicate parts, valid XML, unique revision ids."""
    cr_body = "".join(dsp(f"8.1.{n}\tShort clause number {n}") for n in (4, 5))
    cr = docx(p_("Principles", "Heading2") + p_(T81) + cr_body + p_("Next paragraph of the target."), styles=STYLES)
    out, _ = dm.merge(TARGET, [("CR.docx", cr)])
    z = zipfile.ZipFile(io.BytesIO(out))
    names = z.namelist()
    assert z.testzip() is None and len(names) == len(set(names)), "no corrupt or duplicate parts"
    assert not [n for n in names if "~$" in n or n.lower().endswith((".lock", ".lck")) or "owner" in n.lower()], "no lock/owner files"
    for n in names:
        if n.endswith((".xml", ".rels")):
            etree.fromstring(z.read(n))
    root = etree.fromstring(z.read("word/document.xml"))
    ids = [e.get(q("id")) for e in root.iter(q("ins"), q("del"))]
    assert len(ids) == len(set(ids)), "revision ids are unique"


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]

if __name__ == "__main__":
    failed = 0
    for t in TESTS:
        try:
            t()
            print("PASS", t.__name__)
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print("FAIL", t.__name__, "->", repr(exc)[:260])
    print(f"{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
