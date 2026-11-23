import asyncio
import csv
import io
import re
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response

from app import ai_judge, docx_merge

router = APIRouter(prefix="/api")
WORK = Path("/tmp/change-merger-ai")
MAX_UPLOAD = 100 * 1024 * 1024


async def _read(f: UploadFile) -> bytes:
    data = await f.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, f"{f.filename} is too large (max 100 MB)")
    return data


def _changes_csv(report: dict) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Author", "CR file", "Type", "Date", "Text", "Paragraph"])
    for r in report["requests"]:
        for c in r["changes"]:
            w.writerow([c["author"], c["cr"], "Insertion" if c["kind"] == "ins" else "Deletion",
                        c["date"], c["text"], c["paragraph"]])
    return buf.getvalue()


def _ai_csv(report: dict) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Kind", "CR file", "CR section", "CR sentence", "Tracked changes", "Options offered", "AI choice", "AI reasoning", "Outcome", "Model"])
    if not report.get("ai_decisions"):
        w.writerow(["", "", "", "", "", "", "", report["ai_use"]["statement"], ""])
    for d in report.get("ai_decisions", []):
        w.writerow([d.get("kind", "paragraph match"), d["cr"], d["cr_section"], d["cr_sentence"],
                    " | ".join(f'{c["kind"]}: {c["text"]}' for c in d["changes"]),
                    " | ".join(f'{o["id"]}: [{o["section"]}] {o["sentence"]}' for o in d["options"]),
                    d["choice"] or "", d["reasoning"], d["outcome"], d["model"]])
    return buf.getvalue()


@router.post("/merge")
async def merge(target: UploadFile = File(...), requests_zip: UploadFile = File(...), apply: bool = Form(True)):
    if not (target.filename or "").lower().endswith(".docx"):
        raise HTTPException(400, "The target document must be a .docx file")
    if not (requests_zip.filename or "").lower().endswith(".zip"):
        raise HTTPException(400, "The change requests must be uploaded as a .zip file")
    tdata, zdata = await _read(target), await _read(requests_zip)
    try:
        crs = docx_merge.read_cr_zip(zdata)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"Could not read the zip: {exc}")
    if not crs:
        raise HTTPException(400, "No .docx change requests found in the zip")
    try:
        merged, report = await asyncio.to_thread(
            docx_merge.merge, tdata, crs, apply, ai_judge.judge if apply else None)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"Could not merge: {exc}")

    if not apply:  # preview: who submitted what, nothing written
        return report

    job = uuid.uuid4().hex
    stem = re.sub(r"[^\w.\- ]", "_", Path(target.filename).stem)
    fname = f"{stem}_merged_draft.docx"
    d = WORK / job
    d.mkdir(parents=True, exist_ok=True)
    (d / fname).write_bytes(merged)
    report["job_id"], report["filename"] = job, fname
    (d / "changes.csv").write_text(_changes_csv(report), encoding="utf-8-sig")
    (d / "ai-decisions.csv").write_text(_ai_csv(report), encoding="utf-8-sig")
    return report


@router.get("/merge/{job_id}/download")
async def download(job_id: str):
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        raise HTTPException(404, "Not found")
    files = list((WORK / job_id).glob("*.docx"))
    if not files:
        raise HTTPException(404, "Draft not found")
    return FileResponse(
        files[0], filename=files[0].name,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )


@router.get("/merge/{job_id}/authors.csv")
async def authors_csv(job_id: str):
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        raise HTTPException(404, "Not found")
    f = WORK / job_id / "changes.csv"
    if not f.exists():
        raise HTTPException(404, "Not found")
    return Response(f.read_bytes(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="change-authors.csv"'})



@router.get("/merge/{job_id}/ai-decisions.csv")
async def ai_decisions_csv(job_id: str):
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        raise HTTPException(404, "Not found")
    f = WORK / job_id / "ai-decisions.csv"
    if not f.exists():
        raise HTTPException(404, "Not found")
    return Response(f.read_bytes(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="ai-decisions.csv"'})


@router.get("/version")
async def version():
    """Which merge engine this server is running, and whether the files on disk have changed since it was loaded."""
    on_disk = docx_merge._source_fingerprint()
    return {
        "engine_version": docx_merge.ENGINE_VERSION,
        "loaded_at": docx_merge.ENGINE_LOADED_AT,
        "on_disk_version": on_disk,
        "stale": on_disk != docx_merge.ENGINE_VERSION,  # true = the server is running older code than the files on disk
    }
