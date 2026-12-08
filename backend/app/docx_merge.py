"""Merge tracked changes (w:ins / w:del) from change-request .docx files into a target .docx.

Approach: every paragraph is reduced to an "original text" (what it said before
the tracked changes). Each change request paragraph is located in the target by
that text, its edits are expressed as offsets into the original text, and all
edits for a target paragraph (across all requests) are collected, checked for
conflicts, then written once as tracked changes carrying the original author.
"""
from __future__ import annotations

import contextvars
import copy
import difflib
import io
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone

from lxml import etree

from app import diagrams

import hashlib
from pathlib import Path


def _source_fingerprint() -> str:
    """Short hash of the merge engine's own source files (docx_merge.py + diagrams.py)."""
    h = hashlib.sha256()
    for name in ("docx_merge.py", "diagrams.py"):
        h.update((Path(__file__).parent / name).read_bytes())
    return h.hexdigest()[:12]


ENGINE_VERSION = _source_fingerprint()          # fixed when this module is loaded into the running server
ENGINE_LOADED_AT = datetime.now(timezone.utc).isoformat(timespec="seconds")

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
OPAQUE = "￼"
MAX_MEMBER_BYTES = 200 * 1024 * 1024


def q(tag: str) -> str:
    return f"{{{W}}}{tag}"


def _parser() -> etree.XMLParser:
    return etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)


def _read_member(z: zipfile.ZipFile, name: str) -> bytes:
    info = z.getinfo(name)
    if info.file_size > MAX_MEMBER_BYTES:
        raise ValueError(f"{name} is too large")
    return z.read(name)


# ---------------------------------------------------------------- text helpers
_IGNORE = {"rPr", "commentReference", "annotationRef", "lastRenderedPageBreak", "proofErr"}


def run_text(r: etree._Element) -> str:
    """Text of a run; OPAQUE for runs with non-text content; '' if nothing visible."""
    out: list[str] = []
    for c in r:
        t = etree.QName(c).localname
        if t in _IGNORE:
            continue
        if t in ("t", "delText"):
            out.append(c.text or "")
        elif t == "tab":
            out.append("\t")
        elif t in ("br", "cr"):
            out.append("\n")
        elif t == "noBreakHyphen":
            out.append("-")
        else:
            return OPAQUE
    return "".join(out)


def _rpr_key(rpr: etree._Element | None) -> str:
    return etree.tostring(rpr).decode() if rpr is not None else ""


@dataclass
class Seg:
    kind: str  # plain | ins | del
    text: str
    rpr: etree._Element | None
    author: str = ""
    date: str = ""
    el: etree._Element | None = None  # the run, when the content is opaque (drawing, field, ...)


def _between(el: etree._Element, top: etree._Element):
    """Ancestors of `el` below `top`."""
    for a in el.iterancestors():
        if a is top:
            return
        yield a


def cr_segments(p: etree._Element) -> list[Seg]:
    segs: list[Seg] = []
    for ch in p:
        t = etree.QName(ch).localname
        if t == "r":
            txt = run_text(ch)
            if txt:
                segs.append(Seg("plain", txt, ch.find(q("rPr")), el=ch if txt == OPAQUE else None))
        elif t in ("ins", "moveTo", "del", "moveFrom"):
            kind = "ins" if t in ("ins", "moveTo") else "del"
            a, d = ch.get(q("author"), ""), ch.get(q("date"), "")
            for r in ch.iter(q("r")):
                if kind == "ins" and any(etree.QName(x).localname in ("del", "moveFrom")
                                         for x in _between(r, ch)):
                    continue  # inserted by one reviewer, then deleted by another: not in the original, not in the final text
                txt = run_text(r)
                if txt:
                    segs.append(Seg(kind, txt, r.find(q("rPr")), a, d, el=r if txt == OPAQUE else None))
        elif t in ("hyperlink", "fldSimple", "smartTag", "sdt"):
            segs.append(Seg("plain", OPAQUE, None))
    return segs


def orig_text(segs: list[Seg]) -> str:
    return "".join(s.text for s in segs if s.kind != "ins")


@dataclass
class Edit:
    start: int
    end: int
    ins: str
    rpr: etree._Element | None
    author: str
    date: str
    cr: str
    deleted: str = ""
    ins_els: list = field(default_factory=list)  # runs behind OPAQUE characters in `ins` (inserted diagrams)
    grp: int | None = None      # edits that are one replacement (e.g. delete "m" + insert "M") share a group
    anchored: str = ""          # how the position was found when it needed more than the offsets
    trim_lead: bool = False     # leave out the inserted text's first space (the target already has one there)
    trim_trail: bool = False    # leave out the inserted text's last space (the target already has one there)
    orig_start: int = 0         # offsets in the CR's own text, before mapping onto the target
    orig_end: int = 0

    @property
    def is_del(self) -> bool:
        return self.end > self.start


def edits_from_segments(segs: list[Seg], cr: str) -> list[Edit]:
    edits, off, grp, prev_plain = [], 0, 0, True
    for s in segs:
        if s.kind == "plain":
            off += len(s.text)
            prev_plain = True
            continue
        if prev_plain:
            grp += 1  # a new run of adjacent tracked changes = one replacement
        prev_plain = False
        if s.kind == "del":
            edits.append(Edit(off, off + len(s.text), "", None, s.author, s.date, cr, s.text, grp=grp))
            off += len(s.text)
        else:
            edits.append(Edit(off, off, s.text, s.rpr, s.author, s.date, cr, "", ins_els=[s.el] if s.el is not None else [], grp=grp))
    return edits


# --------------------------------------------------------------- target model
@dataclass
class Unit:
    ch: str | None  # None => opaque element
    rpr: etree._Element | None = None
    el: etree._Element | None = None
    width: int = 1


def flatten_target(p: etree._Element) -> tuple[list[Unit], str]:
    units: list[Unit] = []
    for ch in p:
        t = etree.QName(ch).localname
        if t == "pPr":
            continue
        if t == "r":
            txt = run_text(ch)
            if txt == OPAQUE:
                units.append(Unit(None, el=ch))
            elif txt == "":
                units.append(Unit(None, el=ch, width=0))
            else:
                rpr = ch.find(q("rPr"))
                units.extend(Unit(c, rpr=rpr) for c in txt)
        elif t in ("ins", "del", "moveFrom", "moveTo", "bookmarkStart", "bookmarkEnd",
                   "proofErr", "commentRangeStart", "commentRangeEnd"):
            units.append(Unit(None, el=ch, width=0))
        else:
            units.append(Unit(None, el=ch))
    text = "".join((u.ch if u.ch is not None else OPAQUE) for u in units if u.width)
    return units, text


class IdAlloc:
    def __init__(self, root: etree._Element):
        ids = [int(v) for v in root.xpath("//@w:id", namespaces={"w": W}) if str(v).lstrip("-").isdigit()]
        self.n = max(ids, default=0) + 1000

    def next(self) -> str:
        self.n += 1
        return str(self.n)


def _make_run(text: str, rpr, deleted: bool) -> etree._Element:
    r = etree.Element(q("r"))
    if rpr is not None:
        r.append(copy.deepcopy(rpr))
    buf = ""

    def flush():
        nonlocal buf
        if buf:
            t = etree.SubElement(r, q("delText" if deleted else "t"))
            t.text = buf
            t.set(XML_SPACE, "preserve")
            buf = ""

    for c in text:
        if c == "\t":
            flush(); etree.SubElement(r, q("tab"))
        elif c == "\n":
            flush(); etree.SubElement(r, q("br"))
        else:
            buf += c
    flush()
    return r


def rebuild_paragraph(p: etree._Element, units: list[Unit], edits: list[Edit], ids: IdAlloc, dcx=None, where: str = "", trims: list | None = None) -> None:
    ins_at: dict[int, list[Edit]] = {}
    deleted_by: dict[int, Edit] = {}
    for e in edits:
        if e.ins:
            ins_at.setdefault(e.end, []).append(e)
        for i in range(e.start, e.end):
            deleted_by[i] = e

    seq: list = []  # ("el", element) | ("c", state, ch, rpr)

    # Formatting for inserted text comes from the TARGET, never from the change request.
    char_rpr: dict[int, etree._Element | None] = {}
    o = 0
    for u in units:
        if u.width and u.ch is not None:
            char_rpr[o] = u.rpr
        o += u.width
    total = o

    def target_rpr(e: Edit):
        if e.start in char_rpr and e.is_del:
            return char_rpr[e.start]
        for d in edits:  # replacement: ins follows a deletion ending here
            if d.is_del and d.end == e.end and d.start in char_rpr:
                return char_rpr[d.start]
        for k in range(min(e.start, total) - 1, -1, -1):
            if k in char_rpr:
                return char_rpr[k]
        for k in range(e.start, total):
            if k in char_rpr:
                return char_rpr[k]
        return None

    def last_visible_char() -> str:
        for it in reversed(seq):
            if it[0] == "c" and it[1][0] != "del":
                return it[2]
            if it[0] in ("el", "ins_el"):
                return ""
        return ""

    def emit_ins(off: int, right: str = ""):
        for e in ins_at.pop(off, []):
            rpr = _match_emphasis(target_rpr(e), e.rpr)
            els = list(e.ins_els)
            text_ = e.ins
            if e.trim_lead and text_[:1] in _SPACES:
                text_ = text_[1:]
            if e.trim_trail and text_[-1:] in _SPACES:
                text_ = text_[:-1]
            for c in text_:
                if c == OPAQUE:  # a diagram: copy the run and its parts; other opaque content is not copied
                    el = els.pop(0) if els else None
                    if el is not None and dcx is not None and diagrams.is_drawing_run(el):
                        new_run = dcx.copy_run(el, e.cr, ids, where)
                        if new_run is not None:
                            seq.append(("ins_el", ("ins", e.author, e.date, e.cr), new_run))
                    continue
                seq.append(("c", ("ins", e.author, e.date, e.cr), c, rpr))

    off = 0
    for u in units:
        if u.width:
            emit_ins(off, u.ch if (u.ch is not None and off not in deleted_by) else "")
        if u.ch is None:
            de = deleted_by.get(off) if u.width else None
            if de is not None and u.el is not None and etree.QName(u.el).localname == "r" and diagrams.is_drawing_run(u.el):
                seq.append(("del_el", ("del", de.author, de.date, de.cr), u.el))  # a deleted diagram is struck, not dropped
            else:
                seq.append(("el", u.el))
        else:
            e = deleted_by.get(off)
            state = ("del", e.author, e.date, e.cr) if e else ("plain", "", "", "")
            seq.append(("c", state, u.ch, u.rpr))
        off += u.width
    for k in sorted(ins_at):
        emit_ins(k)

    for ch in list(p):
        if etree.QName(ch).localname != "pPr":
            p.remove(ch)

    i = 0
    while i < len(seq):
        item = seq[i]
        if item[0] == "el":
            p.append(item[1]); i += 1
            continue
        if item[0] in ("ins_el", "del_el"):
            _k, _a, _d, _c = item[1]
            w = etree.SubElement(p, q(_k))
            w.set(q("id"), ids.next())
            w.set(q("author"), _a or "Unknown")
            if _d:
                w.set(q("date"), _d)
            w.append(item[2])
            i += 1
            continue
        _, state, _, rpr = item
        key = (state, _rpr_key(rpr))
        j, text = i, ""
        while j < len(seq) and seq[j][0] == "c" and (seq[j][1], _rpr_key(seq[j][3])) == key:
            text += seq[j][2]; j += 1
        kind, author, date, _cr = state
        if kind == "plain":
            p.append(_make_run(text, rpr, False))
        else:
            w = etree.SubElement(p, q(kind))
            w.set(q("id"), ids.next())
            w.set(q("author"), author or "Unknown")
            if date:
                w.set(q("date"), date)
            w.append(_make_run(text, rpr, kind == "del"))
        i = j


def _mark_para_deleted(p: etree._Element, author: str, date: str, ids: IdAlloc) -> None:
    ppr = p.find(q("pPr"))
    if ppr is None:
        ppr = etree.Element(q("pPr")); p.insert(0, ppr)
    rpr = ppr.find(q("rPr"))
    if rpr is None:
        rpr = etree.SubElement(ppr, q("rPr"))
    if rpr.find(q("del")) is None:
        d = etree.Element(q("del"))
        d.set(q("id"), ids.next()); d.set(q("author"), author or "Unknown")
        if date:
            d.set(q("date"), date)
        rpr.insert(0, d)



def _front_page_end(paras: list[etree._Element], index: dict[str, list[int]]) -> int:
    """Index of the first body paragraph of a CR; everything before it is the front page.

    The body starts at the first heading whose text is also a heading/paragraph of the
    target (so cover text, forms and the CR's own contents list are skipped even when the
    cover has no page or section break). Falls back to the first page/section break.
    """
    for i, p in enumerate(paras):
        if not heading_style(p) or _pstyle(p).upper().startswith("TOC"):
            continue
        segs = cr_segments(p)
        for text in (orig_text(segs), "".join(sg.text for sg in segs if sg.kind != "del")):
            if text.strip() and _norm(text) in index:
                return i
    for i, p in enumerate(paras):  # no heading in common: first tracked-inserted heading
        if _heading_like(p, _visible_text(p)) and (p.find(f"{q('pPr')}/{q('rPr')}/{q('ins')}") is not None
                                                  or any(sg.kind == "ins" for sg in cr_segments(p))):
            return i
    for i, p in enumerate(paras[:80]):
        if p.find(f"{q('pPr')}/{q('sectPr')}") is not None:
            return i + 1
        for br in p.iter(q("br")):
            if br.get(q("type")) == "page":
                return i + 1
        if p.find(f"{q('pPr')}/{q('pageBreakBefore')}") is not None and i > 0:
            return i
    return 0


def heading_style(p: etree._Element) -> bool:
    st = _pstyle(p).lower()
    return st.startswith("heading") or "heading" in st or st.startswith("annex")



def _parse_number(text: str) -> tuple[int, ...] | None:
    m = re.match(r"^\s*(\d+(?:\.\d+)*)\.?(?:[\s\t]|$)", text)
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


@dataclass
class THead:
    idx: int
    level: int
    num: tuple[int, ...] | None
    text: str


def _target_headings(tparas, ttext) -> list[THead]:
    """Numbered headings (Heading1..9, numbered by counting) plus Annex boundaries."""
    out: list[THead] = []
    counters = [0] * 9
    for i, p in enumerate(tparas):
        st = _pstyle(p)
        m = re.fullmatch(r"Heading([1-9])", st)
        if m and ttext[i].strip():
            lv = int(m.group(1)) - 1
            counters[lv] += 1
            for k in range(lv + 1, 9):
                counters[k] = 0
            out.append(THead(i, lv, tuple(counters[: lv + 1]), _norm(ttext[i])))
        elif st.lower().startswith("annex") and ttext[i].strip():
            out.append(THead(i, 0, None, _norm(ttext[i])))
    return out


def _section_end(heads: list[THead], h: THead, n_paras: int) -> int:
    for n in heads:
        if n.idx > h.idx and n.level <= h.level:
            return n.idx
    return n_paras


def _row_inserted(el: etree._Element):
    for tr in el.iterancestors(q("tr")):
        t = tr.find(f"{q('trPr')}/{q('ins')}")
        if t is not None:
            return t
    return None


def _item_author(el: etree._Element) -> tuple[str, str]:
    for cand in (
        el.find(f"{q('pPr')}/{q('rPr')}/{q('ins')}"),
        _row_inserted(el) if etree.QName(el).localname == "p" else None,
        el.find(f".//{q('ins')}"),
        el.find(f".//{q('del')}"),
    ):
        if cand is not None and cand.get(q("author")):
            return cand.get(q("author")), cand.get(q("date"), "")
    return "Unknown", ""


def _table_is_new(tbl: etree._Element, index: dict[str, list[int]]) -> bool:
    rows = tbl.findall(q("tr"))
    if rows and all(r.find(f"{q('trPr')}/{q('ins')}") is not None for r in rows):
        return True
    tracked = tbl.find(f".//{q('ins')}") is not None
    if not tracked:
        return False
    texts = ["".join(t.text or "" for t in p.iter(q("t"))) for p in tbl.iter(q("p"))]
    texts = [_norm(t) for t in texts if t.strip()]
    return bool(texts) and not any(t in index for t in texts)


def _cr_items(croot: etree._Element, index: dict[str, list[int]]) -> list[tuple[str, etree._Element]]:
    """Top-level CR content in order: paragraphs, and whole new tables as single items."""
    items: list[tuple[str, etree._Element]] = []

    def walk(container):
        for ch in container:
            t = etree.QName(ch).localname if isinstance(ch.tag, str) else ""
            if t == "p":
                items.append(("p", ch))
            elif t == "tbl":
                if _table_is_new(ch, index):
                    items.append(("tbl", ch))
                else:
                    items.extend(("p", p_) for p_ in ch.iter(q("p")))
            elif t == "sdt":
                c = ch.find(q("sdtContent"))
                if c is not None:
                    walk(c)

    body = croot.find(q("body"))
    if body is not None:
        walk(body)
    return items


def _near_match(text: str, cursor: int, tnorm_full: list[str]) -> int | None:
    """Existing target paragraph close after `cursor` (used for paragraphs whose mark is tracked-inserted)."""
    key = _norm(text)
    if not key:
        return None
    if cursor < 0:
        if len(key) < 25:
            return None
        rng = range(len(tnorm_full))
    else:
        rng = range(cursor + 1, min(len(tnorm_full), cursor + 41))
    for i in rng:
        if tnorm_full[i] == key:
            return i
    if cursor >= 0:
        for i in rng:
            t = tnorm_full[i]
            if t and difflib.SequenceMatcher(None, key, t, autojunk=False).ratio() >= 0.9:
                return i
    return None


