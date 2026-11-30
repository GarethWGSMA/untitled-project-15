"""Builds a sample target + CR that FORCE the AI step (edits whose wording differs too much for the rules to place).
Run:  python -m tests.make_ai_sample_cr  (from ./backend)  -> ../frontend/public/test-files/ai-test-*
"""
import io
import os
import sys
import zipfile

sys.path.insert(0, ".")
from tests.make_sample_cr import H, edit, new_p, p  # noqa: E402
from tests.test_merge_regressions import docx  # noqa: E402

TARGET = docx(
    H("1 Meetings")
    + p("1.1\tThe chair shall convene meetings at least twice a year.")
    + H("2 Reporting and membership")
    + p("2.1\tThe operator shall report every incident to the committee within thirty days of discovery.")
    + p("2.2\tEach member must pay the annual subscription fee before the end of the first quarter.")
    + p("2.3\tThe secretariat keeps minutes of all meetings and stores them for seven years.")
    + p("2.4\tObservers may attend meetings but cannot vote on any resolution.")
    + p("2.5\tA closing clause that no change request touches.")
)

CR = docx(
    H("1 Meetings")
    + edit("1.1\tThe chair shall convene meetings at least ", "twice", "three times", " a year.", 10)            # rules place this
    + H("2 Reporting and membership")
    + edit("Operators are obliged to notify the committee of incidents within ", "", "ten ", "days.", 20)       # AI 1: reworded, insert
    + edit("Every member has to pay the yearly subscription fee by Q1", "", ", or lose voting rights", ".", 30)  # AI 2: reworded, insert
    + edit("Minutes of all meetings are kept by the secretariat", "", " and published on the portal", ".", 40, "Bob")  # AI 3: reworded, insert, 2nd author
    + edit("Non-voting observers are permitted to join sessions", "", ", subject to chair approval", ".", 50, "Bob")  # AI 4: reworded, insert
    + edit("Travel expenses are reimbursed within thirty days", "", ", with receipts", ".", 60)                  # AI 5: not in the target: should be refused
    + new_p("2.6\tAll decisions are recorded in the register.", 70)                                              # rules: new paragraph
)


def main():
    out = os.path.join("..", "frontend", "public", "test-files")
    os.makedirs(out, exist_ok=True)
    open(os.path.join(out, "ai-test-target.docx"), "wb").write(TARGET)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("CR9002R01_ai-test.docx", CR)
    open(os.path.join(out, "ai-test-change-requests.zip"), "wb").write(buf.getvalue())
    print("written to", out)


if __name__ == "__main__":
    main()
