"""OOXML helpers for DOCX: footnotes, comments, numbering, hyperlinks, drawings and spans."""

from __future__ import annotations

import io
import re
import zipfile
from typing import Any, Final
from xml.etree.ElementTree import Element

from defusedxml import ElementTree as DefusedET

from .fidelity import FidelityReport

W_NS: Final[str] = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R_NS: Final[str] = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
WP_NS: Final[str] = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
A_NS: Final[str] = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
V_NS: Final[str] = "{urn:schemas-microsoft-com:vml}"
_UNSAFE_URL_RE: Final = re.compile(r"^\s*(?:javascript|vbscript|data):", re.IGNORECASE)


def local_tag(elem: Any) -> str:
    tag = str(getattr(elem, "tag", ""))
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def w_attr(elem: Any, name: str) -> str:
    attrs = getattr(elem, "attrib", {})
    val = attrs.get(f"{W_NS}{name}")
    if val is None:
        val = attrs.get(name)
    return str(val) if val is not None else ""


def inspect_docx_archive(
    data: bytes,
    report: FidelityReport | None,
) -> tuple[list[str], dict[str, dict[int, str]]]:
    """Read footnotes/endnotes, count comments/charts, and map `(numId -> ilvl -> numFmt)`."""
    notes: list[str] = []
    num_formats: dict[str, dict[int, str]] = {}
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = set(zf.namelist())

        # Charts count
        charts = sum(1 for n in names if n.startswith("word/charts/") and n.endswith(".xml"))
        if charts and report is not None:
            report.dropped_charts += charts

        # Comments count
        if "word/comments.xml" in names and report is not None:
            root = DefusedET.fromstring(zf.read("word/comments.xml"))
            comments = [el for el in root if local_tag(el) == "comment"]
            if comments:
                report.dropped_comments += len(comments)

        # Footnotes and endnotes
        for note_part, tag_name in (
            ("word/footnotes.xml", "footnote"),
            ("word/endnotes.xml", "endnote"),
        ):
            if note_part not in names:
                continue
            root = DefusedET.fromstring(zf.read(note_part))
            for note_el in root:
                if local_tag(note_el) != tag_name:
                    continue
                note_type = w_attr(note_el, "type")
                note_id = w_attr(note_el, "id")
                if note_type in ("separator", "continuationSeparator", "continuationNotice"):
                    continue
                if note_id.lstrip("-").isdigit() and int(note_id) <= 0:
                    continue
                text = _plain_element_text(note_el).strip()
                if text:
                    prefix = f"[{note_id}] " if note_id else ""
                    notes.append(f"{prefix}{text}")

        # Numbering formats (bullet vs ordered)
        if "word/numbering.xml" in names:
            num_formats = _parse_numbering(DefusedET.fromstring(zf.read("word/numbering.xml")))

    return notes, num_formats


def _parse_numbering(root: Element) -> dict[str, dict[int, str]]:
    abstract_map: dict[str, dict[int, str]] = {}
    num_to_abstract: dict[str, str] = {}
    for child in root:
        lt = local_tag(child)
        if lt == "abstractNum":
            abs_id = w_attr(child, "abstractNumId")
            lvls: dict[int, str] = {}
            for lvl in child:
                if local_tag(lvl) != "lvl":
                    continue
                try:
                    ilvl = int(w_attr(lvl, "ilvl") or "0")
                except ValueError:
                    ilvl = 0
                fmt = "bullet"
                for prop in lvl:
                    if local_tag(prop) == "numFmt":
                        fmt = w_attr(prop, "val") or "bullet"
                lvls[ilvl] = fmt
            if abs_id:
                abstract_map[abs_id] = lvls
        elif lt == "num":
            num_id = w_attr(child, "numId")
            for prop in child:
                if local_tag(prop) == "abstractNumId":
                    num_to_abstract[num_id] = w_attr(prop, "val")
    return {num_id: abstract_map.get(abs_id, {}) for num_id, abs_id in num_to_abstract.items()}