def _has_drawing(el: etree._Element) -> bool:
    return any(sg.el is not None and diagrams.is_drawing_run(sg.el) for sg in cr_segments(el) if sg.kind != "del")


def _has_content(el: etree._Element) -> bool:
    return bool(_visible_text(el).strip()) or _has_drawing(el)


def _visible_text(el: etree._Element) -> str:
    return "".join(s.text for s in cr_segments(el) if s.kind != "del").replace(OPAQUE, "")


# Parent numbers (e.g. (8, 1)) under which the target types its clause numbers into body text ("8.1.1<TAB>All material ...").
_CLAUSE_PARENTS: contextvars.ContextVar = contextvars.ContextVar("clause_parents", default=frozenset())


def _typed_clause_parents(paras, tab_only: bool = False) -> set:
    """Parents of numbered body clauses: paragraphs that are not headings but start with a typed section number."""
    out = set()
    for p_ in paras:
        st = _pstyle(p_).lower()
        if "heading" in st or st.startswith(("toc", "annex")):
            continue
        if any(etree.QName(a).localname == "tc" for a in p_.iterancestors()):
            continue  # table cells (revision history, tables of numbers) are not clauses
        t_ = "".join(x.text or "" for x in p_.iter(q("t")))
        num = _parse_number(t_)
        if num is None or len(num) < 3:
            continue  # real clauses are numbered at depth 3 or more (8.1.1); "5.0" or "7.1" are not
        if tab_only and not re.match(r"^\s*\d+(?:\.\d+)+\.?\t", t_):
            continue
        out.add(num[:-1])
    return out


_CLAUSE_STYLE: contextvars.ContextVar = contextvars.ContextVar("clause_style", default="")


def _is_clause_text(text: str) -> bool:
    """A typed-number line the target treats as body text: number then TAB, or siblings are typed clauses in the target."""
    num = _parse_number(text.strip()) if text.strip() else None
    if num is None or len(num) < 2:
        return False
    # a TAB after the number is the clause pattern; the sibling rule only applies to clauses at depth 3 or more
    return bool(re.match(r"^\s*\d+(?:\.\d+)+\.?\t", text)) or (len(num) >= 3 and num[:-1] in _CLAUSE_PARENTS.get())


def _target_clause_style(paras) -> str:
    """The paragraph style the target uses for its typed-number clauses (most common one)."""
    from collections import Counter
    c = Counter()
    for p_ in paras:
        st = _pstyle(p_)
        if "heading" in st.lower() or st.lower().startswith(("toc", "annex")):
            continue
        t_ = "".join(x.text or "" for x in p_.iter(q("t")))
        n_ = _parse_number(t_)
        if n_ is not None and len(n_) >= 3 and not any(etree.QName(a).localname == "tc" for a in p_.iterancestors()):
            c[st] += 1
    return c.most_common(1)[0][0] if c else ""


def _heading_like(p: etree._Element, text: str) -> bool:
    """A heading by style, or by looking like one: a short, numbered title such as '5.6.2.1 Meeting Documents'.

    A numbered line is a CLAUSE (body text), not a heading, when its number is followed by a tab, or when the target
    types the numbers of its sibling clauses into body text (8.1.1, 8.1.2 ... are paragraphs, not headings).
    """
    if _is_clause_text(text):
        return False  # the target writes these as body clauses, whatever style the CR gave them
    if heading_style(p):
        return True
    t = text.strip()
    if not t or len(t) > 100 or t[-1] in ".:;,":
        return False
    num = _parse_number(t)
    if num is None or len(num) < 2:
        return False
    if re.match(r"^\s*\d+(?:\.\d+)+\.?\t", text) or num[:-1] in _CLAUSE_PARENTS.get():
        return False
    return not any(etree.QName(a).localname == "tc" for a in p.iterancestors())


def _style_numbered_heading(cp: etree._Element, text: str) -> bool:
    return _heading_like(cp, text) and _parse_number(text) is not None


def _block_anchor(p: etree._Element, body: etree._Element) -> etree._Element:
    el = p
    while el.getparent() is not None and el.getparent() is not body:
        el = el.getparent()
    return el


def _page_text_width(root: etree._Element) -> int:
    for sp in reversed(list(root.iter(q("sectPr")))):
        sz, mar = sp.find(q("pgSz")), sp.find(q("pgMar"))
        if sz is not None and mar is not None:
            try:
                return int(sz.get(q("w"))) - int(mar.get(q("left"), "0")) - int(mar.get(q("right"), "0"))
            except (TypeError, ValueError):
                pass
    return 9000


def build_new_table(tbl, anchor_p, style_ids, style_rpr, ids, text_width, table_style, cell_style, facts=None, cr_name="", numbering=None, dcx=None):
    """Tracked-inserted table: structure from the CR, look (style/fonts/widths) from the target."""
    author, date = _item_author(tbl)
    out = etree.Element(q("tbl"))
    pr = etree.SubElement(out, q("tblPr"))
    cs = tbl.find(f"{q('tblPr')}/{q('tblStyle')}")
    st = cs.get(q("val")) if cs is not None and cs.get(q("val")) in style_ids else table_style
    if st:
        etree.SubElement(pr, q("tblStyle")).set(q("val"), st)
    w = etree.SubElement(pr, q("tblW")); w.set(q("w"), str(text_width)); w.set(q("type"), "dxa")
    look = tbl.find(f"{q('tblPr')}/{q('tblLook')}")
    if look is not None:
        pr.append(copy.deepcopy(look))
    cols = [int(c.get(q("w"), "0") or 0) for c in tbl.findall(f"{q('tblGrid')}/{q('gridCol')}")]
    if not cols or not sum(cols):
        cols = [1] * max((len(r.findall(q("tc"))) for r in tbl.findall(q("tr"))), default=1)
    if facts is not None:
        facts.append({"cr": cr_name, "kind": "layout", "detail": f"Table column widths rescaled to the target page width ({text_width} twips)."})
    scale = text_width / sum(cols)
    cols = [max(1, int(c * scale)) for c in cols]
    grid = etree.SubElement(out, q("tblGrid"))
    for c in cols:
        etree.SubElement(grid, q("gridCol")).set(q("w"), str(c))
    notes = []
    for tr in tbl.findall(q("tr")):
        r_out = etree.SubElement(out, q("tr"))
        rp = etree.SubElement(r_out, q("trPr"))
        if tr.find(f"{q('trPr')}/{q('tblHeader')}") is not None:
            etree.SubElement(rp, q("tblHeader"))
        mk = etree.SubElement(rp, q("ins"))
        a, d = _item_author(tr.find(f".//{q('p')}")) if tr.find(f".//{q('p')}") is not None else (author, date)
        mk.set(q("id"), ids.next()); mk.set(q("author"), a or author); 
        if d or date:
            mk.set(q("date"), d or date)
        col = 0
        for tc in tr.findall(q("tc")):
            span_el = tc.find(f"{q('tcPr')}/{q('gridSpan')}")
            span = int(span_el.get(q("val"), "1")) if span_el is not None else 1
            tc_out = etree.SubElement(r_out, q("tc"))
            tp = etree.SubElement(tc_out, q("tcPr"))
            tw = etree.SubElement(tp, q("tcW")); tw.set(q("w"), str(sum(cols[col:col + span]) or cols[-1])); tw.set(q("type"), "dxa")
            if span_el is not None:
                etree.SubElement(tp, q("gridSpan")).set(q("val"), str(span))
            vm = tc.find(f"{q('tcPr')}/{q('vMerge')}")
            if vm is not None:
                v = etree.SubElement(tp, q("vMerge"))
                if vm.get(q("val")):
                    v.set(q("val"), vm.get(q("val")))
            col += span
            for cp in tc.findall(q("p")):
                np_, note = build_new_paragraph(cp, anchor_p, style_ids, style_rpr, ids, fallback_style=cell_style, facts=facts, cr_name=cr_name, numbering=numbering, dcx=dcx)
                tc_out.append(np_)
            if tc.find(q("tbl")) is not None:
                notes.append("Nested table inside a new table was not copied")
            if tc_out.find(q("p")) is None:
                tc_out.append(etree.Element(q("p")))
        col = 0
    return out, notes


def _cell_text(tc: etree._Element, original: bool) -> str:
    parts = []
    for p_ in tc.findall(q("p")):
        parts.append(orig_text(cr_segments(p_)) if original else _visible_text(p_))
    return _norm(" ".join(x for x in parts if x.strip()))


def plan_column_inserts(croot: etree._Element, target_root: etree._Element) -> list[dict]:
    """CR tables where one whole column is tracked-inserted into a table the target already has (without it)."""
    plans: list[dict] = []
    target_tbls = [t for t in target_root.iter(q("tbl")) if t.find(f".//{q('tbl')}") is None]
    used: set[int] = set()
    for ct in croot.iter(q("tbl")):
        crows = [r for r in ct.findall(q("tr")) if r.find(f"{q('trPr')}/{q('ins')}") is None]
        if len(crows) < 2:
            continue
        counts = {len(r.findall(q("tc"))) for r in crows}
        if len(counts) != 1 or any(tc.find(f"{q('tcPr')}/{q('gridSpan')}") is not None for r in crows for tc in r.findall(q("tc"))):
            continue
        n = counts.pop()
        if n < 2:
            continue
        for c in range(n):
            col = [r.findall(q("tc"))[c] for r in crows]
            kinds = [sg.kind for tc in col for p_ in tc.findall(q("p")) for sg in cr_segments(p_) if sg.text.strip()]
            if not kinds or any(k != "ins" for k in kinds):
                continue
            if any(orig_text(cr_segments(p_)).strip() for tc in col for p_ in tc.findall(q("p"))):
                continue
            rest = [[_cell_text(tc, True) for i, tc in enumerate(r.findall(q("tc"))) if i != c] for r in crows]
            for tt in target_tbls:
                if id(tt) in used:
                    continue
                trows = tt.findall(q("tr"))
                if len(trows) != len(crows) or any(len(r.findall(q("tc"))) != n - 1 for r in trows):
                    continue
                total = hit = 0
                for ra, rb in zip(rest, trows):
                    for a, tc in zip(ra, rb.findall(q("tc"))):
                        total += 1
                        hit += _norm(a) == _cell_text(tc, False)
                if total and hit / total >= 0.8:
                    used.add(id(tt))
                    plans.append({"cr_tbl": ct, "col": c, "tgt": tt, "rows": crows, "done": False})
                    break
    return plans


def _row_key(tr: etree._Element, original: bool) -> tuple[str, str]:
    """(whole-row text, first non-empty cell text) of a table row, normalised."""
    cells = [_cell_text(tc, original) for tc in tr.findall(q("tc"))]
    return " | ".join(cells), next((c for c in cells if c), "")


def _row_is_inserted(tr: etree._Element) -> bool:
    """A row the CR adds: marked as an inserted row, or (as Word often writes it) every word in it is a tracked insertion
    even though the row itself carries no marker."""
    if tr.find(f"{q('trPr')}/{q('ins')}") is not None:
        return True
    paras = [p_ for p_ in tr.iter(q("p"))]
    has_text = False
    for p_ in paras:
        segs = cr_segments(p_)
        if orig_text(segs).strip():
            return False
        if any(sg.kind == "ins" and sg.text.strip() for sg in segs):
            has_text = True
        if any(sg.kind == "del" for sg in segs):
            return False
    return has_text


def _plain_cells(tr: etree._Element) -> bool:
    return not any(tc.find(f"{q('tcPr')}/{q('gridSpan')}") is not None or tc.find(f"{q('tcPr')}/{q('vMerge')}") is not None
                   for tc in tr.findall(q("tc")))


def plan_row_inserts(croot: etree._Element, target_root: etree._Element) -> list[dict]:
    """Tracked-inserted rows in a CR table that the target already has: where each run of new rows goes.

    The CR table's untouched rows are matched to the target table's rows (whole-row text, else the first cell, such as
    a requirement ID). A run of inserted rows goes after the nearest matched row above it, or before the nearest
    matched row below it when it opens the table. Tables with merged cells, or whose rows are not matched, are left
    alone (the old behaviour then applies)."""
    plans: list[dict] = []
    target_tbls = [t for t in target_root.iter(q("tbl")) if t.find(f".//{q('tbl')}") is None]
    for ct in croot.iter(q("tbl")):
        if ct.find(f".//{q('tbl')}") is not None:
            continue
        crows = ct.findall(q("tr"))
        ins = [_row_is_inserted(r) for r in crows]
        if not any(ins) or all(ins):
            continue  # nothing inserted, or a whole new table (handled elsewhere)
        old = [r for r, i in zip(crows, ins) if not i]
        best = None
        for tt in target_tbls:
            trows = tt.findall(q("tr"))
            tkeys = [_row_key(r, False) for r in trows]
            whole = {k[0]: i for i, k in enumerate(tkeys) if k[0]}
            first: dict[str, int] = {}
            for i, k in enumerate(tkeys):
                if k[1] and k[1] not in first:
                    first[k[1]] = i
            match: dict[int, int] = {}  # CR row index -> target row index
            for ri, (r, is_ins) in enumerate(zip(crows, ins)):
                if is_ins:
                    continue
                k = _row_key(r, True)
                ti = whole.get(k[0]) if k[0] else None
                if ti is None and k[1]:
                    ti = first.get(k[1])
                if ti is not None and len(trows[ti].findall(q("tc"))) == len(r.findall(q("tc"))):
                    match[ri] = ti
            score = len(match)
            if score and score >= max(1, int(0.6 * len(old))) and (best is None or score > best[0]):
                best = (score, tt, trows, match)
        if best is None:
            continue
        _, tt, trows, match = best
        ri = 0
        while ri < len(crows):
            if not ins[ri]:
                ri += 1
                continue
            rj = ri
            while rj < len(crows) and ins[rj]:
                rj += 1
            run = crows[ri:rj]
            above = next((match[k] for k in range(ri - 1, -1, -1) if k in match), None)
            below = next((match[k] for k in range(rj, len(crows)) if k in match), None)
            ref = above if above is not None else below
            if ref is not None and _plain_cells(trows[ref]) and all(_plain_cells(r) and len(r.findall(q("tc"))) == len(trows[ref].findall(q("tc"))) for r in run):
                plans.append({"cr_tbl": ct, "tgt": tt, "rows": run, "ref": trows[ref], "after": above is not None, "done": False})
            ri = rj
    return plans


_PPR_ORDER = ["pStyle", "keepNext", "keepLines", "pageBreakBefore", "framePr", "widowControl", "numPr", "suppressLineNumbers",
              "pBdr", "shd", "tabs", "suppressAutoHyphens", "kinsoku", "wordWrap", "overflowPunct", "topLinePunct",
              "autoSpaceDE", "autoSpaceDN", "bidi", "adjustRightInd", "snapToGrid", "spacing", "ind", "contextualSpacing",
              "mirrorIndents", "suppressOverlap", "jc", "textDirection", "textAlignment", "textboxTightWrap", "outlineLvl",
              "divId", "cnfStyle", "rPr", "sectPr", "pPrChange"]


class NumberingCopier:
    """Gives inserted list paragraphs the CR's own list look ((i), (ii)... / a. b. / bullets) by copying the CR's list
    definition into the target's numbering part. Without it they would fall back to whatever the target's style numbers."""

    def __init__(self, target_zip: zipfile.ZipFile):
        self.root = (etree.fromstring(_read_member(target_zip, "word/numbering.xml"), _parser())
                     if "word/numbering.xml" in target_zip.namelist() else None)
        self.cr_roots: dict[str, etree._Element] = {}
        self.made: dict[tuple[str, str], str] = {}
        self.used = False

    def register_cr(self, name: str, cz: zipfile.ZipFile) -> None:
        if "word/numbering.xml" in cz.namelist():
            try:
                self.cr_roots[name] = etree.fromstring(_read_member(cz, "word/numbering.xml"), _parser())
            except Exception:  # noqa: BLE001
                pass

    def _ids(self, tag: str, attr: str) -> list[int]:
        return [int(e.get(q(attr))) for e in self.root.iter(q(tag)) if (e.get(q(attr)) or "").isdigit()]

    def target_list(self, cr: str, num_id: str, ilvl: str) -> tuple[str, dict[str, str]] | None:
        """(numId in the target, indent attributes of that level) for a CR list, or None if it cannot be copied."""
        croot = self.cr_roots.get(cr)
        if self.root is None or croot is None:
            return None
        num = next((n for n in croot.iter(q("num")) if n.get(q("numId")) == num_id), None)
        aid = num.find(q("abstractNumId")).get(q("val")) if num is not None and num.find(q("abstractNumId")) is not None else None
        absn = next((a for a in croot.iter(q("abstractNum")) if a.get(q("abstractNumId")) == aid), None)
        if absn is None:
            return None
        lvl = next((l for l in absn.iter(q("lvl")) if l.get(q("ilvl")) == ilvl), None)
        ind = lvl.find(f"{q('pPr')}/{q('ind')}") if lvl is not None else None
        ind_attrs = {etree.QName(k).localname: v for k, v in ind.attrib.items()} if ind is not None else {}
        key = (cr, num_id)
        if key not in self.made:
            new_abs = copy.deepcopy(absn)
            new_aid = str(max(self._ids("abstractNum", "abstractNumId") + [-1]) + 1)
            new_abs.set(q("abstractNumId"), new_aid)
            for tag in ("nsid", "tmpl", "styleLink", "numStyleLink"):
                for e in new_abs.findall(q(tag)):
                    new_abs.remove(e)
            for e in list(new_abs.iter(q("pStyle"))):
                e.getparent().remove(e)  # a list level tied to a style would hijack that style's paragraphs
            last_abs = list(self.root.iter(q("abstractNum")))
            if last_abs:
                last_abs[-1].addnext(new_abs)
            else:
                self.root.insert(0, new_abs)
            new_nid = str(max(self._ids("num", "numId") + [0]) + 1)
            new_num = etree.Element(q("num"))
            new_num.set(q("numId"), new_nid)
            etree.SubElement(new_num, q("abstractNumId")).set(q("val"), new_aid)
            nums = list(self.root.iter(q("num")))
            if nums:
                nums[-1].addnext(new_num)
            else:
                new_abs.addnext(new_num)
            self.made[key] = new_nid
            self.used = True
        return self.made[key], ind_attrs

    def patch(self, data: bytes) -> bytes:
        return etree.tostring(self.root, xml_declaration=True, encoding="UTF-8", standalone=True) if self.used else data


