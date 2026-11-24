"""Applying is never blocked by structural errors. Run: python -m tests.test_apply_unblocked  (from ./backend)

A new section whose parent section is missing is still reported as an error and left out of the draft,
but the draft itself is always created with everything else applied.
"""
import asyncio
import inspect
import io
import sys
import tempfile
import zipfile
from pathlib import Path

from lxml import etree

sys.path.insert(0, ".")
from tests.test_merge_regressions import (  # noqa: E402
    ANCHOR, AUTHOR, INS_MARK, TARGET, docx, new_para, para, replacement,
)
from app import docx_merge as dm  # noqa: E402

DEF = 'For the purposes of these definitions, "Control" means the possession by an entity, direct or indirect.'


def heading_para(text):
    return (f'<w:p><w:pPr><w:pStyle w:val="Heading1"/>{INS_MARK}</w:pPr>'
            f'<w:ins w:id="95" w:author="{AUTHOR}" w:date="2025-10-01T00:00:00Z"><w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:ins></w:p>')


# 5.6.2.1 has no parent 5.6 / 5.6.2 anywhere, so it is a structural error; the "Means" edit is valid.
CR = docx(
    para(ANCHOR)
    + heading_para("5.6.2.1 Meeting Documents") + new_para("Body of the orphan section.", style="NormalParagraph")
    + replacement('For the purposes of these definitions, "Control" ', "m", "M", "eans the possession by an entity, direct or indirect.")
)


def texts(out: bytes):
    root = etree.fromstring(zipfile.ZipFile(io.BytesIO(out)).read("word/document.xml"))
    return ["".join(p.itertext()) for p in root.iter(dm.q("p"))]


def test_engine_creates_the_draft_despite_structural_errors():
    out, rep = dm.merge(TARGET, [("CR.docx", CR)], apply=True)
    assert out and zipfile.ZipFile(io.BytesIO(out)).testzip() is None, "a draft must be produced"
    assert rep["section_plan"]["errors"], "the structural error is still reported"
    assert rep["applied_to_draft"] is True
    joined = " ".join(texts(out))
    assert "orphan section" not in joined, "the section with the missing parent stays out of the draft"
    assert "Means" in joined or "eans the possession" in joined, "the rest of the CR is still applied"
    root = etree.fromstring(zipfile.ZipFile(io.BytesIO(out)).read("word/document.xml"))
    assert [("".join(e.itertext())) for e in root.iter(dm.q("del"))] == ["m"]


def test_route_applies_without_any_confirmation():
    from fastapi import UploadFile
    from app import routes_merge as rm

    assert "allow_errors" not in inspect.signature(rm.merge).parameters, "the override flag was removed"
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as z:
        z.writestr("CR50014R04.docx", CR)
    up = lambda name, data: UploadFile(file=io.BytesIO(data), filename=name)
    result = asyncio.run(rm.merge(up("target.docx", TARGET), up("crs.zip", zbuf.getvalue()), apply=True))
    assert result["filename"].endswith("_merged_draft.docx") and "job_id" not in result
    assert result["section_plan"]["errors"], "errors are still visible in the report"
    import base64
    dl = result["downloads"]
    assert zipfile.ZipFile(io.BytesIO(base64.b64decode(dl["draft_base64"]))).testzip() is None, "the draft is returned in the response"
    assert "Author" in dl["changes_csv"] and "No AI used on this occasion" in dl["ai_decisions_csv"]
    assert not hasattr(rm, "WORK"), "nothing is stored on the server"


def test_clean_merge_is_unaffected():
    out, rep = dm.merge(TARGET, [("CR.docx", docx(para(ANCHOR) + new_para("Plain new paragraph.", style="NormalParagraph")))], apply=True)
    assert not rep["section_plan"]["errors"] and "Plain new paragraph." in " ".join(texts(out))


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
