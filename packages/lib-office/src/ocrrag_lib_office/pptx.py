"""PPTX slide-deck extractor using `check_zip_bomb` and `defusedxml` (zero extra deps)."""

from __future__ import annotations

import io
import posixpath
import re
import zipfile
from typing import Final
from xml.etree.ElementTree import Element

from defusedxml import ElementTree as DefusedET
from ocrrag_core import Block, BlockType, Page, PermanentError, TableCell, TableData, TableRow

from .fidelity import FidelityReport
from .security import check_zip_bomb

MAX_PPTX_SLIDES: Final[int] = 500
_SLIDE_NUM_RE: Final = re.compile(r"slide(\d+)\.xml$")


def _local(el: Element) -> str:
    return el.tag.rsplit("}", 1)[-1] if "}" in el.tag else el.tag


def _resolve_target(base_part: str, target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    base_dir = posixpath.dirname(base_part)
    return posixpath.normpath(posixpath.join(base_dir, target))


def _ordered_slide_paths(zf: zipfile.ZipFile) -> list[str]:
    names = set(zf.namelist())
    if "ppt/presentation.xml" in names and "ppt/_rels/presentation.xml.rels" in names:
        rels_root = DefusedET.fromstring(zf.read("ppt/_rels/presentation.xml.rels"))
        rel_map: dict[str, str] = {}
        for rel in rels_root:
            if _local(rel) == "Relationship":
                r_id = rel.attrib.get("Id", "")
                target = rel.attrib.get("Target", "")
                if r_id and target:
                    rel_map[r_id] = _resolve_target("ppt/presentation.xml", target)

        pres_root = DefusedET.fromstring(zf.read("ppt/presentation.xml"))
        ordered: list[str] = []
        for el in pres_root.iter():
            if _local(el) == "sldId":
                for k, v in el.attrib.items():
                    if k.endswith("id") and k != "id" and v in rel_map and rel_map[v] in names:
                        ordered.append(rel_map[v])
        if ordered:
            return ordered

    slides = [n for n in names if n.startswith("ppt/slides/slide") and n.endswith(".xml")]
    return sorted(
        slides,
        key=lambda p: int(m.group(1)) if (m := _SLIDE_NUM_RE.search(p)) else 0,
    )


def _slide_notes_path(zf: zipfile.ZipFile, slide_path: str) -> str:
    rels_path = posixpath.join(
        posixpath.dirname(slide_path), "_rels", f"{posixpath.basename(slide_path)}.rels"
    )
    if rels_path not in zf.namelist():
        return ""
    rels_root = DefusedET.fromstring(zf.read(rels_path))
    for rel in rels_root:
        if _local(rel) == "Relationship" and "notesSlide" in rel.attrib.get("Type", ""):
            target = rel.attrib.get("Target", "")
            resolved = _resolve_target(slide_path, target)
            if resolved in zf.namelist():
                return resolved
    return ""


def _drawing_paragraph_text(p_el: Element) -> tuple[str, bool, int]:
    """Return `(text, is_list, indent_level)` for a DrawingML `<a:p>` paragraph."""
    runs: list[str] = []
    is_list = False
    lvl = 0
    for ch in p_el:
        lt = _local(ch)
        if lt == "pPr":
            raw_lvl = ch.attrib.get("lvl", "0")
            if raw_lvl.isdigit():
                lvl = min(int(raw_lvl), 6)
            for pr in ch:
                if _local(pr) in ("buChar", "buAutoNum"):
                    is_list = True
        elif lt in ("r", "fld"):
            for sub in ch:
                if _local(sub) == "t" and sub.text:
                    runs.append(sub.text)
        elif lt == "br":
            runs.append("\n")
    return "".join(runs).strip(), is_list, lvl


def _parse_pptx_table(tbl_el: Element) -> TableData | None:
    tr_elems = [ch for ch in tbl_el if _local(ch) == "tr"]
    rows: list[TableRow] = []
    for r_idx, tr in enumerate(tr_elems):
        cells: list[TableCell] = []
        for tc in tr:
            if _local(tc) != "tc":
                continue
            if tc.attrib.get("hMerge") == "1" or tc.attrib.get("vMerge") == "1":
                continue
            colspan = (
                int(tc.attrib.get("gridSpan", "1"))
                if tc.attrib.get("gridSpan", "").isdigit()
                else 1
            )
            rowspan = (
                int(tc.attrib.get("rowSpan", "1")) if tc.attrib.get("rowSpan", "").isdigit() else 1
            )
            paras: list[str] = []
            for sub in tc.iter():
                if _local(sub) == "p":
                    txt, _, _ = _drawing_paragraph_text(sub)
                    if txt:
                        paras.append(txt)
            cells.append(
                TableCell(
                    text="\n".join(paras).strip(),
                    colspan=max(1, colspan),
                    rowspan=max(1, rowspan),
                    header=(r_idx == 0 and len(tr_elems) >= 2),
                )
            )
        if cells and any(c.text for c in cells):
            rows.append(TableRow(cells=tuple(cells)))
    return TableData(rows=tuple(rows)) if rows else None


def parse_pptx(
    data: bytes,
    doc_id: str,
    report: FidelityReport | None = None,
) -> list[Page]:
    """Parse PPTX bytes into one ordered `Page` per slide, including tables and speaker notes."""
    check_zip_bomb(data)
    pages: list[Page] = []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        slide_paths = _ordered_slide_paths(zf)
        if len(slide_paths) > MAX_PPTX_SLIDES:
            raise PermanentError(
                f"PPTX slide limit exceeded: {len(slide_paths)} > {MAX_PPTX_SLIDES}"
            )

        charts = sum(
            1 for n in zf.namelist() if n.startswith("ppt/charts/chart") and n.endswith(".xml")
        )
        if charts and report is not None:
            report.dropped_charts += charts

        for p_idx, slide_path in enumerate(slide_paths):
            root = DefusedET.fromstring(zf.read(slide_path))
            blocks: list[Block] = []
            b_idx = 0

            def emit(kind: BlockType, txt: str, tables: tuple[TableData, ...] = ()) -> None:
                nonlocal b_idx
                blocks.append(  # noqa: B023
                    Block(
                        id=f"{doc_id}-p{p_idx}-b{b_idx}",  # noqa: B023
                        type=kind,
                        text=txt,
                        tables=tables,
                    )
                )
                b_idx += 1

            for el in root.iter():
                lt = _local(el)
                if lt == "sp":
                    is_title = False
                    for ph in el.iter():
                        if _local(ph) == "ph" and ph.attrib.get("type") in (
                            "title",
                            "ctrTitle",
                            "subTitle",
                        ):
                            is_title = True
                            break
                    list_buf: list[str] = []
                    for tx in el:
                        if _local(tx) != "txBody":
                            continue
                        for p_el in tx:
                            if _local(p_el) != "p":
                                continue
                            txt, is_list, lvl = _drawing_paragraph_text(p_el)
                            if not txt:
                                continue
                            if is_title:
                                if list_buf:
                                    emit("list", "\n".join(list_buf))
                                    list_buf.clear()
                                emit("title", txt)
                            elif is_list or lvl > 0:
                                list_buf.append(f"{'  ' * lvl}- {txt}")
                            else:
                                if list_buf:
                                    emit("list", "\n".join(list_buf))
                                    list_buf.clear()
                                emit("text", txt)
                    if list_buf:
                        emit("list", "\n".join(list_buf))
                elif lt == "tbl":
                    td = _parse_pptx_table(el)
                    if td is not None:
                        emit("table", td.text(), tables=(td,))
                elif lt == "pic":
                    descr = ""
                    for sub in el.iter():
                        if _local(sub) == "cNvPr":
                            descr = str(sub.attrib.get("descr") or "").strip()
                            if descr:
                                break
                    if descr:
                        emit("figure", descr)
                    elif report is not None:
                        report.dropped_images += 1

            notes_path = _slide_notes_path(zf, slide_path)
            if notes_path:
                notes_root = DefusedET.fromstring(zf.read(notes_path))
                note_lines: list[str] = []
                for sp in notes_root.iter():
                    if _local(sp) != "sp":
                        continue
                    # Skip slide-number placeholder in notes
                    if any(
                        _local(ph) == "ph" and ph.attrib.get("type") in ("sldNum", "sldImg")
                        for ph in sp.iter()
                    ):
                        continue
                    for p_el in sp.iter():
                        if _local(p_el) == "p":
                            txt, _, _ = _drawing_paragraph_text(p_el)
                            if txt:
                                note_lines.append(txt)
                if note_lines:
                    emit("footnote", "\n".join(note_lines))

            pages.append(Page(index=p_idx, ordered=True, blocks=tuple(blocks)))

    if not pages:
        return [Page(index=0, ordered=True, blocks=())]
    return pages