_NUMCOPY: contextvars.ContextVar = contextvars.ContextVar("numbering_copier", default=None)


def _numbered_styles(z: zipfile.ZipFile) -> set[str]:
    """Style ids that carry automatic numbering/bullets (directly or through basedOn)."""
    if "word/styles.xml" not in z.namelist():
        return set()
    root = etree.fromstring(_read_member(z, "word/styles.xml"), _parser())
    own: dict[str, tuple[str, str | None]] = {}
    for st in root.iter(q("style")):
        nid = st.find(f"{q('pPr')}/{q('numPr')}/{q('numId')}")
        own[st.get(q("styleId"), "")] = ((st.find(q("basedOn")).get(q("val"), "") if st.find(q("basedOn")) is not None else ""),
                                         nid.get(q("val")) if nid is not None else None)

    def numbered(sid: str, depth: int = 0) -> bool:
        if sid not in own or depth > 20:
            return False
        parent, nid = own[sid]
        if nid is not None:
            return nid not in ("", "0")
        return numbered(parent, depth + 1)

    return {sid for sid in own if numbered(sid)}


def _cr_has_numbering(cp, cr_numbered: set[str]) -> bool:
    nid = cp.find(f"{q('pPr')}/{q('numPr')}/{q('numId')}")
    if nid is not None:
        return nid.get(q("val"), "0") not in ("", "0")
    return _pstyle(cp) in cr_numbered


_RPR_ORDER = ["rStyle", "rFonts", "b", "bCs", "i", "iCs", "caps", "smallCaps", "strike", "dstrike", "outline", "shadow",
              "emboss", "imprint", "noProof", "snapToGrid", "vanish", "webHidden", "color", "spacing", "w", "kern",
              "position", "sz", "szCs", "highlight", "u", "effect", "bdr", "shd", "fitText", "vertAlign", "rtl", "cs",
              "em", "lang", "eastAsianLayout", "specVanish", "oMath"]
_EMPHASIS = ("b", "bCs", "i", "iCs", "u")


def _match_emphasis(base: etree._Element | None, cr_rpr: etree._Element | None) -> etree._Element | None:
    """Target look (font, size, colour) for inserted text, but bold / italic / underline only where the
    CR run itself has them, so formatting of neighbouring target text never leaks onto text the CR does not style."""
    out = copy.deepcopy(base) if base is not None else etree.Element(q("rPr"))
    for c in list(out):
        if etree.QName(c).localname in _EMPHASIS:
            out.remove(c)
    if cr_rpr is not None:
        for c in cr_rpr:
            if etree.QName(c).localname in _EMPHASIS:
                out.append(copy.deepcopy(c))
    kids = sorted(list(out), key=lambda c: (_RPR_ORDER.index(etree.QName(c).localname)
                                            if etree.QName(c).localname in _RPR_ORDER else len(_RPR_ORDER)))
    for c in list(out):
        out.remove(c)
    for c in kids:
        out.append(c)
    return out if len(out) else None


def _style_ids(z: zipfile.ZipFile) -> set[str]:
    if "word/styles.xml" not in z.namelist():
        return set()
    r = etree.fromstring(_read_member(z, "word/styles.xml"), _parser())
    return {st.get(q("styleId"), "") for st in r.iter(q("style"))}


def _pstyle(p: etree._Element) -> str:
    el = p.find(f"{q('pPr')}/{q('pStyle')}")
    return el.get(q("val"), "") if el is not None else ""


def _style_rpr_map(tparas: list[etree._Element]) -> dict[str, etree._Element | None]:
    """Most common direct run formatting in the target for each paragraph style."""
    from collections import Counter
    counts: dict[str, Counter] = {}
    sample: dict[tuple[str, str], etree._Element | None] = {}
    for p in tparas:
        st = _pstyle(p)
        for r in p.findall(q("r")):
            t = run_text(r)
            if t.strip() and t != OPAQUE:
                rpr = r.find(q("rPr"))
                k = _rpr_key(rpr)
                counts.setdefault(st, Counter())[k] += len(t)
                sample.setdefault((st, k), rpr)
    return {st: sample[(st, c.most_common(1)[0][0])] for st, c in counts.items()}


def build_new_paragraph(cp, anchor, style_ids, style_rpr, ids, fallback_style: str = "", facts=None, cr_name: str = "", numbering=None, dcx=None):
    """Paragraph holding the CR's exact visible text, in a target style, as a tracked insertion."""
    segs = [sg for sg in cr_segments(cp) if sg.kind != "del"]
    author, date = _item_author(cp)
    cr_style = _pstyle(cp)
    style = cr_style if cr_style in style_ids else (fallback_style or _pstyle(anchor))
    clean0 = "".join(sg.text for sg in segs).replace(OPAQUE, "")
    if _heading_like(cp, clean0) and not heading_style(cp):
        num = _parse_number(clean0)
        cand = f"Heading{min(len(num), 9)}" if num else ""
        if cand in style_ids:
            style = cand  # looks like a numbered heading: give it the target's heading style
    if _is_clause_text(clean0) and _CLAUSE_STYLE.get() and _CLAUSE_STYLE.get() in style_ids \
            and (heading_style(cp) or cr_style not in style_ids):
        style = _CLAUSE_STYLE.get()  # a typed-number clause looks like the target's other clauses, not like a heading
    np_ = etree.Element(q("p"))
    ppr = etree.SubElement(np_, q("pPr"))
    if style:
        etree.SubElement(ppr, q("pStyle")).set(q("val"), style)
    text = "".join(sg.text for sg in segs)
    if facts is not None and text.replace(OPAQUE, "").strip():
        pv = _preview(text.replace(OPAQUE, ""), 60)
        if style != cr_style:
            facts.append({"cr": cr_name, "kind": "style", "detail": f"Paragraph style “{style}” used for “{pv}” (the CR used “{cr_style or 'none'}”, "
                          f"{'which is not in the target' if cr_style and cr_style not in style_ids else 'replaced by the target style'})."})
        if author == "Unknown":
            facts.append({"cr": cr_name, "kind": "author", "detail": f"No author was found in the CR for “{pv}”; it is recorded as “Unknown”."})
    clean = text.replace(OPAQUE, "")
    # Never show list labels that the CR does not have: if the target style numbers its paragraphs
    # automatically ((i), (ii), 1., bullets...) but this paragraph is not numbered in the CR, switch it off.
    target_numbered, cr_numbered = numbering if numbering else (set(), set())
    if style in target_numbered and not _cr_has_numbering(cp, cr_numbered) and not _style_numbered_heading(cp, clean):
        num0 = etree.SubElement(ppr, q("numPr"))
        etree.SubElement(num0, q("ilvl")).set(q("val"), "0")
        etree.SubElement(num0, q("numId")).set(q("val"), "0")
        if facts is not None and clean.strip():
            facts.append({"cr": cr_name, "kind": "numbering", "detail": f"List numbering of style “{style}” switched off on “{_preview(clean, 50)}”: the CR does not number this paragraph."})
    if _style_numbered_heading(cp, clean):
        # The CR carries the section number as text; stop the target's auto-numbering doubling it.
        num = etree.SubElement(ppr, q("numPr"))
        etree.SubElement(num, q("ilvl")).set(q("val"), "0")
        etree.SubElement(num, q("numId")).set(q("val"), "0")
        if facts is not None:
            facts.append({"cr": cr_name, "kind": "numbering", "detail": f"Automatic numbering switched off on “{_preview(clean, 60)}” because its number is typed in the text."})
    src = anchor.find(q("pPr"))
    if src is not None and style == _pstyle(anchor):
        for ch in src:
            if etree.QName(ch).localname not in ("pStyle", "numPr", "rPr", "sectPr", "pPrChange"):
                ppr.append(copy.deepcopy(ch))
    nc = _NUMCOPY.get()
    cr_num = cp.find(f"{q('pPr')}/{q('numPr')}")
    cr_nid = cr_num.find(q("numId")).get(q("val"), "0") if cr_num is not None and cr_num.find(q("numId")) is not None else "0"
    if nc is not None and cr_nid not in ("", "0"):
        cr_lvl = cr_num.find(q("ilvl")).get(q("val"), "0") if cr_num.find(q("ilvl")) is not None else "0"
        got = nc.target_list(cr_name, cr_nid, cr_lvl)
        if got:
            new_nid, ind_attrs = got
            for tag in ("numPr", "ind"):
                for e in ppr.findall(q(tag)):
                    ppr.remove(e)
            np2 = etree.SubElement(ppr, q("numPr"))
            etree.SubElement(np2, q("ilvl")).set(q("val"), cr_lvl)
            etree.SubElement(np2, q("numId")).set(q("val"), new_nid)
            if ind_attrs:
                ind2 = etree.SubElement(ppr, q("ind"))
                for k_, v_ in ind_attrs.items():
                    ind2.set(q(k_), v_)
            if facts is not None and clean.strip():
                facts.append({"cr": cr_name, "kind": "numbering", "detail": f"List numbering and indent copied from the CR onto “{_preview(clean, 50)}”, so it keeps the CR's own labels rather than the target style's."})
    mark = etree.SubElement(etree.SubElement(ppr, q("rPr")), q("ins"))
    mark.set(q("id"), ids.next()); mark.set(q("author"), author)
    if date:
        mark.set(q("date"), date)
    # Text runs (emphasis from the CR) and diagram runs (copied with their parts), in the CR's order.
    base_rpr, parts_out, dropped = style_rpr.get(style), [], []
    for sg in segs:
        if sg.text == OPAQUE:
            new_run = None
            if sg.el is not None and dcx is not None and diagrams.is_drawing_run(sg.el):
                new_run = dcx.copy_run(sg.el, cr_name, ids, _preview(clean, 60) or "a new paragraph")
            if new_run is not None:
                parts_out.append(("el", new_run))
            else:
                dropped.append(sg)
            continue
        t_ = sg.text.replace(OPAQUE, "")
        if not t_:
            continue
        r_ = _match_emphasis(base_rpr, None)  # the look comes from the target's style, not the CR's direct formatting
        if facts is not None and sg.rpr is not None and any(etree.QName(c).localname in _EMPHASIS + ("sz", "szCs", "rFonts", "color") for c in sg.rpr):
            facts.append({"cr": cr_name, "kind": "formatting", "detail": "Bold, italic, underline, font, size or colour set directly in the CR were "
                          "not carried onto new paragraphs; they use the target's style (" + (style or "default") + ")."})
        key = _rpr_key(r_)
        if parts_out and parts_out[-1][0] == "t" and parts_out[-1][1] == key:
            parts_out[-1][3] += t_
        else:
            parts_out.append(["t", key, r_, t_])
    note = ""
    if dropped:
        note = f"Non-text content (field/link, or a diagram that could not be copied) dropped near “{_preview(clean) or 'a new paragraph'}”"
        if facts is not None:
            facts.append({"cr": cr_name, "kind": "dropped", "detail": note})
    if parts_out:
        w = etree.SubElement(np_, q("ins"))
        w.set(q("id"), ids.next()); w.set(q("author"), author)
        if date:
            w.set(q("date"), date)
        for part in parts_out:
            if part[0] == "el":
                w.append(part[1])
            else:
                w.append(_make_run(part[3], part[2], False))
    kids = sorted(ppr, key=lambda e: _PPR_ORDER.index(etree.QName(e).localname) if etree.QName(e).localname in _PPR_ORDER else len(_PPR_ORDER) - 3)
    for e in kids:
        ppr.remove(e)
    for e in kids:
        ppr.append(e)
    return np_, note


def _add_people(xml: bytes, authors: list[str]) -> bytes:
    """Register CR authors in word/people.xml so Word shows them as known reviewers."""
    try:
        root = etree.fromstring(xml, _parser())
        w15 = "http://schemas.microsoft.com/office/word/2012/wordml"
        have = {pe.get(f"{{{w15}}}author") for pe in root}
        for a in authors:
            if a and a not in have:
                pe = etree.SubElement(root, f"{{{w15}}}person")
                pe.set(f"{{{w15}}}author", a)
                pi = etree.SubElement(pe, f"{{{w15}}}presenceInfo")
                pi.set(f"{{{w15}}}providerId", "None")
                pi.set(f"{{{w15}}}userId", a)
        return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    except Exception:  # noqa: BLE001
        return xml



def _fmt_num(n) -> str:
    return ".".join(map(str, n))


def build_section_plan(theads: list[THead], new_heads: list[dict]) -> dict:
    """Combined section tree (target + every CR's new headings), analysed before anything is inserted.

    For each new section: its parent (in the target or introduced by any CR), parents that exist
    nowhere, the sibling it follows, and a plain-language position. Nothing is changed here.
    """
    nodes: dict[tuple, dict] = {}
    for h in theads:
        if h.num:
            nodes[h.num] = {"source": "target", "title": h.text, "cr": None}
    notes: list[str] = []
    ordered = sorted(new_heads, key=lambda n: n["number"])
    for nh in ordered:
        n = nh["number"]
        cur = nodes.get(n)
        if cur is None:
            nodes[n] = {"source": "cr", "title": nh["title"], "cr": nh["cr"]}
        elif cur["source"] == "target":
            notes.append(f"Section number {_fmt_num(n)} (“{_preview(nh['title'], 60)}”, {nh['cr']}) is already used in the target by “{_preview(cur['title'], 60)}”.")
        elif cur["cr"] != nh["cr"] or _norm(cur["title"]) != _norm(nh["title"]):
            notes.append(f"Section number {_fmt_num(n)} is proposed twice: “{_preview(cur['title'], 60)}” ({cur['cr']}) and “{_preview(nh['title'], 60)}” ({nh['cr']}).")

    plan = []
    placeable: dict[tuple, bool] = {}
    errors: dict[tuple, dict] = {}
    warnings: list[str] = []
    for nh in ordered:  # ascending: every ancestor is decided before its descendants
        n = nh["number"]
        parent, missing, blockers = None, [], []
        for cut in range(len(n) - 1, 0, -1):
            pn = n[:cut]
            node = nodes.get(pn)
            if node is None:
                missing.append(pn)
            else:
                if parent is None and not missing:
                    parent = pn
                if node["source"] == "cr" and not placeable.get(pn, False):
                    blockers.append(pn)
        missing.reverse(); blockers.reverse()
        ok = not missing and not blockers
        placeable[n] = placeable.get(n, True) and ok
        if parent is None:
            for cut in range(len(n) - 1, 0, -1):
                if n[:cut] in nodes:
                    parent = n[:cut]
                    break
        sibs = [m for m in nodes if len(m) == len(n) and m[:-1] == n[:-1] and m < n]
        prev = max(sibs) if sibs else None
        if not ok:
            pos = "cannot be placed — " + (
                f"missing parent section {', '.join(_fmt_num(m) for m in missing)}" if missing else
                f"depends on {', '.join(_fmt_num(b) for b in blockers)}, which cannot be placed")
        elif prev is not None:
            pos = f"after section {_fmt_num(prev)}"
        elif parent is not None:
            pos = f"first child of {_fmt_num(parent)}"
        else:
            pos = "top-level section"
        if ok and len(n) > 1 and n[-1] > 1 and n[:-1] + (n[-1] - 1,) not in nodes:
            warnings.append(f"{nh['cr']}: section {_fmt_num(n)} “{_preview(nh['title'], 50)}” follows a gap — {_fmt_num(n[:-1] + (n[-1] - 1,))} is not in the target or any change request.")
        if missing:
            key = ("missing_parent", nh["cr"], tuple(missing))
            e = errors.setdefault(key, {"type": "missing_parent", "cr": nh["cr"], "missing": [_fmt_num(m) for m in missing], "sections": []})
            e["sections"].append(nh["title"])
        elif blockers:
            key = ("blocked", nh["cr"], tuple(blockers))
            e = errors.setdefault(key, {"type": "blocked", "cr": nh["cr"], "missing": [_fmt_num(b) for b in blockers], "sections": []})
            e["sections"].append(nh["title"])
        plan.append({
            "number": _fmt_num(n), "title": nh["title"], "cr": nh["cr"], "author": nh["author"],
            "parent": ({"number": _fmt_num(parent), "source": nodes[parent]["source"],
                        "title": nodes[parent]["title"], "cr": nodes[parent]["cr"]} if parent else None),
            "missing_parents": [_fmt_num(m) for m in missing],
            "placeable": ok,
            "follows": _fmt_num(prev) if prev else None,
            "position": pos,
        })
    err_list = []
    for e in errors.values():
        secs = "; ".join(_preview(x, 70) for x in e["sections"])
        if e["type"] == "missing_parent":
            e["message"] = (f"Structural error in {e['cr']}: it adds {secs}, but parent section "
                            f"{', '.join(e['missing'])} is not in the target and is not created by any change request. "
                            f"Not inserted.")
        else:
            e["message"] = (f"{e['cr']}: {secs} not inserted because its parent section "
                            f"{', '.join(e['missing'])} cannot be placed (see the error above).")
        err_list.append(e)
    seen = set()
    notes = [x for x in notes if not (x in seen or seen.add(x))]
    blocked = {it["number"]: next((e["message"] for e in err_list if it["number"] in " ".join(e["sections"]) or any(x.split(" ", 1)[0] == it["number"] for x in e["sections"])), "") for it in plan if not it["placeable"]}
    return {"sections": plan, "notes": notes, "errors": err_list, "warnings": warnings, "blocked": blocked}



