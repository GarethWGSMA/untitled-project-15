"""Tests for copying diagrams from change requests into the draft. Run: python -m tests.test_diagrams  (from ./backend)"""
import io
import sys
import zipfile

from lxml import etree

sys.path.insert(0, ".")
from tests.test_merge_regressions import (  # noqa: E402
    ANCHOR, AUTHOR, INS_MARK, STYLES, TARGET, W, para, q, run, out_paragraphs,
)
from app import docx_merge as dm  # noqa: E402

R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
PIC = "http://schemas.openxmlformats.org/drawingml/2006/picture"
CHART = "http://schemas.openxmlformats.org/drawingml/2006/chart"
PNG1 = b"\x89PNG\r\n\x1a\n" + b"first-image-bytes" * 5
PNG2 = b"\x89PNG\r\n\x1a\n" + b"second-image-bytes" * 5
XLSX = b"PK-fake-workbook-bytes" * 7


def drawing_run(inner_graphic, docpr=1):
    return (f'<w:r><w:drawing><wp:inline xmlns:wp="{WP}" xmlns:a="{A}" xmlns:r="{R}"><wp:extent cx="990000" cy="790000"/>'
            f'<wp:docPr id="{docpr}" name="Diagram {docpr}"/><a:graphic>{inner_graphic}</a:graphic></wp:inline></w:drawing></w:r>')


def picture(rid):
    return (f'<a:graphicData uri="{PIC}"><pic:pic xmlns:pic="{PIC}"><pic:blipFill><a:blip r:embed="{rid}"/></pic:blipFill></pic:pic></a:graphicData>')


def chart(rid):
    return f'<a:graphicData uri="{CHART}"><c:chart xmlns:c="{CHART}" r:id="{rid}"/></a:graphicData>'


def unknown():
    return '<a:graphicData uri="http://example.com/2099/hologram"><x:thing xmlns:x="http://example.com/2099/hologram"/></a:graphicData>'


