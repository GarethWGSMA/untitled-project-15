"""Regression tests for the merge engine. Run:  python -m tests.test_merge_regressions  (from ./backend)

They build tiny target / change-request documents in memory, so they need no real files.
"""
import io
import sys
import zipfile

from lxml import etree

sys.path.insert(0, ".")
from app import docx_merge as dm  # noqa: E402

W = dm.W
q = dm.q
AUTHOR = "Alice"

STYLES = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{W}">
  <w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
  <w:style w:type="paragraph" w:styleId="NormalParagraph"><w:name w:val="Normal Paragraph"/><w:basedOn w:val="Normal"/></w:style>
  <w:style w:type="paragraph" w:styleId="ListParagraphRomans"><w:name w:val="List Romans"/><w:basedOn w:val="NormalParagraph"/>
    <w:pPr><w:numPr><w:ilvl w:val="2"/><w:numId w:val="39"/></w:numPr></w:pPr></w:style>
  <w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:pPr><w:outlineLvl w:val="0"/></w:pPr></w:style>
</w:styles>"""


def docx(body: str, styles: str = STYLES) -> bytes:
    doc = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="{W}"><w:body>{body}<w:sectPr/></w:body></w:document>'
    ct = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="xml" ContentType="application/xml"/><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
    return buf.getvalue()


def run(t, tag="t"):
    return f'<w:r><w:{tag} xml:space="preserve">{t}</w:{tag}></w:r>'


def para(text, style="NormalParagraph", extra=""):
    return f'<w:p><w:pPr><w:pStyle w:val="{style}"/>{extra}</w:pPr>{run(text)}</w:p>'


INS_MARK = f'<w:rPr><w:ins w:id="90" w:author="{AUTHOR}" w:date="2025-10-01T00:00:00Z"/></w:rPr>'


def new_para(text, style="ListParagraphRomans", numpr=""):
    return (f'<w:p><w:pPr><w:pStyle w:val="{style}"/>{numpr}{INS_MARK}</w:pPr>'
            f'<w:ins w:id="91" w:author="{AUTHOR}" w:date="2025-10-01T00:00:00Z">{run(text)}</w:ins></w:p>')


def replacement(pre, old, new, post):
    return (f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/></w:pPr>{run(pre)}'
            f'<w:del w:id="1" w:author="{AUTHOR}" w:date="2025-10-01T00:00:00Z">{run(old, "delText")}</w:del>'
            f'<w:ins w:id="2" w:author="{AUTHOR}" w:date="2025-10-01T00:00:00Z">{run(new)}</w:ins>{run(post)}</w:p>')


ANCHOR = "This is the paragraph that exists in both the target and the change request document."
DEF = 'For the purposes of these definitions, "Control" means the possession by an entity, direct or indirect.'
LIST_ANCHOR = "A list item that exists in both the target and the change request document."
TARGET = docx(para("Introduction").replace("NormalParagraph", "Heading1") + para(ANCHOR)
              + para(LIST_ANCHOR, style="ListParagraphRomans") + para(DEF))


def out_paragraphs(out: bytes):
    root = etree.fromstring(zipfile.ZipFile(io.BytesIO(out)).read("word/document.xml"))
    return list(root.iter(q("p")))


def seq(p, kinds=("r", "ins", "del")):
    return [(etree.QName(c).localname, "".join(c.itertext())) for c in p if etree.QName(c).localname in kinds]


# --------------------------------------------------------------------- numbering
def _find(out, needle):
    return next(p for p in out_paragraphs(out) if needle in "".join(p.itertext()))


def _numid(p):
    n = p.find(f"{q('pPr')}/{q('numPr')}/{q('numId')}")
    return None if n is None else n.get(q("val"))


def test_no_invented_list_labels_from_the_anchor_style():
    """The CR style is unknown to the target, so the tool borrows the style of the paragraph before it.
    That style is an auto-numbered list ((i), (ii)...), which put labels on paragraphs the CR never numbered."""
    cr = docx(para(LIST_ANCHOR, style="ListParagraphRomans") + new_para("First item", style="BodyText") + new_para("Second item", style="BodyText"))
    out, rep = dm.merge(TARGET, [("CR.docx", cr)])
    for needle in ("First item", "Second item"):
        p = _find(out, needle)
        assert p.find(f"{q('pPr')}/{q('pStyle')}").get(q("val")) == "ListParagraphRomans"  # borrowed style
        assert _numid(p) == "0", "list numbering was not switched off"
    assert any(f["kind"] == "numbering" for f in rep["tool_added"]["other"]), "the switch-off should be reported"
    assert rep["verification"]["not_verbatim"] == []


def test_cr_that_turns_numbering_off_stays_off():
    cr = docx(para(LIST_ANCHOR, style="ListParagraphRomans")
              + new_para("Unnumbered item", numpr='<w:numPr><w:ilvl w:val="0"/><w:numId w:val="0"/></w:numPr>'))
    out, _ = dm.merge(TARGET, [("CR.docx", cr)])
    assert _numid(_find(out, "Unnumbered item")) == "0"


def test_numbering_kept_when_cr_paragraph_is_numbered():
    """The CR paragraph is itself in the numbered list style, so the label is the CR's own: left alone."""
    cr = docx(para(LIST_ANCHOR, style="ListParagraphRomans") + new_para("Numbered item"))
    out, _ = dm.merge(TARGET, [("CR.docx", cr)])
    assert _numid(_find(out, "Numbered item")) is None