def _ins_text(el: etree._Element) -> str:
    return "".join(run_text(r) for r in el.iter(q("r")))


def _del_text(el: etree._Element) -> str:
    out = []
    for r in el.iter(q("r")):
        for c in r:
            t = etree.QName(c).localname
            if t == "delText":
                out.append(c.text or "")
            elif t == "tab":
                out.append("\t")
            elif t in ("br", "cr"):
                out.append("\n")
    return "".join(out)


def verify_draft(root, orig_ids: set, cr_corpora: dict[str, str], target_corpus: str, block: bool = False) -> dict:
    """Independent check on the finished XML: every tracked insertion must appear word for word in a
    change request, and every tracked deletion word for word in the target."""
    big = "\n".join(cr_corpora.values())
    bad: list[dict] = []
    bad_els: list = []
    n_ins = n_del = ok_ins = ok_del = 0
    for el in root.iter(q("ins"), q("del")):
        if el.getparent() is not None and etree.QName(el.getparent()).localname == "rPr":
            continue  # paragraph-mark / row marks carry no text
        if el.get(q("id")) in orig_ids:
            continue  # tracked changes that were already in the target
        is_ins = etree.QName(el).localname == "ins"
        text = (_ins_text(el) if is_ins else _del_text(el)).replace(OPAQUE, "")
        if not text.strip():
            continue
        para = next(el.iterancestors(q("p")), None)
        where = _preview("".join(t.text or "" for t in para.iter(q("t"))) if para is not None else "", 70)
        if is_ins:
            n_ins += 1
            if text in big:
                ok_ins += 1
            else:
                bad.append({"type": "insertion", "author": el.get(q("author"), ""), "text": text, "where": where})
                bad_els.append(el)
        else:
            n_del += 1
            if text in target_corpus:
                ok_del += 1
            else:
                bad.append({"type": "deletion", "author": el.get(q("author"), ""), "text": text, "where": where})
    blocked = 0
    if block:  # unsourced insertions never reach the draft: drop them (and a paragraph left empty by that)
        for el in bad_els:
            para = next(el.iterancestors(q("p")), None)
            parent = el.getparent()
            if parent is None:
                continue
            parent.remove(el)
            blocked += 1
            if para is not None and not "".join(t.text or "" for t in para.iter(q("t"), q("delText"))).strip() \
                    and para.find(f"{q('pPr')}/{q('rPr')}/{q('ins')}") is not None and para.getparent() is not None:
                para.getparent().remove(para)
    return {"checked_insertions": n_ins, "verbatim_insertions": ok_ins, "blocked": blocked,
            "checked_deletions": n_del, "verbatim_deletions": ok_del, "not_verbatim": bad}


def _run_look(r: etree._Element) -> tuple[str, str]:
    """Direct (font, size) set on a run: ('', '') when it inherits both from its paragraph style."""
    rpr = r.find(q("rPr"))
    if rpr is None:
        return "", ""
    f = rpr.find(q("rFonts"))
    sz = rpr.find(q("sz"))
    return (f.get(q("ascii"), "") if f is not None else ""), (sz.get(q("val"), "") if sz is not None else "")


def target_looks(root) -> tuple[set[str], set[str]]:
    """Fonts and sizes the target sets directly on its runs (read before any edit is made)."""
    fonts, sizes = set(), set()
    for r in root.iter(q("r")):
        f, z = _run_look(r)
        if f:
            fonts.add(f)
        if z:
            sizes.add(z)
    return fonts, sizes


def check_inserted_formatting(root, orig_ids: set, looks: tuple[set[str], set[str]]) -> dict:
    """Every run the tool inserted must use a font and size that the target itself uses (or inherit from its style)."""
    fonts, sizes = looks
    checked, off = 0, []
    for el in root.iter(q("ins")):
        if el.get(q("id")) in orig_ids or (el.getparent() is not None and etree.QName(el.getparent()).localname == "rPr"):
            continue
        for r in el.iter(q("r")):
            if not run_text(r).strip(OPAQUE).strip():
                continue
            checked += 1
            f, z = _run_look(r)
            if (f and fonts and f not in fonts) or (z and sizes and z not in sizes):
                para = next(r.iterancestors(q("p")), None)
                off.append({"font": f or "(from style)", "size": (str(int(z) / 2).rstrip("0").rstrip(".") + " pt") if z.isdigit() else "(from style)",
                            "text": _preview(run_text(r), 60), "where": _preview(_visible_text(para), 60) if para is not None else ""})
    return {"checked_runs": checked, "off_target": off, "target_fonts": sorted(fonts), "target_sizes": sorted(sizes)}


_FORMAT_TAGS = ("rPrChange", "pPrChange", "sectPrChange", "tblPrChange", "trPrChange", "tcPrChange", "tblGridChange", "numberingChange")
_TEXT_TAGS = ("ins", "del", "moveFrom", "moveTo")


def _reconcile(croot, cparas, front_end, rep, name, dec) -> None:
    """Account for every tracked change in the CR file: front page (ignored), text changes, formatting changes, marks."""
    pidx = {id(p_): i for i, p_ in enumerate(cparas)}
    rec = {"tracked_elements": 0, "front_page_ignored": 0, "text_changes_in_body": 0, "paragraph_or_row_marks": 0,
           "formatting_changes_in_body": 0, "comments_not_merged": 0}
    for e in croot.iter():
        if not isinstance(e.tag, str):
            continue
        n = etree.QName(e).localname
        if n not in _TEXT_TAGS and n not in _FORMAT_TAGS:
            continue
        rec["tracked_elements"] += 1
        para = next(e.iterancestors(q("p")), None)
        i = pidx.get(id(para)) if para is not None else None
        if i is not None and i < front_end:
            rec["front_page_ignored"] += 1
        elif n in _FORMAT_TAGS:
            rec["formatting_changes_in_body"] += 1
            where = _preview(_visible_text(para), 60) if para is not None else "a table"
            rep.notes.append(f"Formatting change not applied ({n} by {e.get(q('author'), 'Unknown')}) near “{where}”: the draft keeps the target's own formatting.")
            dec(name, "formatting change", where, "Not applied", f"A tracked formatting change ({n}) by {e.get(q('author'), 'Unknown')}. "
                "Formatting-only changes are reported but not applied, so the draft follows the target's formatting.")
        elif e.getparent() is not None and etree.QName(e.getparent()).localname in ("rPr", "trPr"):
            rec["paragraph_or_row_marks"] += 1
        else:
            rec["text_changes_in_body"] += 1
    rec["comments_not_merged"] = len(rep.comments)
    rep.reconciliation = rec

# ---------------------------------------------------------------- the merger
class _RuleList(list):
    """rep.changes: stamps every appended change with the rule that found its CR section."""
    def __init__(self, ref):
        super().__init__()
        self.ref = ref

    def append(self, item):
        if isinstance(item, dict) and "section_rule" not in item:
            item["section_rule"] = self.ref[0]
        super().append(item)


@dataclass
class CRReport:
    name: str
    authors: list[str] = field(default_factory=list)
    insertions: int = 0
    deletions: int = 0
    applied: int = 0
    unapplied: list[str] = field(default_factory=list)
    comments: list[dict] = field(default_factory=list)
    changes: list[dict] = field(default_factory=list)  # every tracked change, with author/date/CR file
    notes: list[str] = field(default_factory=list)  # informational (e.g. matched by section context)
    reconciliation: dict = field(default_factory=dict)  # every tracked change in the CR file, accounted for


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _preview(s: str, n: int = 80) -> str:
    s = _norm(s.replace(OPAQUE, ""))
    return s if len(s) <= n else s[:n] + "…"


def _read_comments(z: zipfile.ZipFile) -> list[dict]:
    if "word/comments.xml" not in z.namelist():
        return []
    root = etree.fromstring(_read_member(z, "word/comments.xml"), _parser())
    out = []
    for c in root.iter(q("comment")):
        text = " ".join("".join(t.text or "" for t in p.iter(q("t"))) for p in c.iter(q("p"))).strip()
        out.append({"author": c.get(q("author"), ""), "date": c.get(q("date"), ""), "text": text})
    return out


def _match(text: str, index: dict[str, list[int]], tnorm: list[str], cursor: int, fuzzy: bool,
           window: range | None = None) -> int | None:
    """Find the target paragraph for CR text. With a window, only paragraphs inside that range are considered."""
    key = _norm(text)
    cands = index.get(key)
    if cands and window is not None:
        cands = [i for i in cands if i in window]
    if cands:
        after = [i for i in cands if i > cursor]
        return after[0] if after else cands[0]
    if not fuzzy or len(key) < 12:
        return None
    best, best_r = None, 0.8
    for i in (window if window is not None else range(len(tnorm))):
        t = tnorm[i]
        if not t:
            continue
        sm = difflib.SequenceMatcher(None, key, t, autojunk=False)
        if sm.real_quick_ratio() < best_r or sm.quick_ratio() < best_r:
            continue
        r = sm.ratio() + (0.02 if i > cursor else 0)
        if r > best_r:
            best, best_r = i, r
    return best


def _common_suffix(a: str, b: str) -> int:
    n = 0
    while n < len(a) and n < len(b) and a[-1 - n] == b[-1 - n]:
        n += 1
    return n


def _common_prefix(a: str, b: str) -> int:
    n = 0
    while n < len(a) and n < len(b) and a[n] == b[n]:
        n += 1
    return n


def _locate(e: Edit, cr_text: str, t_text: str, guess: int) -> int | None:
    """Find where an edit belongs in the target from the text around it (not from offsets)."""
    deleted = e.deleted if e.is_del else ""
    left, right = cr_text[max(0, e.start - 10):e.start], cr_text[e.end:e.end + 10]
    if deleted:
        positions = [m_.start() for m_ in re.finditer(re.escape(deleted), t_text)]
    else:
        positions = list(range(max(0, guess - 40), min(len(t_text), guess + 40) + 1))
    best = None
    for p_ in positions:
        sc = _common_suffix(left, t_text[:p_]) + _common_prefix(right, t_text[p_ + len(deleted):])
        key = (sc, -abs(p_ - guess))
        if best is None or key > best[0]:
            best = (key, p_, sc)
    need = min(4, len(left) + len(right))
    return best[1] if best and need > 0 and best[2] >= need else None


_SPACES = (" ", "\u00a0")
_GAP_RULE = True  # tests switch this off to exercise the result check on its own


_SPACES = (" ", "\u00a0")


def _decide_space_trims(t_text: str, edits: list, cr_final: str) -> list:
    """Where an inserted text starts or ends with a space and the target already has a space right there, drop the
    inserted one only if that brings the draft closer to the CR's own final wording (it may genuinely have two)."""
    changed = []
    for e in edits:
        if not e.ins or e.ins_els:
            continue
        for flag, edge in (("trim_lead", e.ins[:1]), ("trim_trail", e.ins[-1:])):
            if edge not in _SPACES:
                continue
            before = _sim_text(t_text, edits)
            setattr(e, flag, True)
            after = _sim_text(t_text, edits)
            if difflib.SequenceMatcher(None, after, cr_final, autojunk=False).ratio() > difflib.SequenceMatcher(None, before, cr_final, autojunk=False).ratio():
                changed.append((e, flag))
            else:
                setattr(e, flag, False)
    return changed


def _sim_text(t_text: str, edits: list) -> str:
    deleted = {i for e in edits if e.is_del for i in range(e.start, e.end)}
    ins_at: dict[int, list] = {}
    for e in edits:
        if e.ins:
            ins_at.setdefault(e.end, []).append(e)
    out: list[str] = []
    for pos in range(len(t_text) + 1):
        for e in ins_at.get(pos, []):
            text_ = e.ins.replace(OPAQUE, "")
            if e.trim_lead and text_[:1] in _SPACES:
                text_ = text_[1:]
            if e.trim_trail and text_[-1:] in _SPACES:
                text_ = text_[:-1]
            out.append(text_)
        if pos < len(t_text) and pos not in deleted and t_text[pos] != OPAQUE:
            out.append(t_text[pos])
    return "".join(out)


def _result_check(t_text: str, edits: list, cr_final: str):
    """Compare the wording the edits would produce with the CR's own final wording.

    Returns (extra target offsets to strike, mismatches near the edits that could not be repaired).
    Extra characters left right next to a change (the "mMeans" pattern) are struck; differences elsewhere in the
    paragraph are untracked differences in the CR and are not our business.
    """
    deleted = {i for e in edits if e.is_del for i in range(e.start, e.end)}
    ins_at: dict[int, list] = {}
    for e in edits:
        if e.ins:
            ins_at.setdefault(e.end, []).append(e)
    sim: list[tuple[str, int | None]] = []
    marks: list[int] = []
    for pos in range(len(t_text) + 1):
        for e in ins_at.get(pos, []):
            marks.append(len(sim))
            text_ = e.ins.replace(OPAQUE, "")
            if e.trim_lead and text_[:1] in _SPACES:
                text_ = text_[1:]
            if e.trim_trail and text_[-1:] in _SPACES:
                text_ = text_[:-1]
            sim.extend((c, None) for c in text_)
        if pos < len(t_text):
            if pos in deleted:
                marks.append(len(sim))
            elif t_text[pos] != OPAQUE:
                sim.append((t_text[pos], pos))
    got = "".join(c for c, _ in sim)
    if got == cr_final or not marks:
        return [], []
    extra: list[int] = []
    unresolved: list[dict] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, got, cr_final, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        near = any(min(abs(i1 - m_), abs(i2 - m_)) <= 3 for m_ in marks)
        if not near:
            continue
        piece = got[i1:i2]
        if tag == "delete" and piece.strip() and (i2 - i1) <= 40 and all(sim[k][1] is not None for k in range(i1, i2)):
            extra.extend(sim[k][1] for k in range(i1, i2))
        else:
            unresolved.append({"draft": got[max(0, i1 - 15):i2 + 15], "cr": cr_final[max(0, j1 - 15):j2 + 15]})
    return sorted(set(extra)), unresolved


def _map_edits(edits: list[Edit], cr_text: str, t_text: str) -> tuple[list[Edit], list[Edit]]:
    """Map offsets from the CR's original text onto the target's text.

    Offsets are used when they line up; otherwise the edit is re-anchored by the text around it.
    Edits that form one replacement (delete + insert) are applied together or not at all, so a
    half-applied change such as an inserted "M" with the original "m" left in place cannot happen.
    """
    if cr_text == t_text:
        return edits, []
    blocks = difflib.SequenceMatcher(None, cr_text, t_text, autojunk=False).get_matching_blocks()

    def mp(pos: int, prefer_later: bool = False) -> int | None:
        hits = [b + (pos - a) for a, b, n in blocks if a <= pos <= a + n]
        if not hits:
            return None
        return hits[-1] if prefer_later else hits[0]

    # Text the target has but the CR's own text lacks, found at a single point (an untracked deletion in the CR).
    gaps: list[tuple[int, int, int]] = []  # (position in the CR text, start in target, end in target)
    prev_a, prev_b = 0, 0
    for a_, b_, n_ in (blocks if _GAP_RULE else []):
        if a_ == prev_a and b_ > prev_b and (b_ - prev_b) <= 40:
            gaps.append((a_, prev_b, b_))
        prev_a, prev_b = a_ + n_, b_ + n_
    used_gaps: set[int] = set()
    extra: list[Edit] = []

    for e in edits:
        e.orig_start, e.orig_end = e.start, e.end
    ok, bad = [], []
    for e in edits:
        placed = False
        for later in (False, True):  # a position on a block edge can belong to either neighbour
            s_, en = mp(e.start, later), mp(e.end, later)
            if s_ is not None and en is not None and (en - s_) == (e.end - e.start) and t_text[s_:en] == cr_text[e.start:e.end]:
                e.start, e.end = s_, en
                placed = True
                break
        if not placed:
            guess = mp(e.start) if mp(e.start) is not None else int(e.start * len(t_text) / max(1, len(cr_text)))
            loc = _locate(e, cr_text, t_text, guess)
            if loc is not None:
                n_ = e.end - e.start
                e.start, e.end, e.anchored = loc, loc + n_, "re-anchored by the text around it"
                placed = True
        (ok if placed else bad).append(e)
        if placed and e.anchored == "":
            # A tracked edit sitting right next to such a gap is one replacement: the CR author removed the extra
            # text without tracking it (e.g. typed an inserted "M" over the "m" of "means"). Strike it as well.
            for gi, (cpos, gs, ge) in enumerate(gaps):
                if gi in used_gaps or t_text[gs:ge].strip() == "":
                    continue  # whitespace-only differences are drift, not part of a replacement
                near = any(abs(edge - cpos) <= 2 and cr_text[min(edge, cpos):max(edge, cpos)].strip() == ""
                           for edge in (e.orig_start, e.orig_end))
                if not near:
                    continue
                used_gaps.add(gi)
                extra.append(Edit(gs, ge, "", None, e.author, e.date, e.cr, t_text[gs:ge], grp=e.grp,
                                  anchored="the CR's own text lacks these characters: they were removed without tracking in the CR, next to this tracked change"))
    ok.extend(extra)
    failed = {e.grp for e in bad if e.grp is not None}
    if failed:  # all-or-nothing per replacement
        moved = [e for e in ok if e.grp in failed]
        ok = [e for e in ok if e.grp not in failed]
        bad.extend(moved)
    return ok, bad


