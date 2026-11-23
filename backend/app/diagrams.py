"""Copy diagrams (pictures, charts, SmartArt, shapes, embedded objects) from change requests into the draft.

A diagram in a .docx is a run in the paragraph XML that points, by relationship id, at separate parts in the
zip (an image, a chart plus its workbook, SmartArt data/layout parts, an embedded object...). Merging one means
copying the run AND every part it depends on, byte for byte, and re-linking them with relationship ids and
content types that are valid in the draft. Nothing is redrawn or re-created.

Anything the tool does not recognise is still copied the same generic way, but is listed for human review.
"""
from __future__ import annotations

import copy
import posixpath
import zipfile
from dataclasses import dataclass, field

from lxml import etree

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
LEGACY_RELID = "{urn:schemas-microsoft-com:office:office}relid"
MAX_PART = 100 * 1024 * 1024

# graphicData uri -> label. Known types are copied with confidence; anything else is flagged.
KNOWN_GRAPHICS = {
    "http://schemas.openxmlformats.org/drawingml/2006/picture": "picture",
    "http://schemas.openxmlformats.org/drawingml/2006/chart": "chart",
    "http://schemas.openxmlformats.org/drawingml/2006/diagram": "SmartArt diagram",
    "http://schemas.microsoft.com/office/word/2010/wordprocessingShape": "shape or text box",
    "http://schemas.microsoft.com/office/word/2010/wordprocessingGroup": "group of shapes",
    "http://schemas.microsoft.com/office/word/2010/wordprocessingCanvas": "drawing canvas",
    "http://schemas.openxmlformats.org/drawingml/2006/lockedCanvas": "locked canvas",
}


def _q(ns: str, tag: str) -> str:
    return f"{{{ns}}}{tag}"


def _local(el) -> str:
    return etree.QName(el).localname if isinstance(el.tag, str) else ""


def is_drawing_run(run: etree._Element) -> bool:
    """A run that carries a picture / chart / shape / object (not a field or footnote reference)."""
    return any(_local(c) in ("drawing", "pict", "object", "AlternateContent") for c in run)


def classify(run: etree._Element) -> tuple[str, bool]:
    """(label, recognised) for a drawing run."""
    uris = [g.get("uri", "") for g in run.iter(_q(A_NS, "graphicData"))]
    for u in uris:
        if u in KNOWN_GRAPHICS:
            return KNOWN_GRAPHICS[u], True
    if uris:
        return f"unrecognised drawing type ({uris[0].rsplit('/', 1)[-1] or uris[0]})", False
    for c in run.iter():
        n = _local(c)
        if n == "object":
            return "embedded object (OLE, e.g. Visio / Excel)", True
    if any(_local(c) == "imagedata" for c in run.iter()):
        return "legacy picture (VML)", True
    if any(_local(c) in ("shape", "group", "rect", "roundrect", "oval", "line", "polyline") for c in run.iter()):
        return "legacy drawing (VML)", True
    return "unrecognised drawing", False


@dataclass
class _Package:
    name: str
    idx: int
    zip: zipfile.ZipFile
    rels: dict[str, tuple[str, str, str]]  # rId -> (type, target, mode)
    defaults: dict[str, str]
    overrides: dict[str, str]