def _plain_element_text(elem: Any) -> str:
    """Extract text skipping deleted `<w:del>` subtrees."""
    parts: list[str] = []

    def walk(node: Any) -> None:
        lt = local_tag(node)
        if lt in ("del", "instrText"):
            return
        if lt == "t" and getattr(node, "text", None):
            parts.append(str(node.text))
            return
        if lt == "tab":
            parts.append("\t")
            return
        if lt in ("br", "cr"):
            parts.append("\n")
            return
        for ch in node:
            walk(ch)

    walk(elem)
    return "".join(parts)


def extract_paragraph_content(
    p_elem: Any,
    rels: dict[str, Any],
    report: FidelityReport | None,
) -> tuple[str, list[str], list[str], bool]:
    """Walk `<w:p>` returning `(text, figure_alts, textbox_texts, has_page_break)`.

    Preserves `<w:hyperlink>` external URLs as `label (url)`, extracts `<wp:docPr>` / VML
    image alt-text, extracts `<w:txbxContent>` text boxes, includes `<w:ins>` inserted runs,
    skips `<w:del>` deleted runs (counting revisions in `report.dropped_revisions`), and
    detects explicit page/section breaks.
    """
    text_parts: list[str] = []
    figures: list[str] = []
    textboxes: list[str] = []
    has_page_break = False

    def resolve_rel_url(r_id: str) -> str:
        if not r_id or r_id not in rels:
            return ""
        rel = rels[r_id]
        target = str(getattr(rel, "target_ref", "") or "").strip()
        if not target or _UNSAFE_URL_RE.match(target) or target.startswith("#"):
            return ""
        return target

    def walk_inline(node: Any) -> None:
        nonlocal has_page_break
        lt = local_tag(node)
        if lt == "del":
            if report is not None:
                report.dropped_revisions += 1
            return
        if lt == "ins":
            if report is not None:
                report.dropped_revisions += 1
            for ch in node:
                walk_inline(ch)
            return
        if lt == "pPr":
            for ch in node:
                if local_tag(ch) == "sectPr" or local_tag(ch) == "pageBreakBefore":
                    has_page_break = True
            return
        if lt == "br":
            br_type = w_attr(node, "type")
            if br_type == "page":
                has_page_break = True
            else:
                text_parts.append("\n")
            return
        if lt == "lastRenderedPageBreak":
            return
        if lt == "tab":
            text_parts.append("\t")
            return
        if lt == "t":
            if getattr(node, "text", None):
                text_parts.append(str(node.text))
            return
        if lt == "hyperlink":
            r_id = str(node.attrib.get(f"{R_NS}id") or node.attrib.get("id") or "")
            url = resolve_rel_url(r_id)
            start = len(text_parts)
            for ch in node:
                walk_inline(ch)
            label = "".join(text_parts[start:]).strip()
            if url and label and label != url:
                text_parts.append(f" ({url})")
            elif url and not label:
                text_parts.append(url)
            return
        if lt in ("drawing", "pict"):
            _collect_drawing_and_textbox(node, figures, textboxes, report)
            return
        for ch in node:
            walk_inline(ch)

    for child in p_elem:
        walk_inline(child)

    cleaned = "\n".join(line.rstrip() for line in "".join(text_parts).splitlines()).strip()
    return cleaned, figures, textboxes, has_page_break


def _collect_drawing_and_textbox(
    node: Any,
    figures: list[str],
    textboxes: list[str],
    report: FidelityReport | None,
) -> None:
    found_textbox = False
    found_blip = False
    alt_candidates: list[str] = []

    for sub in node.iter():
        lt = local_tag(sub)
        if lt == "txbxContent":
            found_textbox = True
            tb_paras: list[str] = []
            for p_sub in sub:
                if local_tag(p_sub) == "p":
                    pt = _plain_element_text(p_sub).strip()
                    if pt:
                        tb_paras.append(pt)
            if tb_paras:
                textboxes.append("\n".join(tb_paras))
        elif lt in ("blip", "imagedata"):
            found_blip = True
        elif lt == "docPr":
            descr = str(sub.attrib.get("descr") or sub.attrib.get("title") or "").strip()
            if descr:
                alt_candidates.append(descr)
        elif lt == "shape":
            alt = str(sub.attrib.get("alt") or sub.attrib.get("title") or "").strip()
            if alt:
                alt_candidates.append(alt)

    if found_blip and not found_textbox:
        if alt_candidates:
            figures.append(alt_candidates[0])
        elif report is not None:
            report.dropped_images += 1