def merge(target_bytes: bytes, change_requests: list[tuple[str, bytes]], apply: bool = True, judge=None,
          target_name: str = "", draft_title: str = "") -> tuple[bytes, dict]:
    """Return (merged docx bytes, report dict). With apply=False nothing is written (preview).

    `judge` (optional) is called only when the rules cannot match a CR edit to a target paragraph. It gets a
    case with a closed list of candidate paragraphs and answers with one option id (or NONE). Its answer is
    validated here and recorded in report["ai_decisions"]; it never supplies any document text.

    """
    tz = zipfile.ZipFile(io.BytesIO(target_bytes))
    root = etree.fromstring(_read_member(tz, "word/document.xml"), _parser())
    ids = IdAlloc(root)
    dcx = diagrams.DiagramCopier(tz, root)
    _CLAUSE_PARENTS.set(frozenset(_typed_clause_parents(root.iter(q("p")))))
    _CLAUSE_STYLE.set(_target_clause_style(root.iter(q("p"))))
    tparas = list(root.iter(q("p")))
    flat = [flatten_target(p) for p in tparas]
    ttext = [f[1] for f in flat]
    tnorm = [_norm(t.replace(OPAQUE, "")) if t.strip(OPAQUE).strip() else "" for t in ttext]
    index: dict[str, list[int]] = {}
    for i, t in enumerate(tnorm):
        if t:
            index.setdefault(_norm(ttext[i]), []).append(i)
    tnorm_full = [_norm(t) if t.strip() else "" for t in ttext]

    style_ids = _style_ids(tz)
    target_numbered = _numbered_styles(tz)
    numcopy = NumberingCopier(tz)
    _NUMCOPY.set(numcopy)
    cr_numbered_by: dict[str, set[str]] = {}
    style_rpr = _style_rpr_map(tparas)
    looks = target_looks(root)

    existing_ins = {
        (i.get(q("author"), ""), "".join(t.text or "" for t in i.iter(q("t"))))
        for i in root.iter(q("ins"))
    }

    decisions: list[dict] = []
    facts: list[dict] = []
    cr_corpora: dict[str, str] = {}
    orig_ids = {e_.get(q("id")) for e_ in root.iter(q("ins"), q("del"))}
    target_corpus = "\n".join(t_.replace(OPAQUE, "") for t_ in ttext)

    def dec(cr: str, kind: str, subject: str, decision: str, reason: str) -> None:
        if len(decisions) < 4000:
            decisions.append({"cr": cr, "kind": kind, "subject": subject, "decision": decision, "reason": reason})

    accepted: dict[int, list[Edit]] = {}
    space_trims: list[tuple[str, str, str]] = []
    fin_expect: dict[int, list[tuple[str, str]]] = {}   # target paragraph -> [(CR, the CR's final wording)]
    result_mismatches: list[dict] = []
    placed_groups: list[dict] = []
    new_heads: list[dict] = []
    numbered_units: list[dict] = []
    theads = _target_headings(tparas, ttext)
    body_el = root.find(q('body'))
    text_width = _page_text_width(root)
    tbl_styles = [e.get(q('val')) for e in root.iter(q('tblStyle'))]
    table_style = tbl_styles[0] if tbl_styles else ""
    cell_counts: dict[str, int] = {}
    for tc_ in root.iter(q('tc')):
        for p_ in tc_.findall(q('p')):
            cell_counts[_pstyle(p_)] = cell_counts.get(_pstyle(p_), 0) + 1
    cell_style = max(cell_counts, key=cell_counts.get) if cell_counts else ""
    para_del: dict[int, tuple[str, str]] = {}
    reports: list[CRReport] = []
    conflicts: list[dict] = []
    ai_decisions: list[dict] = []
    ambiguous_sections: list[dict] = []

    def _heading_of(idx: int) -> str:
        h_ = [x for x in theads if x.idx <= idx]
        return _preview(_visible_text(tparas[h_[-1].idx]), 90) if h_ else ""

    def _title_same(a: str, b: str) -> bool:
        a, b = a.casefold(), b.casefold()
        return bool(a) and bool(b) and (a == b or difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.85)

    def _section_window(cr_head: str) -> range | None:
        """Paragraph range of the target section the CR names, or None when it is not found or number and title
        disagree (then the whole document is searched, as before)."""
        if not cr_head.strip():
            return None
        strip_ = lambda t: re.sub(r"^\s*\d+(?:\.\d+)*\.?[\s\t]*", "", t)
        num_ = _parse_number(cr_head)
        cr_title = strip_(_norm(cr_head)).casefold()
        h_ = next((x for x in theads if num_ and x.num == num_), None)
        if h_ is not None:
            if cr_title and not _title_same(strip_(h_.text), cr_title):
                return None
        elif not num_ and cr_title:
            h_ = next((x for x in theads if _title_same(strip_(x.text), cr_title)), None)
        if h_ is None:
            return None
        return range(h_.idx + 1, _section_end(theads, h_, len(tparas)))

    def _section_ambiguous(name: str, otext: str, segs, cr_head: str) -> bool:
        """True (and the edit is queued for a person) when the CR's section cannot be trusted:
        (a) its number exists in the target but with a different title, or
        (b) its number is not in the target and only the title matches ("title-only")."""
        if not cr_head.strip():
            return False
        num_ = _parse_number(cr_head)
        strip_ = lambda t: re.sub(r"^\s*\d+(?:\.\d+)*\.?[\s\t]*", "", t)
        cr_title = strip_(_norm(cr_head)).casefold()
        if not num_ or not cr_title:
            return False
        h_num = next((x for x in theads if x.num == num_), None)
        h_title = next((x for x in theads if _title_same(strip_(x.text), cr_title)), None)
        if h_num is not None and _title_same(strip_(h_num.text), cr_title):
            return False  # number and title agree
        if h_num is None and h_title is None:
            return False  # nothing to compare: the whole-document fallback applies
        cand = lambda label, h: {"label": label, "number": ".".join(map(str, h.num)) if h.num else "", "heading": h.text}
        cands_ = ([cand("by number", h_num)] if h_num is not None else []) + ([cand("by title", h_title)] if h_title is not None else [])
        if h_num is None:
            rule_, why_ = "title only", "The CR's section number is not in the target; only the title matches (title-only match)."
        elif h_title is not None:
            rule_, why_ = "number and title disagree", "The CR's section number and title point at different target headings."
        else:
            rule_, why_ = "number and title disagree", "The CR's section number exists in the target but its title differs (renamed or renumbered)."
        if not any(x["cr"] == name and x["cr_sentence"] == otext for x in ambiguous_sections):
            ambiguous_sections.append({
                "cr": name, "cr_section": cr_head, "cr_sentence": otext, "rule": rule_,
                "changes": [{"kind": "insertion" if sg.kind == "ins" else "deletion", "text": sg.text.replace(OPAQUE, "")}
                            for sg in segs if sg.kind != "plain"],
                "candidates": cands_, "outcome": why_ + " The edit was not placed and no AI was asked. A person must confirm the section."})
            dec(name, "section ambiguous", _preview(otext), "Section ambiguous", why_)
        return True

    def _ai_pick(name: str, otext: str, segs, cr_head: str) -> int | None:
        """Ask the judge which target paragraph an unmatched edit belongs to. Returns an index only if the
        answer is one of the candidate ids the code offered; anything else is ignored and recorded."""
        if judge is None or len(ai_decisions) >= 40:
            return None
        key_s = _norm(otext)
        if not key_s:
            return None
        if _section_ambiguous(name, otext, segs, cr_head):
            return None
        num_ = _parse_number(cr_head) if cr_head.strip() else None
        cr_title = re.sub(r"^\s*\d+(?:\.\d+)*\.?[\s\t]*", "", _norm(cr_head)).casefold()
        h_num = next((x for x in theads if num_ and x.num == num_), None)
        h_title = next((x for x in theads if cr_title and _title_same(re.sub(r"^\s*\d+(?:\.\d+)*\.?[\s\t]*", "", x.text), cr_title)), None)
        h_sec = h_num or h_title or next((x for x in theads if cr_head.strip() and x.text == _norm(cr_head)), None)
        in_section = h_sec is not None
        pool = range(h_sec.idx + 1, _section_end(theads, h_sec, len(tparas))) if in_section else range(len(tnorm_full))
        scored = []
        for j_ in pool:
            t_ = tnorm_full[j_]
            if not t_:
                continue
            sm_ = difflib.SequenceMatcher(None, key_s, t_, autojunk=False)
            if sm_.real_quick_ratio() < 0.3 or sm_.quick_ratio() < 0.3:
                continue
            r_ = sm_.ratio()
            if r_ >= 0.3:
                scored.append((r_, j_))
        scored.sort(reverse=True)
        small = in_section and len([j_ for j_ in pool if tnorm_full[j_]]) <= 8
        if small:  # a small section: offer every paragraph in it, in document order
            cands = [j_ for j_ in pool if tnorm_full[j_]]
        else:
            cands = [j_ for _, j_ in scored[:3]]
        if not cands:
            return None
        labels = "ABCDEFGH"
        options = [{"id": labels[k], "section": _heading_of(j_), "sentence": ttext[j_].replace(OPAQUE, ""),
                    "paragraph_index": j_} for k, j_ in enumerate(cands)]
        changes = [{"kind": "insertion" if sg.kind == "ins" else "deletion", "text": sg.text.replace(OPAQUE, "")}
                   for sg in segs if sg.kind != "plain"]
        case = {"cr": name, "cr_section": cr_head, "cr_sentence": otext, "changes": changes,
                "options": [{k_: v_ for k_, v_ in o.items() if k_ != "paragraph_index"} for o in options]}
        ans = judge(case) or {"error": "no answer"}
        choice = ans.get("choice", "")
        allowed = {o["id"]: o["paragraph_index"] for o in options}
        rec = {"cr": name, "question": "Which target paragraph does this edit belong to?",
               "cr_section": cr_head, "cr_sentence": otext, "changes": changes,
               "options": case["options"] + [{"id": "NONE", "section": "", "sentence": "None of the candidates"}],
               "choice": choice or None, "reasoning": ans.get("reasoning", ""), "model": ans.get("model", ""),
               "outcome": ""}
        pick = None
        if ans.get("error"):
            rec["outcome"] = f"AI unavailable ({ans['error']}); the edit was not placed."
        elif choice in allowed:
            pick = allowed[choice]
            rec["outcome"] = ("Accepted: " if in_section else "Accepted (the CR's section was not found in the target, so the whole document was searched): ") + "the rules could not place this edit, so the AI chose the paragraph. The CR's own tracked text goes there; the AI wrote nothing."
        elif choice == "NONE":
            rec["outcome"] = "No candidate chosen: the edit was not placed and is listed as not applied."
        else:
            rec["choice"] = None
            rec["outcome"] = f"Rejected: “{choice}” is not one of the offered options; the edit was not placed."
        ai_decisions.append(rec)
        dec(name, "ai", _preview(otext), "AI chose " + (choice or "nothing"), rec["outcome"])
        return pick



    def _ai_place_diagram(g, name: str, cr_head: str) -> tuple[int, str] | None:
        """A new diagram the rules cannot place: ask the judge which target SECTION it belongs to. The answer must be
        one of the sections offered; diagrams.py still does the copying."""
        if judge is None or len(ai_decisions) >= 40:
            return None
        drawing = next((r_ for k_, el_ in g if k_ == "p" for r_ in el_.iter(q("r")) if diagrams.is_drawing_run(r_)), None)
        if drawing is None:
            return None
        label, _ = diagrams.classify(drawing)
        dp_ = next(drawing.iter(f"{{{diagrams.WP_NS}}}docPr"), None)
        alt = " ".join(x for x in ((dp_.get("descr") or "") if dp_ is not None else "", (dp_.get("name") or "") if dp_ is not None else "") if x).strip()
        around = _preview(" ".join(_visible_text(el_) for k_, el_ in g if k_ == "p").strip(), 200)
        key_s = _norm(f"{cr_head} {around}")
        scored = sorted(((difflib.SequenceMatcher(None, key_s, h_.text, autojunk=False).ratio(), h_) for h_ in theads if h_.text), key=lambda x: -x[0])
        cands = [h_ for r_, h_ in scored[:3] if r_ >= 0.2]
        if not cands:
            return None
        options, ends = [], {}
        for k_, h_ in enumerate(cands):
            end_ = _section_end(theads, h_, len(tparas)) - 1
            last_txt = next((ttext[j_].replace(OPAQUE, "") for j_ in range(end_, h_.idx, -1) if ttext[j_].strip()), "")
            options.append({"id": "ABC"[k_], "section": _preview(_visible_text(tparas[h_.idx]), 90), "sentence": _preview(last_txt, 160)})
            ends[options[-1]["id"]] = end_
        details = [{"kind": "diagram type", "text": label}] + ([{"kind": "alt text / name", "text": alt}] if alt else [])
        ans = judge({"kind": "diagram_placement", "cr": name, "cr_section": cr_head, "cr_sentence": around,
                     "changes": details, "options": options}) or {"error": "no answer"}
        choice = ans.get("choice", "")
        rec = {"cr": name, "kind": "diagram placement", "question": "Which target section does this diagram belong in?",
               "cr_section": cr_head, "cr_sentence": around, "changes": details,
               "options": options + [{"id": "NONE", "section": "", "sentence": "None of the candidates"}],
               "choice": choice or None, "reasoning": ans.get("reasoning", ""), "model": ans.get("model", ""), "outcome": ""}
        pick = None
        if ans.get("error"):
            rec["outcome"] = f"AI unavailable ({ans['error']}); the diagram was not placed."
        elif choice in ends:
            pick = ends[choice]
            rec["outcome"] = "Accepted: the rules engine inserted the diagram at the end of that section; diagrams.py copied it unchanged from the CR."
        elif choice == "NONE":
            rec["outcome"] = "No section chosen; the diagram was not placed."
        else:
            rec["choice"] = None
            rec["outcome"] = f"Rejected: “{choice}” is not one of the offered options; the diagram was not placed."
        ai_decisions.append(rec)
        dec(name, "ai", _preview(around) or label, "AI chose " + (choice or "nothing"), rec["outcome"])
        return (pick, f"AI-assisted choice: end of section “{next(o['section'] for o in options if o['id'] == choice)}”") if pick is not None else None

    def _match_in_section(otext: str, deleted: list[str], cr_head: str) -> int | None:
        """Fallback: find the paragraph inside the target section named by the CR's nearest heading."""
        if not cr_head.strip():
            return None
        num = _parse_number(cr_head)
        key = _norm(cr_head)
        h = next((x for x in theads if num and x.num == num), None) or next((x for x in theads if x.text == key), None)
        if h is None:
            return None
        rng = range(h.idx + 1, _section_end(theads, h, len(tparas)))
        key_t = _norm(otext)
        dels = [d for d in deleted if d.strip()]
        for i in rng:  # the deleted words are in exactly one paragraph of the section
            if dels and all(d in ttext[i] for d in dels):
                hits = [j for j in rng if all(d in ttext[j] for d in dels)]
                if len(hits) == 1:
                    return hits[0]
                break
        best, br = None, 0.6
        for i in rng:
            t = tnorm_full[i]
            if not t:
                continue
            r = difflib.SequenceMatcher(None, key_t, t, autojunk=False).ratio()
            if r > br:
                best, br = i, r
        return best

    def _place_group(g, cursor_at_start, cr_name, rep, out, last):
        first_p = next((el for k, el in g if k == "p" and _visible_text(el).strip()), None)
        head_el = first_p if first_p is not None and _heading_like(first_p, _visible_text(first_p)) else None
        number = _parse_number(_visible_text(head_el)) if head_el is not None else None
        after, method, why = None, "", ""
        by_num = {h.num: h for h in theads if h.num}

        def children_of(parent):
            end_ = _section_end(theads, parent, len(tparas))
            return [h for h in theads if h.num and parent.idx < h.idx < end_ and h.level == parent.level + 1]

        def by_numbering():
            """Place under the deepest existing ancestor: before the first child that sorts after
            the new number (so a '.1' becomes the first child), otherwise at the end of that parent."""
            for cut in range(len(number) - 1, 0, -1):
                anc = by_num.get(number[:cut])
                if anc is None:
                    continue
                label = ".".join(map(str, anc.num))
                later = [c for c in children_of(anc) if c.num > number]
                if later:
                    first = min(later, key=lambda c: c.num)
                    return first.idx - 1, f"first position before section {'.'.join(map(str, first.num))} under {label}"
                note = "" if cut == len(number) - 1 else f" (section {'.'.join(map(str, number[:-1]))} is not in the target)"
                return _section_end(theads, anc, len(tparas)) - 1, f"end of section {label}{note}"
            prev = [h for h in theads if h.num and h.num < number]
            if prev:
                h = max(prev, key=lambda x: x.num)
                return _section_end(theads, h, len(tparas)) - 1, f"after section {'.'.join(map(str, h.num))} (by numbering)"
            return None, ""

        if last.get("after") is not None and last.get("cursor") == cursor_at_start:
            # Nothing in the CR matched the target since the previous new block: it continues it.
            after, method = last["after"], "continues the previous new section"
        elif head_el is not None and number and len(number) > 1 and by_num.get(number[:-1]) is not None:
            after, method = by_numbering()          # parent found by number
        elif cursor_at_start >= 0:
            after, method = cursor_at_start, "CR neighbour"
        elif head_el is not None and number:
            after, method = by_numbering()          # fallback: no neighbouring paragraph matches
        if after is None:
            ai_pl = _ai_place_diagram(g, cr_name, cr_heading)
            if ai_pl is not None:
                after, method = ai_pl
        if after is None:
            why = ("No neighbouring paragraph in the CR matches the target and the section number "
                   "could not be placed." if head_el is not None else
                   "No neighbouring paragraph in the CR matches the target.")
        title = _preview(_visible_text(head_el), 100) if head_el is not None else _preview(_visible_text(first_p)) if first_p is not None else "table"
        if why:
            rep.unapplied.append(f"Could not place {'new section' if head_el is not None else 'new text'} “{title}”: {why}")
            dec(cr_name, "new section" if head_el is not None else "new text", title, "Not inserted", why)
            return
        dec(cr_name, "new section" if head_el is not None else "new text", title,
            f"Insert after “{next((_preview(ttext[j], 60) for j in range(after, -1, -1) if ttext[j].strip()), '')}”",
            {"CR neighbour": "The paragraph just before it in the CR matches this target paragraph.",
             "continues the previous new section": "Nothing in the CR matched the target since the previous new block, so it continues that block."}.get(method, method))
        last["after"], last["cursor"] = after, cursor_at_start
        out.append({"after": after, "items": g, "cr": cr_name, "method": method,
                    "heading": title if head_el is not None else None,
                    "number": ".".join(map(str, number)) if number else None})
        rep.applied += 1


    row_tail: dict[int, etree._Element] = {}

    def apply_row_insert(pl: dict, name: str) -> None:
        """Add the CR's inserted rows to the target table as real tracked rows (cells keep the target row's look)."""
        pl["done"] = True
        ref = pl["ref"]
        tail = row_tail.get(id(ref)) if pl["after"] else None
        for crow in pl["rows"]:
            a_, d_ = next((_item_author(p_) for p_ in crow.iter(q("p")) if _visible_text(p_).strip()), ("Unknown", ""))
            mk_cr = crow.find(f"{q('trPr')}/{q('ins')}")
            if mk_cr is not None and mk_cr.get(q("author")):
                a_, d_ = mk_cr.get(q("author")), mk_cr.get(q("date"), d_)
            tr_new = etree.Element(q("tr"))
            tpr = etree.SubElement(tr_new, q("trPr"))
            src_pr = ref.find(q("trPr"))
            if src_pr is not None:
                for ch in src_pr:
                    if etree.QName(ch).localname not in ("ins", "del", "trPrChange"):
                        tpr.append(copy.deepcopy(ch))
            mk = etree.SubElement(tpr, q("ins")); mk.set(q("id"), ids.next()); mk.set(q("author"), a_ or "Unknown")
            if d_:
                mk.set(q("date"), d_)
            for ctc, rtc in zip(crow.findall(q("tc")), ref.findall(q("tc"))):
                tc_new = etree.SubElement(tr_new, q("tc"))
                sp = rtc.find(q("tcPr"))
                tp = etree.SubElement(tc_new, q("tcPr"))
                if sp is not None:
                    for ch in sp:
                        if etree.QName(ch).localname not in ("cellIns", "cellDel", "cellMerge", "tcPrChange"):
                            tp.append(copy.deepcopy(ch))
                anchor_p = rtc.find(q("p"))
                if anchor_p is None:
                    anchor_p = ref.find(f".//{q('p')}")
                cps = [p_ for p_ in ctc.findall(q("p")) if _visible_text(p_).strip() or _has_drawing(p_)] or ctc.findall(q("p"))[:1]
                for cp_ in cps:
                    np_, note = build_new_paragraph(cp_, anchor_p, style_ids, style_rpr, ids, fallback_style="", facts=facts, cr_name=name, numbering=(target_numbered, cr_numbered_by.get(name, set())), dcx=dcx)
                    if note:
                        next(r for r in reports if r.name == name).unapplied.append(note)
                    tc_new.append(np_)
                if tc_new.find(q("p")) is None:
                    tc_new.append(etree.Element(q("p")))
            if pl["after"]:
                (tail if tail is not None else ref).addnext(tr_new)
                tail = tr_new
                row_tail[id(ref)] = tr_new
            else:
                ref.addprevious(tr_new)

    def apply_column_insert(pl: dict, name: str) -> None:
        tt, c = pl["tgt"], pl["col"]
        pl["done"] = True
        grid_el = pl["cr_tbl"].find(q("tblGrid"))
        final = [g.get(q("w")) for g in grid_el.findall(q("gridCol"))] if grid_el is not None else []
        tgrid = tt.find(q("tblGrid"))
        trows = tt.findall(q("tr"))
        first_p = trows[0].find(f".//{q('p')}")
        if len(final) == len(trows[0].findall(q("tc"))) + 1 and tgrid is not None:
            old = [g.get(q("w")) for g in tgrid.findall(q("gridCol"))]
            gcs = tgrid.findall(q("gridCol"))
            new_g = etree.Element(q("gridCol"))
            if c < len(gcs):
                gcs[c].addprevious(new_g)
            else:
                gcs[-1].addnext(new_g)
            for g_, w_ in zip(tgrid.findall(q("gridCol")), final):
                g_.set(q("w"), w_)
            chg = etree.SubElement(tgrid, q("tblGridChange")); chg.set(q("id"), ids.next())
            og = etree.SubElement(chg, q("tblGrid"))
            for w_ in old:
                etree.SubElement(og, q("gridCol")).set(q("w"), w_)
        width = final[c] if len(final) > c else "1800"
        for ri, (tr, crow) in enumerate(zip(trows, pl["rows"])):
            ctc = crow.findall(q("tc"))[c]
            a_, d_ = next((_item_author(p_) for p_ in ctc.findall(q("p")) if _visible_text(p_).strip()), ("Unknown", ""))
            tc_new = etree.Element(q("tc"))
            tp = etree.SubElement(tc_new, q("tcPr"))
            etree.SubElement(tp, q("tcW")).attrib.update({q("w"): width, q("type"): "dxa"})
            side = next((x for x in (tr.findall(q("tc"))[c - 1:c] if c > 0 else []) + tr.findall(q("tc"))[c:c + 1]), None)
            for tag in ("tcBorders", "shd", "tcMar", "vAlign"):
                src = side.find(f"{q('tcPr')}/{q(tag)}") if side is not None else None
                if src is not None:
                    tp.append(copy.deepcopy(src))
            mk = etree.SubElement(tp, q("cellIns")); mk.set(q("id"), ids.next()); mk.set(q("author"), a_)
            if d_:
                mk.set(q("date"), d_)
            cps = [p_ for p_ in ctc.findall(q("p")) if _visible_text(p_).strip()] or ctc.findall(q("p"))[:1]
            anchor_p = tr.find(f".//{q('p')}")
            for cp_ in cps:
                np_, note = build_new_paragraph(cp_, anchor_p if anchor_p is not None else first_p, style_ids, style_rpr, ids, fallback_style=cell_style, facts=facts, cr_name=name, numbering=(target_numbered, cr_numbered_by.get(name, set())), dcx=dcx)
                tc_new.append(np_)
            if tc_new.find(q("p")) is None:
                tc_new.append(etree.Element(q("p")))
            tcs = tr.findall(q("tc"))
            if c < len(tcs):
                tcs[c].addprevious(tc_new)
            else:
                tcs[-1].addnext(tc_new)
            if len(final) == len(tr.findall(q("tc"))):
                for tcx, w_ in zip(tr.findall(q("tc")), final):
                    w = tcx.find(f"{q('tcPr')}/{q('tcW')}")
                    if w is not None and tcx.find(f"{q('tcPr')}/{q('gridSpan')}") is None:
                        w.set(q("w"), w_); w.set(q("type"), "dxa")

    for name, data in change_requests:
        rep = CRReport(name)
        rule_ref = [""]  # which rule found the CR's current section (stamped on every change)
        rep.changes = _RuleList(rule_ref)
        reports.append(rep)
        try:
            cz = zipfile.ZipFile(io.BytesIO(data))
            croot = etree.fromstring(_read_member(cz, "word/document.xml"), _parser())
            rep.comments = _read_comments(cz)
        except Exception as exc:  # noqa: BLE001
            rep.unapplied.append(f"Could not read file: {exc}")
            continue

        cursor = -1
        authors: set[str] = set()
        cparas = list(croot.iter(q("p")))
        cr_corpora[name] = "\n".join(_visible_text(p_) for p_ in cparas)
        cr_numbered_by[name] = _numbered_styles(cz)
        _CLAUSE_PARENTS.set(_CLAUSE_PARENTS.get() | frozenset(_typed_clause_parents(cparas, tab_only=True)))
        dcx.register_cr(name, cz)
        numcopy.register_cr(name, cz)
        front_end = _front_page_end(cparas, index)
        boundary = cparas[front_end] if front_end < len(cparas) else None
        started = front_end == 0
        _reconcile(croot, cparas, front_end, rep, name, dec)
        if front_end > 0:
            dec(name, "front page", f"{front_end} paragraph(s) before “{_preview(_visible_text(boundary), 60) if boundary is not None else ''}”",
                "Ignored", "The CR body starts at its first heading that is in the target (or is tracked as inserted), "
                "or after the first page/section break. Nothing before it is read.")
        group: list[tuple[str, etree._Element]] = []
        group_cursor = -1
        last_group: dict = {}
        cr_heading = ""
        cr_clause = ""  # latest numbered paragraph/heading, e.g. "7.3.7\tVoid." (labels the changes under it)
        col_handled: dict[int, dict] = {}
        row_handled: dict[int, dict] = {}
        for rpl_ in plan_row_inserts(croot, root):
            for crow_ in rpl_["rows"]:
                for p_ in crow_.iter(q("p")):
                    row_handled[id(p_)] = rpl_
        if apply:
            for pl_ in plan_column_inserts(croot, root):
                for crow_ in pl_["rows"]:
                    for p_ in crow_.findall(q("tc"))[pl_["col"]].findall(q("p")):
                        col_handled[id(p_)] = pl_

        def flush_group():
            nonlocal group
            if not group:
                return
            g = [it for it in group]
            while g and g[-1][0] == "p" and not _has_content(g[-1][1]):
                g.pop()  # trailing blank lines are not part of the section
            group = []
            if not g:
                return
            for k_, el_ in g:
                if k_ == "p":
                    t_ = _visible_text(el_)
                    n_ = _parse_number(t_) if t_.strip() and _heading_like(el_, t_) else None
                    if n_:
                        new_heads.append({"number": n_, "title": t_.strip(), "cr": name,
                                          "author": _item_author(el_)[0]})
            units: list[tuple[tuple | None, list]] = [(None, [])]
            for it_ in g:
                num_ = None
                if it_[0] == "p":
                    t2_ = _visible_text(it_[1])
                    if t2_.strip() and _heading_like(it_[1], t2_):
                        num_ = _parse_number(t2_)
                if num_ is not None:
                    units.append((num_, []))
                units[-1][1].append(it_)
            for num_, items_ in units:
                if not items_:
                    continue
                if num_ is None:
                    while items_ and items_[-1][0] == "p" and not _has_content(items_[-1][1]):
                        items_.pop()
                    if items_:
                        _place_group(items_, group_cursor, name, rep, placed_groups, last_group)
                else:
                    numbered_units.append({"number": num_, "items": items_, "cr": name,
                                           "seq": len(numbered_units), "rep": rep})

        cr_items = _cr_items(croot, index)
        retyped: set[int] = set()
        later_texts: dict[str, int] = {}
        for pos_ in range(len(cr_items) - 1, -1, -1):
            k2_, p2_ = cr_items[pos_]
            if k2_ != "p":
                continue
            sg2_ = cr_segments(p2_)
            md2_ = p2_.find(f"{q('pPr')}/{q('rPr')}/{q('del')}") is not None
            ot2_ = _norm(orig_text(sg2_))
            if len(ot2_) < 12:
                continue
            all_del_ = bool(sg2_) and all(sg_.kind == "del" or not sg_.text.strip() for sg_ in sg2_)
            if md2_ and all_del_:
                if ot2_ in later_texts:
                    retyped.add(id(p2_))
            else:
                later_texts[ot2_] = pos_
        for kind_, cp in cr_items:
            if kind_ == "p" and id(cp) in retyped and started:
                dec(name, "deletion", _preview(orig_text(cr_segments(cp))), "Deletion cancelled",
                    "The CR deletes this paragraph and then types it again (same text) further down, so the paragraph stays in the draft. Any edit in the retyped copy is applied to it there.")
                continue
            if not started:
                if boundary is not None and (cp is boundary or any(x is boundary for x in cp.iter())):
                    started = True
                else:
                    continue  # front page: ignored completely

            rpl_ = row_handled.get(id(cp))
            if rpl_ is not None:
                if not rpl_["done"]:
                    rpl_["done"] = True
                    if apply:
                        apply_row_insert(rpl_, name)
                    dec(name, "table row", _preview(" | ".join(_cell_text(tc_, False) for tc_ in rpl_["rows"][0].findall(q("tc")))) or "new row",
                        "Added to the target table",
                        f"The CR inserts {len(rpl_['rows'])} row(s) into a table the target already has. They were added as real table rows "
                        f"{'after' if rpl_['after'] else 'before'} the row “{_preview(_row_key(rpl_['ref'], False)[0], 50)}”, as tracked insertions.")
                vt_ = _visible_text(cp)
                if vt_.strip():
                    a_, d_ = _item_author(cp)
                    authors.add(a_)
                    rep.changes.append({"cr": name, "kind": "ins", "author": a_, "date": d_, "text": vt_,
                                        "paragraph": "New table row", "section": cr_clause or cr_heading})
                    rep.insertions += 1
                continue

            pl_ = col_handled.get(id(cp))
            if pl_ is not None:
                if not pl_["done"]:
                    apply_column_insert(pl_, name)
                    dec(name, "table column", _preview(_cell_text(pl_["rows"][0].findall(q("tc"))[pl_["col"]], False)) or "new column",
                        "Added to the target table",
                        "The CR inserts a whole column into a table the target already has; it was added to that table, cell by cell, as a tracked insertion.")
                vt_ = _visible_text(cp)
                if vt_.strip():
                    a_, d_ = _item_author(cp)
                    authors.add(a_)
                    rep.changes.append({"cr": name, "kind": "ins", "author": a_, "date": d_, "text": vt_,
                                        "paragraph": "New table column", "section": cr_clause or cr_heading})
                    rep.insertions += 1
                continue

            if kind_ == "tbl":  # a whole inserted table belongs to the current / a new group
                if not group:
                    group_cursor = cursor
                group.append(("tbl", cp))
                for cell_p in cp.iter(q("p")):
                    txt = _visible_text(cell_p)
                    if txt.strip():
                        a_, d_ = _item_author(cell_p)
                        authors.add(a_)
                        rep.changes.append({"cr": name, "kind": "ins", "author": a_, "date": d_,
                                            "text": txt, "paragraph": "New table", "section": cr_clause or cr_heading})
                        rep.insertions += 1
                continue

            segs = cr_segments(cp)
            changed = any(s.kind != "plain" for s in segs)
            otext = orig_text(segs)
            visible = _visible_text(cp)
            if heading_style(cp) and (otext.strip() or visible.strip()):
                cr_heading = otext if otext.strip() else visible
                rule_ref[0] = "Heading style"
            elif _heading_like(cp, visible) and _parse_number(visible) and (otext.strip() or visible.strip()):
                # Fallback: not Heading-styled (e.g. bold "5.2.1 Title"), but it looks like a numbered heading.
                # A real Heading style above always wins because it is checked first.
                cr_heading = otext if otext.strip() else visible
                rule_ref[0] = "Numbered heading text (no Heading style)"
            if re.match(r"\s*(?:Annex\s+[A-Z]|[A-Z]?\d+)(?:\.\d+)*(?=[\s.)]|$)", visible):
                cr_clause = visible.replace(OPAQUE, "").strip()
            mark_ins = cp.find(f"{q('pPr')}/{q('rPr')}/{q('ins')}") is not None
            mark_del = cp.find(f"{q('pPr')}/{q('rPr')}/{q('del')}") is not None
            row_ins = _row_inserted(cp) is not None
            for sg in segs:
                if sg.kind != "plain" and sg.author:
                    authors.add(sg.author)

            # --- paragraph that is new in this CR (tracked) -----------------------------
            is_new = False
            forced_m = None
            if row_ins:
                is_new = True
            elif (mark_ins or changed) and not otext.strip() and (visible.strip() or mark_ins):
                is_new = True  # all content tracked-inserted
            elif mark_ins and otext.strip():
                # Mark is a tracked insertion but the text is plain: either an existing paragraph
                # that Word split (matches the target) or a new heading / cell (does not).
                near = _near_match(otext, cursor, tnorm_full)
                if near is not None:
                    cursor = near
                    dec(name, "existing text", _preview(otext), "Treated as existing text, not new",
                        f"Its paragraph mark is a tracked insertion but its text matches target paragraph “{_preview(ttext[near], 60)}”.")
                    if not changed:
                        flush_group()
                        continue
                    forced_m = near  # the paragraph exists: still apply the deletions/insertions tracked inside it
                else:
                    is_new = True

            if is_new:
                if not visible.strip() and not _has_drawing(cp) and not group:
                    continue  # stray blank inserted paragraph, not part of a new block
                if row_ins and not visible.strip() and not _has_drawing(cp):
                    continue
                if not group:
                    group_cursor = cursor
                group.append(("p", cp))
                a_, d_ = _item_author(cp)
                authors.add(a_)
                if visible.strip() or _has_drawing(cp):
                    rep.changes.append({
                        "cr": name, "kind": "ins", "author": a_, "date": d_,
                        "text": visible if visible.strip() else "[diagram]",
                        "paragraph": "New section" if heading_style(cp) else "New paragraph",
                        "section": visible if heading_style(cp) else (cr_clause or cr_heading),
                    })
                    rep.insertions += 1
                continue

            if not changed and not mark_del:
                if otext.strip():
                    m = _match(otext, index, tnorm_full, cursor, fuzzy=False)
                    if m is not None:
                        cursor = m
                        flush_group()  # back in existing text: the new block is over
                continue

            scope = ""
            win_ = None
            m = forced_m
            if m is None:
                win_ = _section_window(cr_heading)  # look inside the CR's own section first
                if win_ is not None:
                    m = _match(otext, index, tnorm_full, cursor, fuzzy=True, window=win_)
                    if m is not None:
                        scope = " in the CR's section"
                if m is None:
                    m = _match(otext, index, tnorm_full, cursor, fuzzy=True)  # fall back to the whole document
            how = "" if forced_m is None else "paragraph position (split paragraph)"
            if m is None and not _section_ambiguous(name, otext, segs, cr_heading):
                m = _match_in_section(otext, [sg.text for sg in segs if sg.kind == "del"], cr_heading)
                how = "section context"
            similar = None
            if m is None and group and visible.strip():
                # Is this really new text, or an edit to an existing paragraph we could not match safely?
                key_s = _norm(otext)
                best_r = 0.0
                for j_, t_ in enumerate(tnorm_full):
                    if not t_:
                        continue
                    sm_ = difflib.SequenceMatcher(None, key_s, t_, autojunk=False)
                    if sm_.real_quick_ratio() < 0.5 or sm_.quick_ratio() < 0.5:
                        continue
                    r_ = sm_.ratio()
                    if r_ > best_r:
                        best_r, similar = r_, j_
                if best_r < 0.5:
                    similar = None
            if m is None and (similar is not None or not group):
                picked = _ai_pick(name, otext, segs, cr_heading)
                if picked is not None:
                    m, how, similar = picked, "AI-assisted choice among candidates", None
            if m is None and group and similar is None:
                # Inside a new section and unlike anything in the target: it belongs to the new section.
                if visible.strip():
                    dec(name, "new text", _preview(visible), "Added to the new section above",
                        "A tracked paragraph that is not in the target, found inside a new section.")
                    group.append(("p", cp))
                    a_, d_ = _item_author(cp)
                    authors.add(a_)
                    rep.changes.append({"cr": name, "kind": "ins", "author": a_, "date": d_, "text": visible,
                                        "paragraph": "New paragraph", "section": cr_clause or cr_heading})
                continue
            if m is None and not otext.strip() and not visible.strip():
                rep.notes.append("A blank paragraph deleted in the CR was not removed from the draft (cosmetic).")
                dec(name, "deletion", "(blank paragraph)", "Not applied", "A blank paragraph cannot be located by its text; removing it is cosmetic only.")
                continue
            if m is None:
                if similar is not None:
                    rep.unapplied.append(f"Edit not applied: “{_preview(otext)}” looks like an edit to “{_preview(ttext[similar], 60)}” but the text differs too much to match safely.")
                    dec(name, "edit", _preview(otext), "Not applied",
                        f"It resembles existing paragraph “{_preview(ttext[similar], 60)}” but not closely enough to match safely. It was not added as new text.")
                else:
                    rep.unapplied.append(f"Paragraph not found in target (no matching text or section): “{_preview(otext)}”")
                    dec(name, "edit", _preview(otext), "Not applied", "No target paragraph matches its text, and the section named by the nearest CR heading did not contain it.")
                continue
            # Word splits one edit into many runs; for the review, join neighbouring pieces by the same author/date/kind
            # (a different author in the middle, e.g. one letter changed by someone else, stays a separate change).
            merged_ch: list[dict] = []
            for sg in segs:
                if sg.kind == "plain":
                    if sg.text.strip() and merged_ch:
                        merged_ch[-1]["_closed"] = True  # real unchanged text in between: do not join across it
                    continue
                who, day, txt_ = sg.author or "Unknown", (sg.date or "")[:10], sg.text.replace(OPAQUE, "")
                last = merged_ch[-1] if merged_ch else None
                if last and not last.get("_closed") and last["kind"] == sg.kind and last["author"] == who and last["date"][:10] == day:
                    last["text"] += txt_
                else:
                    merged_ch.append({"cr": name, "kind": sg.kind, "author": who, "date": sg.date, "text": txt_,
                                      "paragraph": _preview(otext or "".join(x.text for x in segs)),
                                      "section": cr_clause or cr_heading})
            meth = how or (("exact text match" if _norm(otext) == tnorm_full[m] else "close text match (at least 80% similar)")
                           + (scope or " in the whole document"))
            n_same = 0  # identical paragraphs the edit could equally belong to (same search area)
            if not how and _norm(otext) == tnorm_full[m]:
                same_ = index.get(_norm(otext), [])
                n_same = len([i for i in same_ if (win_ is None or not scope or i in win_)])
            for ch_ in merged_ch:
                ch_.pop("_closed", None)
                if n_same > 1:
                    ch_["duplicate_candidates"] = n_same
                ch_["target_rule"] = meth  # which rule located the place in the target
                ch_["target_section"] = _heading_of(m)
                ch_["target_paragraph"] = _preview(ttext[m].replace(OPAQUE, ""), 90)
                rep.changes.append(ch_)

            rep.insertions += sum(1 for sg in segs if sg.kind == "ins")
            rep.deletions += sum(1 for sg in segs if sg.kind == "del")

            flush_group()
            if how:
                rep.notes.append(f"Matched by {how}: “{_preview(otext)}” → “{_preview(ttext[m])}”")
            cursor = m
            ok, bad = _map_edits(edits_from_segments(segs, name), otext, ttext[m])
            if ok:
                fin_expect.setdefault(m, []).append((name, visible))
            for e in bad:
                rep.unapplied.append(f"Text differs from target, edit skipped near “{_preview(otext)}”")
                dec(name, "edit", _preview(ttext[m]), "Skipped", "The CR's text differs from the target around this edit, so its position cannot be mapped safely.")
            def find_clash(e):
                for o in accepted.get(m, []):
                    if o.cr == name:
                        continue
                    if (o.start, o.end, o.ins) == (e.start, e.end, e.ins):
                        return ("duplicate", o)
                    if e.is_del and o.is_del and e.start < o.end and o.start < e.end:
                        return ("overlap", o)
                    if (not e.is_del and not o.is_del and e.start == o.start) or \
                       (not e.is_del and o.is_del and o.start < e.start < o.end) or \
                       (e.is_del and not o.is_del and e.start < o.start < e.end):
                        return ("same-spot", o)
                return None

            clash_of = {id(e): find_clash(e) for e in ok}
            # If one half of a replacement loses an overlap to an earlier CR, drop the whole replacement.
            dropped_grp = {e.grp for e in ok if clash_of[id(e)] and clash_of[id(e)][0] == "overlap" and e.grp is not None}
            for e in ok:
                if e.ins and (e.author, e.ins) in existing_ins and not e.is_del:
                    continue  # already present in target
                clash = clash_of[id(e)]
                if e.grp in dropped_grp and not (clash and clash[0] == "overlap"):
                    o_ = next(clash_of[id(x)][1] for x in ok if x.grp == e.grp and clash_of[id(x)] and clash_of[id(x)][0] == "overlap")
                    rep.unapplied.append(f"Skipped “{_preview(e.ins, 40)}”: it belongs to a replacement whose deletion overlaps an edit from {o_.cr}.")
                    dec(name, "conflict", _preview(ttext[m]), "Skipped with its replacement",
                        f"Its paired deletion overlaps {o_.cr}, so the whole replacement is dropped rather than applied halfway.")
                    continue
                ctx = _preview(ttext[m])
                if clash:
                    kind, o = clash
                    dec(name, "conflict", ctx, {"duplicate": "Applied once", "overlap": "Later edit skipped", "same-spot": "Both applied"}[kind],
                        f"Clashes with {o.cr}: " + {"duplicate": "identical edit.", "overlap": "the deleted text overlaps; the earlier file wins.",
                                                    "same-spot": "both insert at the same place, kept in filename order."}[kind])
                    conflicts.append({
                        "type": kind, "paragraph": ctx,
                        "first": {"cr": o.cr, "author": o.author, "delete": o.deleted, "insert": o.ins},
                        "second": {"cr": e.cr, "author": e.author, "delete": e.deleted, "insert": e.ins},
                        "resolution": {
                            "duplicate": "Identical edit; applied once.",
                            "overlap": f"Kept the edit from {o.cr}; skipped the one from {e.cr}.",
                            "same-spot": "Both applied, in request order; please review.",
                        }[kind],
                    })
                    if kind != "same-spot":
                        if kind == "duplicate":
                            rep.applied += 1
                        else:
                            rep.unapplied.append(f"Conflicts with {o.cr}: “{_preview(e.deleted or e.ins)}”")
                        continue
                accepted.setdefault(m, []).append(e)
                rep.applied += 1
                dec(name, "edit", _preview(ttext[m], 70),
                    " ".join(x for x in (f"Delete “{_preview(e.deleted, 60)}”." if e.is_del else "", f"Insert “{_preview(e.ins, 60)}”." if e.ins else "") if x),
                    f"Paragraph found by {meth}; edit copied exactly as tracked by {e.author or 'Unknown'}."
                    + (f" Its position was {e.anchored}, because the CR's text around it differs slightly from the target." if e.anchored else ""))
            if mark_del and ok and all(e.is_del for e in ok) and sum(e.end - e.start for e in ok) == len(ttext[m]):
                a = next((s.author for s in segs if s.kind == "del"), "")
                d = next((s.date for s in segs if s.kind == "del"), "")
                para_del[m] = (a, d)
                dec(name, "deletion", _preview(ttext[m]), "Whole paragraph marked deleted",
                    "Every character is deleted in the CR and its paragraph mark is tracked as deleted.")
        flush_group()
        rep.authors = sorted(authors)

    # ---- Numbered new sections from ALL change requests, placed in one global numeric order ----
    def _successor(n):
        for h in theads:  # document order; annexes (no number) come after every numbered section
            if (h.num is not None and h.num > n) or h.num is None:
                return h
        return None

    plan_info = build_section_plan(theads, new_heads)
    for e_ in plan_info["errors"]:  # structural errors are reported under the CR that caused them
        r_ = next((r for r in reports if r.name == e_["cr"]), None)
        if r_ is not None and e_["message"] not in r_.unapplied:
            r_.unapplied.append(e_["message"])
    for w_ in plan_info["warnings"]:
        r_ = next((r for r in reports if w_.startswith(r.name + ":")), None)
        if r_ is not None and w_ not in r_.notes:
            r_.notes.append(w_)

    seen_sig: dict[str, dict] = {}
    unit_succ: list[tuple[dict, object]] = []
    for u in sorted(numbered_units, key=lambda u: (u["number"], u["seq"])):
        if _fmt_num(u["number"]) in plan_info["blocked"]:
            dec(u["cr"], "new section", _fmt_num(u["number"]), "Not inserted", plan_info["blocked"][_fmt_num(u["number"])] or "Its parent section chain has a gap.")
            continue  # parent chain has gaps: not placeable, reported as a structural error
        items = u["items"]
        while items and items[-1][0] == "p" and not _has_content(items[-1][1]):
            items.pop()
        texts = [_visible_text(el) if k == "p" else "".join(t.text or "" for t in el.iter(q("t"))) for k, el in items]
        sig = _norm(" ".join(texts))
        title = next((t.strip() for t in texts if t.strip()), "")
        if sig in seen_sig:
            conflicts.append({
                "type": "duplicate", "paragraph": _preview(title),
                "first": {"cr": seen_sig[sig]["cr"], "author": "", "insert": "same section"},
                "second": {"cr": u["cr"], "author": "", "insert": "same section"},
                "resolution": "Identical section; added once.",
            })
            u["rep"].applied += 1
            dec(u["cr"], "new section", _preview(title, 80), "Not inserted again", f"Identical to the section from {seen_sig[sig]['cr']}.")
            continue
        seen_sig[sig] = u
        succ = _successor(u["number"])
        after = succ.idx - 1 if succ is not None else len(tparas) - 1
        method = (f"numbering: before section {_fmt_num(succ.num) if succ.num else succ.text}, in order with all change requests"
                  if succ is not None else "numbering: after the last section")
        placed_groups.append({"after": after, "items": items, "cr": u["cr"], "method": method,
                              "heading": _preview(title, 100), "number": _fmt_num(u["number"])})
        unit_succ.append((placed_groups[-1], succ))
        dec(u["cr"], "new section", _preview(title, 80), "Insert " + method.replace("numbering: ", ""),
            f"Section {_fmt_num(u['number'])}: its parent chain exists, and it is ordered by section number across all change requests.")
        u["rep"].applied += 1

    # Final outline around the new sections (target headings + new ones, in merged order).
    merged: list[dict] = []
    for h in theads:
        for g_, sc in unit_succ:
            if sc is h:
                a_ = next((_item_author(el)[0] for _, el in g_["items"]), "Unknown")
                merged.append({"number": g_["number"], "title": g_["heading"], "source": "new", "cr": g_["cr"], "author": a_})
        merged.append({"number": _fmt_num(h.num) if h.num else "", "title": h.text, "source": "target", "cr": None, "author": None})
    for g_, sc in unit_succ:
        if sc is None:
            a_ = next((_item_author(el)[0] for _, el in g_["items"]), "Unknown")
            merged.append({"number": g_["number"], "title": g_["heading"], "source": "new", "cr": g_["cr"], "author": a_})
    keep = set()
    for i, m_ in enumerate(merged):
        if m_["source"] == "new":
            keep.update({max(0, i - 1), i, min(len(merged) - 1, i + 1)})
    final_order: list[list[dict]] = []
    prev_i = -2
    for i in sorted(keep):
        if i != prev_i + 1:
            final_order.append([])
        final_order[-1].append(merged[i])
        prev_i = i

    by_after: dict[int, list[dict]] = {}
    for g in placed_groups:
        by_after.setdefault(g["after"], []).append(g)
    for i, gs in by_after.items():
        if len({g["cr"] for g in gs}) > 1:
            conflicts.append({
                "type": "same-spot", "paragraph": _preview(ttext[i]),
                "first": {"cr": gs[0]["cr"], "insert": gs[0]["heading"] or "new text"},
                "second": {"cr": gs[1]["cr"], "insert": gs[1]["heading"] or "new text"},
                "resolution": "Both inserted at the same place, in request order; please review.",
            })

    # Tracked-inserted sections / text, for the report.
    added: list[dict] = []
    for g in placed_groups:
        lines, ntbl = [], 0
        for k, el in g["items"]:
            if k == "tbl":
                ntbl += 1
                lines.append("[table with " + str(len(el.findall(q("tr")))) + " rows]")
            elif _visible_text(el).strip():
                lines.append(_visible_text(el))
        a_ = next((_item_author(el)[0] for _, el in g["items"]), "Unknown")
        added.append({
            "cr": g["cr"], "kind": "new_section" if g["heading"] else "extra_text",
            "heading": g["heading"], "number": g["number"], "after": next((_preview(ttext[j]) for j in range(g["after"], -1, -1) if ttext[j].strip()), ""),
            "method": g["method"], "paragraphs": len([l for l in lines if not l.startswith("[table")]),
            "tables": ntbl, "author": a_, "text": lines[:400],
        })

    for m_, exp_ in fin_expect.items():
        edits_ = accepted.get(m_, [])
        if len(exp_) != 1 or not edits_ or any(e_.cr != exp_[0][0] for e_ in edits_):
            continue  # edited by several CRs: their combined wording cannot be compared with one CR's
        for e_, flag_ in _decide_space_trims(ttext[m_], edits_, exp_[0][1]):
            space_trims.append((e_.cr, _preview(ttext[m_], 60), "leading" if flag_ == "trim_lead" else "trailing"))
        extra, unresolved = _result_check(ttext[m_], edits_, exp_[0][1])
        if extra:
            first = edits_[0]
            runs_, start_ = [], None
            for off in extra:  # contiguous runs of characters
                if start_ is not None and off == runs_[-1][1]:
                    runs_[-1] = (runs_[-1][0], off + 1)
                else:
                    runs_.append((off, off + 1))
            for a_, b_ in runs_:
                edits_.append(Edit(a_, b_, "", None, first.author, first.date, first.cr, ttext[m_][a_:b_], grp=first.grp,
                                   anchored="the draft would have read differently from the CR's own wording here"))
                dec(first.cr, "result check", _preview(ttext[m_], 60), f"Also struck “{ttext[m_][a_:b_]}”",
                    "After applying the CR's edits the paragraph still had these extra characters next to the change, which the "
                    "CR's final wording does not have (for example an unstruck “m” in front of an inserted “M”).")
        for u_ in unresolved:
            result_mismatches.append({"cr": exp_[0][0], "paragraph": _preview(ttext[m_], 70), "draft": u_["draft"], "cr_wording": u_["cr"]})
            dec(exp_[0][0], "result check", _preview(ttext[m_], 60), "Differs from the CR", f"Draft reads “{u_['draft']}” but the CR's final wording reads “{u_['cr']}”.")

    buf = io.BytesIO()
    authors_all = sorted({c.author for ps in accepted.values() for c in ps} | {x["author"] for x in added})
    for i, edits in accepted.items():
        edits.sort(key=lambda e: (e.start, e.end))
        rebuild_paragraph(tparas[i], flat[i][0], edits, ids, dcx, _preview(ttext[i], 60), space_trims)
    for i, (a, d) in para_del.items():
        _mark_para_deleted(tparas[i], a, d, ids)

    tails: dict[int, etree._Element] = {}
    for g in placed_groups:
        ai = g["after"]
        anchor = tails.get(ai)
        if anchor is None:
            # New paragraphs the CR adds inside a table cell go inside the matching target cell (right after the
            # paragraph they follow), not after the whole table.
            in_cell = (tparas[ai].getparent() is not None and etree.QName(tparas[ai].getparent()).localname == "tc"
                       and all(k_ == "p" and el_.getparent() is not None and etree.QName(el_.getparent()).localname == "tc" for k_, el_ in g["items"]))
            anchor = tparas[ai] if in_cell else _block_anchor(tparas[ai], body_el)
        for k, el in g["items"]:
            if k == "tbl":
                new_el, notes = build_new_table(el, tparas[ai], style_ids, style_rpr, ids, text_width, table_style, cell_style, facts, g["cr"], (target_numbered, cr_numbered_by.get(g["cr"], set())), dcx)
                for n_ in notes:
                    next(r for r in reports if r.name == g["cr"]).unapplied.append(n_)
            else:
                new_el, note = build_new_paragraph(el, tparas[ai], style_ids, style_rpr, ids, facts=facts, cr_name=g["cr"], numbering=(target_numbered, cr_numbered_by.get(g["cr"], set())), dcx=dcx)
                if note:
                    next(r for r in reports if r.name == g["cr"]).unapplied.append(note)
            anchor.addnext(new_el)
            anchor = new_el
        tails[ai] = anchor

    verification = verify_draft(root, orig_ids, cr_corpora, target_corpus, block=True)
    format_check = check_inserted_formatting(root, orig_ids, looks)
    verification["result_mismatches"] = result_mismatches
    history = {"added": False, "reason": "not requested"}
    if draft_title:  # also in a preview, so the review screen can show the table; the preview never writes the file
        applied_crs = [r.name for r in reports if r.applied]
        history = add_history_table(root, ids, draft_title, target_name, applied_crs, datetime.now(timezone.utc))
        history["preview"] = not apply
        if apply and history["added"]:
            authors_all = sorted(set(authors_all) | {HISTORY_AUTHOR})
    if apply:
        out = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as oz:
            for info in tz.infolist():
                if info.filename == "word/document.xml":
                    payload = out
                elif info.filename == "word/_rels/document.xml.rels":
                    payload = dcx.patch_rels(_read_member(tz, info.filename))
                elif info.filename == "[Content_Types].xml":
                    payload = dcx.patch_content_types(_read_member(tz, info.filename))
                elif info.filename == "word/numbering.xml":
                    payload = numcopy.patch(_read_member(tz, info.filename))
                elif info.filename == "word/people.xml":
                    payload = _add_people(_read_member(tz, info.filename), authors_all)
                else:
                    payload = _read_member(tz, info.filename)
                oz.writestr(info, payload, compress_type=zipfile.ZIP_DEFLATED)
            for part_path, part_bytes in dcx.new_parts.items():  # parts copied from the change requests
                oz.writestr(part_path, part_bytes, compress_type=zipfile.ZIP_DEFLATED)

    for cr_, where_, side_ in space_trims:
        dec(cr_, "spacing", where_, "Left out a redundant space",
            f"The inserted text had a {side_} space, but the target already has a space there. The CR's final wording has a single space, so the extra one was not inserted.")

    # Diagrams: what was copied, and what needs a human look.
    for d_ in dcx.items:
        r_ = next((r for r in reports if r.name == d_["cr"]), None)
        dec(d_["cr"], "diagram", f"{d_['type']} near “{d_['where']}”",
            "Copied unchanged" if d_["status"] == "copied" else "Not copied",
            ("Copied byte for byte with its supporting parts (" + (", ".join(d_["parts"]) or "none needed") + "); relationship ids and content types were re-created for the draft."
             if d_["status"] == "copied" else " ".join(d_["notes"])))
        if r_ is not None:
            if d_["status"] != "copied":
                r_.unapplied.append(f"Diagram not copied ({d_['type']} near “{d_['where']}”): " + " ".join(d_["notes"]))
            elif d_["review"]:
                r_.notes.append(f"Diagram needs review ({d_['type']} near “{d_['where']}”): " + " ".join(d_["notes"]))

    # What the tool itself added beyond the change requests' words (formatting / structure / metadata).
    other: list[dict] = []
    seen_f: set[str] = set()
    for f_ in facts:
        key = f_["kind"] + f_["detail"]
        if key not in seen_f:
            seen_f.add(key)
            other.append(f_)
    if placed_groups or accepted:
        other.append({"cr": "", "kind": "formatting", "detail": "Fonts, sizes and colours of inserted text come from the target "
                      "(its most common run formatting for the paragraph style); the CR's own formatting is not copied."})
    copied = [d_ for d_ in dcx.items if d_["status"] == "copied"]
    if copied:
        other.append({"cr": "", "kind": "diagrams", "detail": f"{len(copied)} diagram(s) were copied unchanged from the change requests together with their supporting "
                      f"files. The copies were given new file names (prefix cr#_), new relationship ids and registered content types so they are valid in the draft. Nothing was redrawn."})
    if authors_all:
        other.append({"cr": "", "kind": "metadata", "detail": "Tracked-change authors were registered in the draft's reviewer list: " + ", ".join(authors_all) + "."})
    if history.get("added") and apply:
        other.append({"cr": "", "kind": "history table", "detail": f"A tracked table \u201c{HISTORY_TITLE}\u201d was added to the Document Management annex, formatted like the annex's existing history tables. It lists the draft title, today's date, the {len(history['additions'])} change request file(s) applied (in order) and the target file name. It is built from file names and the clock only."})
    elif apply and draft_title:
        other.append({"cr": "", "kind": "history table", "detail": f"The \u201c{HISTORY_TITLE}\u201d table was not added: {history.get('reason', 'unknown reason')}."})
    if format_check["off_target"]:
        other.append({"cr": "", "kind": "formatting", "detail": f"{len(format_check['off_target'])} inserted run(s) use a font or size the target does not use; see the formatting check."})
    bad_ins = [x for x in verification["not_verbatim"] if x["type"] == "insertion"]
    bad_del = [x for x in verification["not_verbatim"] if x["type"] == "deletion"]
    tool_added = {
        "text": bad_ins,
        "other": other,
        "statement": (
            "No text was inserted"
            if not verification["checked_insertions"] and not bad_ins else
            f"No wording was generated: all {verification['checked_insertions']} inserted pieces of text were found word for word in the change requests"
            if not bad_ins else
            f"{len(bad_ins)} of {verification['checked_insertions']} inserted pieces of text could NOT be found word for word in any change request "
            f"and {'were left out of the draft' if verification['blocked'] else 'need checking'}"
        ) + (
            f", and all {verification['checked_deletions']} deletions are word for word from the target." if not bad_del else
            f"; {len(bad_del)} of {verification['checked_deletions']} deletions are not word for word from the target."
        ) + (
            "" if not result_mismatches else
            f" {len(result_mismatches)} paragraph(s) do not read exactly like the CR's own final wording next to a change: see the list below."
        ),
    }

    by_author: dict[str, dict] = {}
    for r in reports:
        for c in r.changes:
            a = by_author.setdefault(c["author"], {"author": c["author"], "files": [], "insertions": 0, "deletions": 0})
            if c["cr"] not in a["files"]:
                a["files"].append(c["cr"])
            a["insertions" if c["kind"] == "ins" else "deletions"] += 1

    report = {
        "engine": {"version": ENGINE_VERSION, "loaded_at": ENGINE_LOADED_AT},
        "applied_to_draft": apply,
        "decisions": decisions,
        "diagrams": dcx.items,
        "verification": verification,
        "tool_added": tool_added,
        "added_sections": added,
        "section_plan": plan_info,
        "final_order": final_order,
        "authors": sorted(by_author.values(), key=lambda a: a["author"].lower()),
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "requests": [r.__dict__ for r in reports],
        "conflicts": conflicts,
        "ai_decisions": ai_decisions,
        "ambiguous_sections": ambiguous_sections,
        "history_table": history,
        "ai_use": {"used": bool(ai_decisions), "count": len(ai_decisions),
                   "statement": "No AI used on this occasion" if not ai_decisions else
                   f"AI was used {len(ai_decisions)} time{'s' if len(ai_decisions) != 1 else ''} in this merge"},
        "format_check": format_check,
        "totals": {
            "requests": len(reports),
            "applied": sum(r.applied for r in reports),
            "unapplied": sum(len(r.unapplied) for r in reports),
            "conflicts": len(conflicts),
            "ai_decisions": len(ai_decisions),
        },
    }
    return buf.getvalue(), report


