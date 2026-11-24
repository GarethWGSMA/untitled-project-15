"""Send every tracked-change sentence of a CR through the LIVE AI judge, to check the call and reply work.

Usage (from ./backend):  python3 ai_live_check.py <CR.docx> <target.docx>
Nothing is written or merged. For each CR edit, the closest target paragraphs are offered as options and the
raw reply is printed. This is a connectivity/format check, not a merge."""
import difflib
import io
import re
import sys
import zipfile

from lxml import etree

import os
from pathlib import Path

# The app gets these from docker; when run by hand, read them from ../.env
for _l in (Path(__file__).resolve().parent.parent / ".env").read_text().splitlines():
    if "=" in _l and not _l.lstrip().startswith("#"):
        _k, _v = _l.split("=", 1)
        os.environ.setdefault(_k.strip(), _v.strip().strip('"'))

from app import ai_judge  # noqa: E402

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def paras(path):
    root = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    out = []
    for p in root.iter(W + "p"):
        txt = "".join(t.text or "" for t in p.iter(W + "t", W + "delText"))
        ins = ["".join(t.text or "" for t in i.iter(W + "t")) for i in p.iter(W + "ins")]
        dels = ["".join(t.text or "" for t in d.iter(W + "delText")) for d in p.iter(W + "del")]
        vis = "".join(t.text or "" for t in p.iter(W + "t"))
        out.append((txt, vis, [x for x in ins if x.strip()], [x for x in dels if x.strip()]))
    return out


def main(cr, target):
    tp = [v for _, v, _, _ in paras(target) if v.strip()]
    edits = [(t, i, d) for t, _, i, d in paras(cr) if i or d]
    print(f"{len(edits)} edited paragraph(s) in the CR; sending up to {ai_judge.MAX_CALLS}\n")
    for n, (text, ins, dels) in enumerate(edits[: ai_judge.MAX_CALLS], 1):
        key = re.sub(r"\s+", " ", text).lower()
        top = sorted(tp, key=lambda t: -difflib.SequenceMatcher(None, key, t.lower(), autojunk=False).ratio())[:3]
        options = [{"id": "ABC"[k], "section": "(n/a)", "sentence": t} for k, t in enumerate(top)]
        changes = [{"kind": "insertion", "text": x} for x in ins] + [{"kind": "deletion", "text": x} for x in dels]
        ans = ai_judge.judge({"cr": cr.split("/")[-1], "cr_section": "", "cr_sentence": text, "changes": changes, "options": options})
        print(f"--- call {n}\nCR sentence: {text[:200]}\nOptions: " + " | ".join(f'{o["id"]}={o["sentence"][:60]}' for o in options))
        if "error" in ans:
            print("ERROR:", ans["error"])
        else:
            print(f'choice={ans["choice"]!r} valid={ans["choice"] in [o["id"] for o in options] + ["NONE"]}\nreasoning: {ans["reasoning"]}\nraw: {ans["raw"]}')
        print()


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