@dataclass
class DiagramCopier:
    target_zip: zipfile.ZipFile
    root: etree._Element
    items: list[dict] = field(default_factory=list)
    new_parts: dict[str, bytes] = field(default_factory=dict)
    doc_rels: list[tuple[str, str, str, str]] = field(default_factory=list)  # (rid, type, target, mode)
    ct_overrides: dict[str, str] = field(default_factory=dict)
    _pkgs: dict[str, _Package] = field(default_factory=dict)
    _part_map: dict[tuple[str, str], str] = field(default_factory=dict)
    _rid_map: dict[tuple[str, str], str] = field(default_factory=dict)
    _used_names: set[str] = field(default_factory=set)
    _next_rid: int = 0
    _next_docpr: int = 0

    def __post_init__(self):
        self._used_names = set(self.target_zip.namelist())
        ids = [int(v) for v in self.root.xpath("//wp:docPr/@id", namespaces={"wp": WP_NS}) if str(v).isdigit()]
        self._next_docpr = max(ids, default=0) + 1000

    # ------------------------------------------------------------------ setup
    def register_cr(self, name: str, cz: zipfile.ZipFile) -> None:
        rels: dict[str, tuple[str, str, str]] = {}
        if "word/_rels/document.xml.rels" in cz.namelist():
            root = etree.fromstring(cz.read("word/_rels/document.xml.rels"), etree.XMLParser(resolve_entities=False, no_network=True))
            for r in root:
                rels[r.get("Id", "")] = (r.get("Type", ""), r.get("Target", ""), r.get("TargetMode", "Internal"))
        defaults, overrides = {}, {}
        if "[Content_Types].xml" in cz.namelist():
            root = etree.fromstring(cz.read("[Content_Types].xml"), etree.XMLParser(resolve_entities=False, no_network=True))
            for c in root:
                if _local(c) == "Default":
                    defaults[c.get("Extension", "").lower()] = c.get("ContentType", "")
                elif _local(c) == "Override":
                    overrides[c.get("PartName", "")] = c.get("ContentType", "")
        self._pkgs[name] = _Package(name, len(self._pkgs) + 1, cz, rels, defaults, overrides)

    # ------------------------------------------------------------ part copying
    def _unique(self, path: str) -> str:
        d, b = posixpath.split(path)
        stem, dot, ext = b.rpartition(".")
        n, cand = 1, path
        while cand in self._used_names or cand in self.new_parts:
            n += 1
            cand = posixpath.join(d, f"{stem}_{n}{dot}{ext}" if dot else f"{b}_{n}")
        return cand

    def _copy_part(self, pkg: _Package, src: str) -> str:
        key = (pkg.name, src)
        if key in self._part_map:
            return self._part_map[key]
        info = pkg.zip.getinfo(src)  # KeyError if the CR is missing the part
        if info.file_size > MAX_PART:
            raise ValueError(f"{src} is too large to copy")
        data = pkg.zip.read(src)
        d, b = posixpath.split(src)
        new_path = self._unique(posixpath.join(d, f"cr{pkg.idx}_{b}"))
        self._part_map[key] = new_path
        self._used_names.add(new_path)
        self.new_parts[new_path] = data
        ct = pkg.overrides.get("/" + src) or pkg.defaults.get(src.rsplit(".", 1)[-1].lower() if "." in src else "", "")
        if ct:
            self.ct_overrides["/" + new_path] = ct
        rels_path = posixpath.join(d, "_rels", b + ".rels")
        if rels_path in pkg.zip.namelist():
            rroot = etree.fromstring(pkg.zip.read(rels_path), etree.XMLParser(resolve_entities=False, no_network=True))
            for r in rroot:
                if r.get("TargetMode") == "External":
                    continue
                tgt = r.get("Target", "")
                child = posixpath.normpath(tgt.lstrip("/") if tgt.startswith("/") else posixpath.join(d, tgt))
                try:
                    new_child = self._copy_part(pkg, child)
                except KeyError:
                    continue  # a dangling reference in the CR stays dangling; it is not ours to invent
                r.set("Target", posixpath.relpath(new_child, d))
            self.new_parts[posixpath.join(d, "_rels", posixpath.basename(new_path) + ".rels")] = etree.tostring(
                rroot, xml_declaration=True, encoding="UTF-8", standalone=True)
        return new_path

    def _new_rel(self, pkg: _Package, rid: str) -> str:
        key = (pkg.name, rid)
        if key in self._rid_map:
            return self._rid_map[key]
        rtype, target, mode = pkg.rels[rid]  # KeyError if the CR has no such relationship
        if mode == "External":
            new_target = target
        else:
            src = posixpath.normpath(target.lstrip("/") if target.startswith("/") else posixpath.join("word", target))
            new_target = posixpath.relpath(self._copy_part(pkg, src), "word")
        self._next_rid += 1
        new_id = f"rIdCR{self._next_rid}"
        self.doc_rels.append((new_id, rtype, new_target, mode))
        self._rid_map[key] = new_id
        return new_id

    # --------------------------------------------------------------- the copy
    def copy_run(self, run: etree._Element, cr_name: str, ids, where: str) -> etree._Element | None:
        """Return a copy of the drawing run with its parts copied and re-linked, or None if it cannot be copied."""
        label, recognised = classify(run)
        item = {"cr": cr_name, "type": label, "recognised": recognised, "where": where, "parts": [],
                "status": "copied", "review": not recognised, "notes": []}
        pkg = self._pkgs.get(cr_name)
        if pkg is None:
            item.update(status="not copied", review=True)
            item["notes"].append("The change request file was not available to copy from.")
            self.items.append(item)
            return None
        new_run = copy.deepcopy(run)
        before = set(self.new_parts)
        try:
            for el in new_run.iter():
                for attr, val in list(el.attrib.items()):
                    if (attr.startswith(f"{{{R_NS}}}") or attr == LEGACY_RELID) and val:
                        el.set(attr, self._new_rel(pkg, val))
        except KeyError as exc:
            item.update(status="not copied", review=True)
            item["notes"].append(f"The diagram points at {exc.args[0]!s}, which is not in the change request, so nothing was copied.")
            self.items.append(item)
            return None
        except ValueError as exc:
            item.update(status="not copied", review=True)
            item["notes"].append(str(exc))
            self.items.append(item)
            return None
        for dp in new_run.iter(_q(WP_NS, "docPr")):  # drawing ids must be unique in the draft
            self._next_docpr += 1
            dp.set("id", str(self._next_docpr))
        tracked = False
        for el in new_run.iter(_q(W, "ins"), _q(W, "del")):  # tracked changes inside text boxes keep their author
            el.set(_q(W, "id"), ids.next())
            tracked = True
        item["parts"] = sorted(p for p in self.new_parts if p not in before and "/_rels/" not in p)
        if tracked:
            item["review"] = True
            item["notes"].append("It contains tracked changes inside the diagram (for example text in a box). They were copied as they appear in the CR; please check them.")
        if not recognised:
            item["notes"].append("This kind of diagram is not one the tool knows. Its parts were copied unchanged, but it needs a human check.")
        if label in ("chart", "embedded object (OLE, e.g. Visio / Excel)", "SmartArt diagram") and not item["parts"]:
            item["review"] = True
            item["notes"].append("No supporting parts were found for this diagram; it may not display.")
        self.items.append(item)
        return new_run

    # ----------------------------------------------------------- writing out
    def patch_rels(self, xml: bytes) -> bytes:
        if not self.doc_rels:
            return xml
        root = etree.fromstring(xml, etree.XMLParser(resolve_entities=False, no_network=True))
        for rid, rtype, target, mode in self.doc_rels:
            r = etree.SubElement(root, _q(PKG_REL, "Relationship"))
            r.set("Id", rid)
            r.set("Type", rtype)
            r.set("Target", target)
            if mode == "External":
                r.set("TargetMode", "External")
        return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)

    def patch_content_types(self, xml: bytes) -> bytes:
        if not self.ct_overrides:
            return xml
        root = etree.fromstring(xml, etree.XMLParser(resolve_entities=False, no_network=True))
        have = {c.get("PartName") for c in root if _local(c) == "Override"}
        for part, ct in self.ct_overrides.items():
            if part not in have:
                o = etree.SubElement(root, _q(CT_NS, "Override"))
                o.set("PartName", part)
                o.set("ContentType", ct)
        return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