HISTORY_TITLE = "Doc history - application of CR's"
HISTORY_AUTHOR = "Change Merger AI"
HISTORY_HEADERS = ["Version", "Date", "Additions", "Target"]


def _blk_text(el: etree._Element) -> str:
    return "".join(t.text or "" for t in el.iter(q("t"), q("delText"))).strip()


def _row_cells_text(tr: etree._Element) -> list[str]:
    return [_blk_text(tc).casefold() for tc in tr.findall(q("tc"))]


_DOCMAN_HEAD = re.compile(r"^(annex\b.*?)?[\s:.\-\u2013\u2014]*([0-9]+(\.[0-9]+)*\.?\s*)?document\s+management[\s:.]*$", re.I)


def _is_docman_heading(text: str) -> bool:
    """'Document Management' on its own, or after any 'Annex <anything>' label ('Annex E : ...', 'Annex 2 - ...', 'Annex AB.1: ...').
    Style does not matter: a heading or a plain paragraph both count."""
    return bool(_DOCMAN_HEAD.match(re.sub(r"\s+", " ", text.replace("\u00a0", " ")).strip()))


def _history_template(body: etree._Element):
    """Find the Document Management annex and an existing table in it to copy the look from.
    Returns (template table, block to insert after) or (None, reason)."""
    kids = list(body)
    heads = [i for i, k in enumerate(kids)
             if k.tag == q("p") and "toc" not in _pstyle(k).lower()
             and _is_docman_heading(_blk_text(k))]
    if not heads:
        return None, "the target has no \u201cDocument Management\u201d annex"
    start = heads[-1]
    annex_style = _pstyle(kids[start])
    end = len(kids)
    for j in range(start + 1, len(kids)):
        k = kids[j]
        if annex_style and k.tag == q("p") and _pstyle(k) == annex_style and re.match(r"annex\b", _blk_text(k), re.I):
            end = j
            break
    tbls = [k for k in kids[start + 1:end] if k.tag == q("tbl")]
    hist = [t for t in tbls if (t.find(q("tr")) is not None
            and {"version", "date"} <= set(_row_cells_text(t.find(q("tr")))))]
    pool = hist or tbls
    if not pool:
        return None, "the Document Management annex has no table to copy the format from"
    return pool[-1], None