def test_no_numbering_added_on_plain_styles():
    cr = docx(para(ANCHOR) + new_para("Plain item", style="NormalParagraph"))
    out, _ = dm.merge(TARGET, [("CR.docx", cr)])
    assert _numid(_find(out, "Plain item")) is None


# ------------------------------------------------------------------ case change
def _case_change(pre):
    cr = docx(replacement(pre, "m", "M", "eans the possession by an entity, direct or indirect."))
    out, rep = dm.merge(TARGET, [("CR.docx", cr)])
    p = next(p for p in out_paragraphs(out) if "possession" in "".join(p.itertext()))
    return p, rep


def test_case_change_strikes_original_letter():
    p, rep = _case_change('For the purposes of these definitions, "Control" ')
    kinds = [(k, t) for k, t in seq(p) if k in ("ins", "del")]
    assert kinds == [("del", "m"), ("ins", "M")], kinds
    assert rep["requests"][0]["unapplied"] == []
    assert rep["verification"]["not_verbatim"] == []


def test_case_change_when_cr_text_differs_slightly_before_the_edit():
    """CR is missing the space the target has before 'means': the deletion used to be dropped, leaving 'mMeans'."""
    p, rep = _case_change('For the purposes of these definitions, "Control"')
    kinds = [(k, t) for k, t in seq(p) if k in ("ins", "del")]
    assert kinds == [("del", "m"), ("ins", "M")], kinds
    original = "".join(t for k, t in seq(p) if k in ("r", "del"))
    final = "".join(t for k, t in seq(p) if k in ("r", "ins"))
    assert "means the possession" in original and "Means the possession" in final, (original, final)


def test_replacement_is_all_or_nothing():
    """If the deleted text cannot be found in the target, the inserted half must not be applied either."""
    cr = docx(replacement('For the purposes of these definitions, "Control" ', "Q", "M", "eans the possession by an entity, direct or indirect."))
    out, rep = dm.merge(TARGET, [("CR.docx", cr)])
    p = next(p for p in out_paragraphs(out) if "possession" in "".join(p.itertext()))
    assert [k for k, _ in seq(p) if k in ("ins", "del")] == [], seq(p)
    assert rep["requests"][0]["unapplied"], "the skipped replacement must be reported"


def test_overlapping_replacements_from_two_crs_do_not_half_apply():
    a = docx(replacement('For the purposes of these definitions, "Control" ', "means", "Means", " the possession by an entity, direct or indirect."))
    b = docx(replacement('For the purposes of these definitions, "Control" ', "m", "M", "eans the possession by an entity, direct or indirect."))
    out, rep = dm.merge(TARGET, [("CR1.docx", a), ("CR2.docx", b)])
    p = next(p for p in out_paragraphs(out) if "possession" in "".join(p.itertext()))
    changes = [(k, t) for k, t in seq(p) if k in ("ins", "del")]
    assert changes == [("del", "means"), ("ins", "Means")], changes  # the earlier file wins as a whole
    assert any(c["type"] == "overlap" for c in rep["conflicts"])


# ------------------------------------------------- formatting, split paragraphs, phantom items
ISAG = "an ISAG is a body that decides on the approval of specifications."
ISAG_DEF = "An ISAG is the committee responsible for approving industry specifications."
BOLD_RUN = '<w:r><w:rPr><w:b/><w:bCs/></w:rPr><w:t xml:space="preserve">The ISAG</w:t></w:r>'
TARGET2 = docx(
    para("Introduction").replace("NormalParagraph", "Heading1") + para(ANCHOR) + para(ISAG) + para(ISAG_DEF)
    + f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/></w:pPr>{BOLD_RUN}{run(" is a body.")}</w:p>'
)


def _tracked(p):
    return [(k, t) for k, t in seq(p) if k in ("ins", "del")]


