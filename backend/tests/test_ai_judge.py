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


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f(); print("ok", n)