def add_history_table(root: etree._Element, ids: "IdAlloc", version: str, target_name: str, applied: list[str], when: datetime) -> dict:
    """Add a tracked 'Doc history - application of CR's' table (Version, Date, Additions, Target) to the
    Document Management annex, formatted like the annex's existing history tables. Text comes from file names
    and the clock, never from the AI."""
    body = root.find(q("body"))
    if not applied:
        return {"added": False, "reason": "no change request was applied"}
    tmpl, why = _history_template(body)
    if tmpl is None:
        return {"added": False, "reason": why}
    date = when.strftime("%Y-%m-%dT%H:%M:%SZ")
    day = f"{when.day} {when.strftime('%B %Y')}"
    rows_t = tmpl.findall(q("tr"))
    head_tr = rows_t[0]
    data_tr = next((r for r in rows_t[1:] if r.find(q("tc")) is not None), head_tr)

    def tracked_par(proto_p, text: str, rpr_src) -> etree._Element:
        p = etree.Element(q("p"))
        ppr = copy.deepcopy(proto_p.find(q("pPr"))) if proto_p is not None and proto_p.find(q("pPr")) is not None else etree.Element(q("pPr"))
        mark_rpr = ppr.find(q("rPr"))
        if mark_rpr is None:
            mark_rpr = etree.SubElement(ppr, q("rPr"))
        for old in mark_rpr.findall(q("ins")):
            mark_rpr.remove(old)
        mk = etree.Element(q("ins")); mk.set(q("id"), ids.next()); mk.set(q("author"), HISTORY_AUTHOR); mk.set(q("date"), date)
        mark_rpr.insert(0, mk)
        p.append(ppr)
        ins = etree.SubElement(p, q("ins")); ins.set(q("id"), ids.next()); ins.set(q("author"), HISTORY_AUTHOR); ins.set(q("date"), date)
        r = etree.SubElement(ins, q("r"))
        if rpr_src is not None:
            r.append(copy.deepcopy(rpr_src))
        t = etree.SubElement(r, q("t")); t.text = text
        t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        return r.getparent().getparent()

    def proto_of(tr):
        tc = tr.find(q("tc"))
        p = tc.find(q("p")) if tc is not None else None
        rpr = None
        if p is not None:
            r0 = next(iter(p.iter(q("r"))), None)
            rpr = r0.find(q("rPr")) if r0 is not None else None
            if rpr is None:
                rpr = p.find(f"{q('pPr')}/{q('rPr')}")
                if rpr is not None:
                    rpr = copy.deepcopy(rpr)
                    for x in rpr.findall(q("ins")):
                        rpr.remove(x)
        return tc, p, rpr

    grid_total = sum(int(c.get(q("w"), "0") or 0) for c in tmpl.findall(f"{q('tblGrid')}/{q('gridCol')}")) or 9000
    shares = [0.27, 0.15, 0.33, 0.25]
    cols = [max(1, int(grid_total * s_)) for s_ in shares]
    cols[-1] += grid_total - sum(cols)

    tbl = etree.Element(q("tbl"))
    tpr = tmpl.find(q("tblPr"))
    tbl.append(copy.deepcopy(tpr) if tpr is not None else etree.Element(q("tblPr")))
    tw = tbl.find(q("tblPr")).find(q("tblW"))
    if tw is not None:
        tw.set(q("w"), str(grid_total)); tw.set(q("type"), "dxa")
    grid = etree.SubElement(tbl, q("tblGrid"))
    for c in cols:
        etree.SubElement(grid, q("gridCol")).set(q("w"), str(c))

    def make_row(src_tr, texts: list[list[str]], header: bool) -> etree._Element:
        tc0, p0, rpr0 = proto_of(src_tr)
        tr = etree.SubElement(tbl, q("tr"))
        trpr = etree.SubElement(tr, q("trPr"))
        if header:
            etree.SubElement(trpr, q("tblHeader"))
        mk = etree.SubElement(trpr, q("ins")); mk.set(q("id"), ids.next()); mk.set(q("author"), HISTORY_AUTHOR); mk.set(q("date"), date)
        for ci, lines in enumerate(texts):
            tc = etree.SubElement(tr, q("tc"))
            tcpr_src = tc0.find(q("tcPr")) if tc0 is not None else None
            tcpr = copy.deepcopy(tcpr_src) if tcpr_src is not None else etree.Element(q("tcPr"))
            for tag in ("gridSpan", "vMerge", "hMerge", "tcBorders"):
                for x in tcpr.findall(q(tag)):
                    tcpr.remove(x)
            w_ = tcpr.find(q("tcW"))
            if w_ is None:
                w_ = etree.Element(q("tcW")); tcpr.insert(0, w_)
            w_.set(q("w"), str(cols[ci])); w_.set(q("type"), "dxa")
            tc.append(tcpr)
            for line in lines:
                tc.append(tracked_par(p0, line, rpr0))
        return tr

    make_row(head_tr, [[h] for h in HISTORY_HEADERS], True)
    make_row(data_tr, [[version], [day], list(applied), [target_name]], False)

    # heading, copied from the annex's own sub-heading style
    kids = list(body)
    t_idx = kids.index(tmpl)
    head_proto = next((k for k in reversed(kids[:t_idx]) if k.tag == q("p") and _blk_text(k)), None)
    hp = tracked_par(head_proto, HISTORY_TITLE, None)
    hr = hp.find(f"{q('ins')}/{q('r')}")
    if head_proto is not None:
        r0 = next(iter(head_proto.iter(q("r"))), None)
        if r0 is not None and r0.find(q("rPr")) is not None:
            hr.insert(0, copy.deepcopy(r0.find(q("rPr"))))
    tmpl.addnext(hp)
    hp.addnext(tbl)
    return {"added": True, "title": HISTORY_TITLE, "version": version, "date": day, "additions": list(applied), "target": target_name}



def natural_key(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def read_cr_zip(data: bytes, max_files: int = 200) -> list[tuple[str, bytes]]:
    """Read .docx members from the zip in memory (nothing is written to disk)."""
    z = zipfile.ZipFile(io.BytesIO(data))
    names = [
        n for n in z.namelist()
        if n.lower().endswith(".docx") and not n.startswith("__MACOSX/")
        and not n.rsplit("/", 1)[-1].startswith("~$") and not n.endswith("/")
    ]
    names.sort(key=lambda n: natural_key(n.rsplit("/", 1)[-1]))
    if len(names) > max_files:
        raise ValueError(f"Too many change requests (max {max_files})")
    return [(n.rsplit("/", 1)[-1], _read_member(z, n)) for n in names]