def test_inserted_text_is_not_bold_when_the_cr_is_not_bold():
    """The word before the insertion is bold in the target; the inserted word is plain in the CR."""
    cr_p = (f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/></w:pPr>{BOLD_RUN}'
            f'<w:ins w:id="5" w:author="{AUTHOR}" w:date="2025-10-01T00:00:00Z">{run(" new")}</w:ins>{run(" is a body.")}</w:p>')
    out, rep = dm.merge(TARGET2, [("CR.docx", docx(para(ANCHOR) + cr_p))])
    p = _find(out, "is a body.")
    ins = p.find(q("ins"))
    assert ins is not None and "".join(ins.itertext()) == " new"
    assert ins.find(f".//{q('b')}") is None and ins.find(f".//{q('bCs')}") is None, "bold leaked onto text the CR does not bold"


def test_bold_in_the_cr_is_kept():
    bold_ins = (f'<w:ins w:id="5" w:author="{AUTHOR}"><w:r><w:rPr><w:b/></w:rPr><w:t xml:space="preserve"> NEW</w:t></w:r></w:ins>')
    cr_p = f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/></w:pPr>{BOLD_RUN}{bold_ins}{run(" is a body.")}</w:p>'
    out, _ = dm.merge(TARGET2, [("CR.docx", docx(para(ANCHOR) + cr_p))])
    ins = _find(out, "is a body.").find(q("ins"))
    assert ins.find(f".//{q('b')}") is not None, "bold the CR really has must be kept"


def test_split_paragraph_keeps_its_tracked_edits():
    """Paragraph mark is tracked as inserted (Word split it) but the text exists in the target:
    the deletion of 'an' and insertion of 'An' inside it must still be applied (they were silently dropped)."""
    cr_p = (f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/>{INS_MARK}</w:pPr>'
            f'<w:del w:id="1" w:author="{AUTHOR}" w:date="2025-10-01T00:00:00Z">{run("an", "delText")}</w:del>'
            f'<w:ins w:id="2" w:author="{AUTHOR}" w:date="2025-10-01T00:00:00Z">{run("An")}</w:ins>{run(ISAG[2:])}</w:p>')
    out, rep = dm.merge(TARGET2, [("CR.docx", docx(para(ANCHOR) + cr_p))])
    paras = [p for p in out_paragraphs(out) if ISAG[3:30] in "".join(p.itertext())]
    assert len(paras) == 1, "a split paragraph must not be duplicated as new text"
    assert _tracked(paras[0]) == [("del", "an"), ("ins", "An")], _tracked(paras[0])
    original = "".join(t for k, t in seq(paras[0]) if k in ("r", "del"))
    assert original == ISAG, original


def test_changed_paragraph_is_never_turned_into_a_phantom_new_item():
    """A changed paragraph that cannot be matched but resembles an existing one is an edit, not new text."""
    import difflib
    orig = "An ISAG denotes the committee in charge of approval of specifications."
    ratio = difflib.SequenceMatcher(None, orig, ISAG_DEF).ratio()
    assert 0.5 < ratio < 0.8, ratio  # similar enough to be the same paragraph, too different to match safely
    changed = (f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/></w:pPr>{run(orig[:3])}'
               f'<w:del w:id="1" w:author="{AUTHOR}">{run("ISAG", "delText")}</w:del>{run(orig[7:])}</w:p>')
    cr = docx(para(ANCHOR) + new_para("A genuinely new paragraph.", style="NormalParagraph") + changed)
    out, rep = dm.merge(TARGET2, [("CR.docx", cr)])
    texts = ["".join(p.itertext()) for p in out_paragraphs(out)]
    assert not any(t.startswith("An  denotes") or "denotes the committee" in t for t in texts), "a phantom item was created"
    assert rep["requests"][0]["unapplied"], "the unmatched edit must be reported, not hidden"
    assert any(d["decision"].startswith("Not applied") for d in rep["decisions"])


def test_unsourced_text_is_blocked_from_the_draft():
    root = etree.fromstring(
        f'<w:document xmlns:w="{W}"><w:body><w:p><w:pPr><w:rPr><w:ins w:id="1" w:author="X"/></w:rPr></w:pPr>'
        f'<w:ins w:id="2" w:author="X"><w:r><w:t>Invented sentence</w:t></w:r></w:ins>'
        f'<w:ins w:id="3" w:author="X"><w:r><w:t>Real text</w:t></w:r></w:ins></w:p></w:body></w:document>')
    v = dm.verify_draft(root, set(), {"CR.docx": "Some Real text here"}, "target", block=True)
    assert [b["text"] for b in v["not_verbatim"]] == ["Invented sentence"]
    assert v["blocked"] == 1
    left = "".join(t.text for t in root.iter(q("t")))
    assert left == "Real text", left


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