def cr_docx(body, parts=None, rels=None, content_types=None):
    """A change request with extra parts. rels: [(rid, type, target)]"""
    doc = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="{W}"><w:body>{body}<w:sectPr/></w:body></w:document>'
    rel_xml = "".join(f'<Relationship Id="{i}" Type="{t}" Target="{g}"/>' for i, t, g in (rels or []))
    ct = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="xml" ContentType="application/xml"/><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="png" ContentType="image/png"/>'
          '<Default Extension="xlsx" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"/>'
          '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
          + (content_types or "") + '</Types>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", STYLES)
        z.writestr("word/_rels/document.xml.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + rel_xml + "</Relationships>")
        for path, data in (parts or {}).items():
            z.writestr(path, data)
    return buf.getvalue()


def target_docx():
    """TARGET plus the package parts a real Word file has (rels + content types), with an existing picture id in use."""
    zin = zipfile.ZipFile(io.BytesIO(TARGET))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in zin.namelist():
            z.writestr(n, zin.read(n))
        z.writestr("word/_rels/document.xml.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>')
    return buf.getvalue()


def new_para_with(drawing):
    return (f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/>{INS_MARK}</w:pPr>'
            f'<w:ins w:id="91" w:author="{AUTHOR}" w:date="2025-10-01T00:00:00Z">{drawing}</w:ins></w:p>')


IMG_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
CHART_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/chart"
PKG_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/package"


def merge_with(crs):
    out, rep = dm.merge(target_docx(), crs)
    return zipfile.ZipFile(io.BytesIO(out)), rep


def doc_xml(z):
    return etree.fromstring(z.read("word/document.xml"))


def rels(z):
    root = etree.fromstring(z.read("word/_rels/document.xml.rels"))
    return {r.get("Id"): r for r in root}


def types(z):
    root = etree.fromstring(z.read("[Content_Types].xml"))
    return {c.get("PartName"): c.get("ContentType") for c in root if c.get("PartName")}


def test_picture_is_copied_byte_for_byte_and_relinked():
    cr = cr_docx(para(ANCHOR) + new_para_with(drawing_run(picture("rId5"))),
                 parts={"word/media/image1.png": PNG1}, rels=[("rId5", IMG_REL, "media/image1.png")])
    z, rep = merge_with([("CR.docx", cr)])
    assert z.read("word/media/cr1_image1.png") == PNG1, "image bytes must be copied unchanged"
    rid = next(iter(i for i, r in rels(z).items() if r.get("Target") == "media/cr1_image1.png"))
    assert rid.startswith("rIdCR") and rels(z)[rid].get("Type") == IMG_REL
    blip = doc_xml(z).find(f".//{{{A}}}blip")
    assert blip is not None and blip.get(f"{{{R}}}embed") == rid, "the picture must point at the new relationship"
    assert types(z).get("/word/media/cr1_image1.png") == "image/png", "content type must be registered"
    d = rep["diagrams"][0]
    assert (d["type"], d["recognised"], d["status"], d["review"]) == ("picture", True, "copied", False), d
    ins = blip.getparent()
    while ins is not None and etree.QName(ins).localname != "ins":
        ins = ins.getparent()
    assert ins is not None and ins.get(q("author")) == AUTHOR, "the diagram must be a tracked insertion by the CR author"
    assert rep["verification"]["not_verbatim"] == []


def test_chart_copies_its_embedded_workbook():
    chart_xml = (f'<c:chartSpace xmlns:c="{CHART}" xmlns:r="{R}"><c:externalData r:id="rId1"/></c:chartSpace>').encode()
    chart_rels = (f'<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                  f'<Relationship Id="rId1" Type="{PKG_REL}" Target="../embeddings/Microsoft_Excel_Sheet1.xlsx"/></Relationships>').encode()
    cr = cr_docx(para(ANCHOR) + new_para_with(drawing_run(chart("rId7"))),
                 parts={"word/charts/chart1.xml": chart_xml, "word/charts/_rels/chart1.xml.rels": chart_rels,
                        "word/embeddings/Microsoft_Excel_Sheet1.xlsx": XLSX},
                 rels=[("rId7", CHART_REL, "charts/chart1.xml")],
                 content_types='<Override PartName="/word/charts/chart1.xml" ContentType="application/vnd.openxmlformats-officedocument.drawingml.chart+xml"/>')
    z, rep = merge_with([("CR.docx", cr)])
    assert z.read("word/charts/cr1_chart1.xml") == chart_xml
    assert z.read("word/embeddings/cr1_Microsoft_Excel_Sheet1.xlsx") == XLSX, "the workbook behind the chart must travel with it"
    crel = etree.fromstring(z.read("word/charts/_rels/cr1_chart1.xml.rels"))
    assert crel[0].get("Target") == "../embeddings/cr1_Microsoft_Excel_Sheet1.xlsx", "the chart's own link must be re-pointed"
    t = types(z)
    assert t["/word/charts/cr1_chart1.xml"].endswith("drawingml.chart+xml")
    assert t["/word/embeddings/cr1_Microsoft_Excel_Sheet1.xlsx"].endswith("spreadsheetml.sheet")
    assert rep["diagrams"][0]["type"] == "chart" and rep["diagrams"][0]["status"] == "copied"
    assert len(rep["diagrams"][0]["parts"]) == 2


def test_unrecognised_type_is_flagged_for_review():
    cr = cr_docx(para(ANCHOR) + new_para_with(drawing_run(unknown())))
    z, rep = merge_with([("CR.docx", cr)])
    d = rep["diagrams"][0]
    assert d["recognised"] is False and d["review"] is True and d["status"] == "copied", d
    assert "hologram" in d["type"]
    assert any("needs review" in n for n in rep["requests"][0]["notes"]), rep["requests"][0]["notes"]
    assert doc_xml(z).find(f".//{{{A}}}graphicData[@uri='http://example.com/2099/hologram']") is not None


def test_diagram_with_missing_part_is_not_inserted_and_is_reported():
    cr = cr_docx(para(ANCHOR) + new_para_with(drawing_run(picture("rId9"))), rels=[])
    z, rep = merge_with([("CR.docx", cr)])
    assert rep["diagrams"][0]["status"] == "not copied"
    assert doc_xml(z).find(f".//{{{A}}}blip") is None, "a broken diagram must not be inserted"
    assert any("Diagram not copied" in u for u in rep["requests"][0]["unapplied"])


def test_picture_inserted_inside_an_existing_paragraph():
    drawing = drawing_run(picture("rId5"))
    cr_p = (f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/></w:pPr>{run(ANCHOR[:30])}'
            f'<w:ins w:id="3" w:author="{AUTHOR}" w:date="2025-10-01T00:00:00Z">{drawing}</w:ins>{run(ANCHOR[30:])}</w:p>')
    cr = cr_docx(cr_p, parts={"word/media/image1.png": PNG1}, rels=[("rId5", IMG_REL, "media/image1.png")])
    z, rep = merge_with([("CR.docx", cr)])
    p = next(p for p in out_paragraphs_of(z) if ANCHOR[:30] in "".join(p.itertext()))
    assert p.find(f".//{{{A}}}blip") is not None
    assert "￼" not in "".join(p.itertext()), "the diagram placeholder must never be written as text"
    assert z.read("word/media/cr1_image1.png") == PNG1


def test_same_file_name_in_two_crs_does_not_collide():
    mk = lambda png: cr_docx(para(ANCHOR) + new_para_with(drawing_run(picture("rId5"))),
                             parts={"word/media/image1.png": png}, rels=[("rId5", IMG_REL, "media/image1.png")])
    z, rep = merge_with([("CR1.docx", mk(PNG1)), ("CR2.docx", mk(PNG2))])
    assert z.read("word/media/cr1_image1.png") == PNG1 and z.read("word/media/cr2_image1.png") == PNG2
    ids = [d.get("id") for d in doc_xml(z).iter(f"{{{WP}}}docPr")]
    assert len(ids) == len(set(ids)) == 2, ids  # both CRs used drawing id 1: ids must be unique in the draft


def out_paragraphs_of(z):
    return list(doc_xml(z).iter(q("p")))


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]

if __name__ == "__main__":
    failed = 0
    for t in TESTS:
        try:
            t()
            print("PASS", t.__name__)
        except Exception as exc:  # noqa: BLE001
            failed += 1
            import traceback
            print("FAIL", t.__name__, "->", repr(exc)[:300])
    print(f"{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
