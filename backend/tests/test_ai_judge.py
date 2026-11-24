"""AI judge hook: closed options, validated answers, recorded decisions. Run: python -m tests.test_ai_judge (from ./backend)"""
import sys

sys.path.insert(0, ".")
from app import docx_merge as dm  # noqa: E402
from tests.test_merge_regressions import AUTHOR, docx, para, run  # noqa: E402

TARGET = docx(para("The operator shall report every incident to the committee within thirty days of discovery.")
              + para("Meetings are held twice a year."))
EDIT = (f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/></w:pPr>{run("Operators are obliged to notify the committee of incidents within ")}'
        f'<w:ins w:id="5" w:author="{AUTHOR}" w:date="2025-10-01T00:00:00Z">{run("ten ")}</w:ins>{run("days.")}</w:p>')
CR = docx(EDIT)


def _run(judge):
    return dm.merge(TARGET, [("CR1.docx", CR)], True, judge)[1]


def test_no_judge_means_no_ai_records():
    rep = _run(None)
    assert rep["ai_decisions"] == [] and rep["totals"]["applied"] == 0


def test_invalid_choice_is_rejected_and_recorded():
    rep = _run(lambda case: {"choice": "Z", "reasoning": "x", "model": "m"})
    assert len(rep["ai_decisions"]) == 1 and rep["totals"]["applied"] == 0
    d = rep["ai_decisions"][0]
    assert d["choice"] is None and d["outcome"].startswith("Rejected")


def test_valid_choice_is_recorded_with_inputs():
    seen = []

    def j(case):
        seen.append(case)
        return {"choice": "A", "reasoning": "same clause", "model": "m"}
    rep = _run(j)
    assert len(seen) == 1 and rep["totals"]["applied"] == 2
    d = rep["ai_decisions"][0]
    assert d["cr_sentence"] and d["options"][-1]["id"] == "NONE" and d["reasoning"] == "same clause"
    assert {"id", "section", "sentence"} <= set(d["options"][0])


def test_judge_error_keeps_rules_result():
    rep = _run(lambda case: {"error": "down"})
    assert "unavailable" in rep["ai_decisions"][0]["outcome"] and rep["totals"]["applied"] == 0


# ---- diagrams: the AI only picks a target section; diagrams.py still copies the parts -------------
from tests.test_diagrams import IMG_REL, cr_docx, drawing_run, new_para_with, picture, target_docx, PNG1  # noqa: E402
import io  # noqa: E402
import zipfile  # noqa: E402

D_CR = cr_docx(new_para_with(drawing_run(picture("rId5")) + run("Figure 1: Introduction overview")),
               parts={"word/media/image1.png": PNG1}, rels=[("rId5", IMG_REL, "media/image1.png")])


def _dmerge(judge):
    out, rep = dm.merge(target_docx(), [("CR.docx", D_CR)], True, judge)
    return zipfile.ZipFile(io.BytesIO(out)), rep


def test_unplaceable_diagram_without_judge_is_reported_not_placed():
    z, rep = _dmerge(None)
    assert "word/media/cr1_image1.png" not in z.namelist() and rep["ai_decisions"] == []


def test_judge_places_diagram_and_diagrams_py_copies_it_byte_for_byte():
    seen = []

    def j(case):
        seen.append(case)
        return {"choice": "A", "reasoning": "fits the Introduction", "model": "m"}
    z, rep = _dmerge(j)
    assert seen and seen[0]["kind"] == "diagram_placement"
    assert all(set(o) <= {"id", "section", "sentence"} for o in seen[0]["options"])
    rec = rep["ai_decisions"][0]
    assert rec["kind"] == "diagram placement" and rec["outcome"].startswith("Accepted")
    assert z.read("word/media/cr1_image1.png") == PNG1


def test_invalid_diagram_choice_is_rejected_and_nothing_is_copied():
    z, rep = _dmerge(lambda case: {"choice": "Q", "reasoning": "x", "model": "m"})
    assert rep["ai_decisions"][0]["outcome"].startswith("Rejected")
    assert "word/media/cr1_image1.png" not in z.namelist()


def test_ai_use_statement_when_no_ai_was_used():
    from app import routes_merge
    rep = _run(None)
    assert rep["ai_use"] == {"used": False, "count": 0, "forced": False, "statement": "No AI used on this occasion"}
    assert "No AI used on this occasion" in routes_merge._ai_csv(rep)


def test_ai_use_statement_and_csv_when_ai_was_used():
    from app import routes_merge
    rep = _run(lambda case: {"choice": "A", "reasoning": "same clause", "model": "GPT-4.1"})
    assert rep["ai_use"]["used"] and rep["ai_use"]["count"] == 1 and "No AI used" not in rep["ai_use"]["statement"]
    csv_text = routes_merge._ai_csv(rep)
    assert "same clause" in csv_text and "No AI used on this occasion" not in csv_text


# ---- the wire format, verified against the live UT service ---------------------------------------
class _Resp:
    def __init__(self, status, body):
        self.status_code, self._b = status, body

    def json(self):
        return self._b


def _reply(text):
    # Real shape from POST {UNDERSTAND_API_URL}/api/v3/chat, including UT's "reponses"/"reponse" spelling.
    return {"reponses": [{"doc_id": "d", "model": "GPT-4.1", "reponse": text, "source_documents": []}], "session_id": "s"}


def _call(resp, case=None):
    import os
    from app import ai_judge as aj
    os.environ["UNDERSTAND_API_URL"], os.environ["UT_API_KEY"] = "https://example.test", "k"
    sent = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        sent.update(url=url, headers=headers, body=json)
        return resp
    real, aj.httpx.post = aj.httpx.post, fake_post
    try:
        res = aj.judge(case or {"kind": "paragraph", "cr": "C", "cr_section": "", "cr_sentence": "s", "changes": [],
                                "options": [{"id": "A", "section": "S", "sentence": "t"}]})
    finally:
        aj.httpx.post = real
    return res, sent


def test_request_matches_the_ut_chat_contract():
    res, sent = _call(_Resp(200, _reply('{"choice": "A", "reasoning": "same clause"}')))
    assert sent["url"] == "https://example.test/api/v3/chat"
    assert sent["headers"]["Authorization"] == "Bearer k"
    assert sent["body"]["selected_models"] == ["GPT-4.1"] and "secret" not in sent["body"]
    assert sent["body"]["enable_web_search"] is False and "A | NONE" in sent["body"]["prompt"]
    assert {k: res[k] for k in ("choice", "reasoning", "model")} == {"choice": "A", "reasoning": "same clause", "model": "GPT-4.1"} and "same clause" in res["raw"]


def test_reply_wrapped_in_text_or_markdown_still_parses():
    res, _ = _call(_Resp(200, _reply('Sure:\n```json\n{"choice": "NONE", "reasoning": "unclear"}\n```')))
    assert res["choice"] == "NONE"


def test_http_error_and_garbage_reply_never_raise():
    assert "error" in _call(_Resp(500, {}))[0]
    assert _call(_Resp(200, _reply("no json here")))[0]["choice"] == ""


# ---- forced test mode: ask the AI about edits the rules already matched, record, never apply -----
def test_force_ai_asks_about_matched_edits_records_raw_reply_and_changes_nothing():
    target = docx(para("The operator shall report every incident to the committee within thirty days of discovery.")
                  + para("Meetings are held twice a year."))
    cr = docx(f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/></w:pPr>{run("The operator shall report every incident to the committee within ")}'
              f'<w:ins w:id="5" w:author="{AUTHOR}" w:date="2025-10-01T00:00:00Z">{run("ten ")}</w:ins>{run("days of discovery.")}</w:p>')
    calls = []

    def j(case):
        calls.append(case)
        return {"choice": "A", "reasoning": "same clause", "model": "m", "raw": '{"choice": "A"}'}
    plain_out, plain = dm.merge(target, [("CR.docx", cr)], True, j)
    forced_out, forced = dm.merge(target, [("CR.docx", cr)], True, j, True)
    assert plain["ai_decisions"] == [] and len(calls) == 1 and forced["ai_use"]["forced"]
    rec = forced["ai_decisions"][0]
    assert rec["kind"] == "forced test" and rec["raw_reply"] == '{"choice": "A"}' and "agreed" in rec["outcome"]
    assert forced["totals"]["applied"] == plain["totals"]["applied"], "forcing must not change what is applied"
    from app import routes_merge
    assert '{""choice"": ""A""}' in routes_merge._ai_csv(forced), "raw reply is in the CSV"
    assert forced_out == plain_out or len(forced_out) == len(plain_out)


def test_force_ai_disagreement_is_recorded_but_not_applied():
    target = docx(para("The operator shall report every incident to the committee within thirty days of discovery.")
                  + para("Meetings are held twice a year."))
    cr = docx(f'<w:p><w:pPr><w:pStyle w:val="NormalParagraph"/></w:pPr>{run("The operator shall report every incident to the committee within ")}'
              f'<w:ins w:id="5" w:author="{AUTHOR}" w:date="2025-10-01T00:00:00Z">{run("ten ")}</w:ins>{run("days of discovery.")}</w:p>')
    _, rep = dm.merge(target, [("CR.docx", cr)], True, lambda c: {"choice": "B", "reasoning": "x", "model": "m", "raw": "B"}, True)
    assert "not the rules' match" in rep["ai_decisions"][0]["outcome"] and rep["totals"]["applied"] == 2


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f(); print("ok", n)
