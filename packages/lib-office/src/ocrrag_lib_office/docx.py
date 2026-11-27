"""DOCX parser: RU/EN styles, lists, headers/footers, footnotes, links, figures, rowspan/colspan."""

from __future__ import annotations

import io
import re
from typing import Any, Final

import docx
from docx.text.paragraph import Paragraph
from ocrrag_core import Block, BlockType, Page, PermanentError, TableCell, TableData, TableRow

from .docx_xml import (
    extract_paragraph_content,
    inspect_docx_archive,
    local_tag,
    w_attr,
)
from .fidelity import FidelityReport
from .security import check_zip_bomb

MAX_DOCX_BLOCKS: Final[int] = 50_000
_HEADING_TOKENS: Final[tuple[str, ...]] = (
    "heading",
    "title",
    "subtitle",
    "заголовок",
    "название",
    "подзаголовок",
    "zagolovok",
    "nazvanie",
    "podzagolovok",
)
_LIST_TOKENS: Final[tuple[str, ...]] = (
    "list",
    "bullet",
    "список",
    "маркирован",
    "нумерован",
    "spisok",
    "markirov",
    "numerov",
)
_HEADING_ID_PREFIXES: Final[tuple[str, ...]] = (
    "heading",
    "title",
    "subtitle",
    "заголовок",
    "zagolovok",
    "nazvanie",
)
_LIST_ID_PREFIXES: Final[tuple[str, ...]] = ("list", "список", "spisok")
_TOP_SECTION_RE: Final = re.compile(
    r"^(?:(?:Раздел|Глава|Статья|Приложение|Section|Chapter)\s+\d+\.?|\d+\.)\s+[А-ЯЁA-Z]"
)
_SUB_SECTION_RE: Final = re.compile(r"^\d+(?:\.\d+)+\.?\s+[А-ЯЁA-Z]")
_MAX_HEADING_CHARS: Final[int] = 140
_UNPAGED_SPLIT_MIN_BLOCKS: Final[int] = 50
_UNPAGED_SPLIT_MIN_SECTIONS: Final[int] = 3


def _is_bold_paragraph(p: Paragraph) -> bool:
    """Return True when paragraph has non-empty runs and every non-empty run is bold."""
    runs = [r for r in p.runs if r.text and r.text.strip()]
    return bool(runs) and all(bool(r.bold) for r in runs)


def _is_normal_heading(
    p: Paragraph,
    text: str,
    *,
    is_first_body_para: bool,
    multi_para_doc: bool,
) -> tuple[bool, bool]:
    """Detect headings authored in `Normal` style; returns `(is_title, is_top_section)`."""
    clean = text.strip()
    if (
        not clean
        or "\n" in clean
        or len(clean) > _MAX_HEADING_CHARS
        or clean.endswith((".", ";", ",", ":"))
    ):
        return False, False
    if _TOP_SECTION_RE.match(clean):
        return True, True
    all_bold = _is_bold_paragraph(p)
    if all_bold and ((is_first_body_para and multi_para_doc) or bool(_SUB_SECTION_RE.match(clean))):
        return True, False
    return False, False


def _style_names_by_id(doc: Any) -> dict[str, str]:
    """Map lowercase `w:styleId` -> lowercase `w:name` from the styles part."""
    names: dict[str, str] = {}
    styles_el = getattr(getattr(doc, "styles", None), "element", None)
    if styles_el is None:
        return names
    for style_el in styles_el:
        if local_tag(style_el) != "style":
            continue
        sid = w_attr(style_el, "styleId").lower()
        if not sid:
            continue
        for sub in style_el:
            if local_tag(sub) == "name":
                nm = w_attr(sub, "val").lower()
                if nm:
                    names[sid] = nm
                break
    return names


def _raw_style_id(p: Paragraph) -> str:
    """Read `w:pStyle/@w:val` straight from paragraph properties.

    `p.style` resolves unknown styleIds to Normal, which hides custom and
    transliterated styleIds (e.g. `Zagolovok1`), so the raw value wins.
    """
    p_pr = getattr(p._p, "pPr", None)
    if p_pr is None:
        return ""
    for child in p_pr:
        if local_tag(child) == "pStyle":
            return w_attr(child, "val").lower()
    return ""


def _classify_paragraph(
    p: Paragraph,
    num_formats: dict[str, dict[int, str]],
    ordered_counters: dict[tuple[str, int], int],
    style_names: dict[str, str] | None = None,
) -> tuple[BlockType, str]:
    """Classify paragraph into `title` / `list` / `text` and return optional list prefix."""
    try:
        style = p.style
    except (KeyError, ValueError, AttributeError):
        style = None
    raw_id = _raw_style_id(p)
    style_id = raw_id or ((style.style_id or "").lower() if style else "")
    if style_names and style_id in style_names:
        style_name = style_names[style_id]
    else:
        style_name = (style.name or "").lower() if style else ""

    # Check explicit outlineLvl on paragraph properties
    has_outline = False
    num_id = ""
    ilvl = 0
    has_num_pr = False
    p_pr = getattr(p._p, "pPr", None)
    if p_pr is not None:
        for child in p_pr:
            lt = local_tag(child)
            if lt == "outlineLvl":
                val = w_attr(child, "val")
                if val.isdigit() and int(val) < 9:
                    has_outline = True
            elif lt == "numPr":
                has_num_pr = True
                for np_ch in child:
                    np_lt = local_tag(np_ch)
                    if np_lt == "numId":
                        num_id = w_attr(np_ch, "val")
                    elif np_lt == "ilvl":
                        raw_lvl = w_attr(np_ch, "val")
                        if raw_lvl.isdigit():
                            ilvl = min(int(raw_lvl), 8)

    if (
        has_outline
        or style_id.startswith(_HEADING_ID_PREFIXES)
        or any(tok in style_name for tok in _HEADING_TOKENS)
    ):
        return "title", ""

    is_list_style = style_id.startswith(_LIST_ID_PREFIXES) or any(
        tok in style_name for tok in _LIST_TOKENS
    )
    if (has_num_pr and num_id != "0") or is_list_style:
        fmt = num_formats.get(num_id, {}).get(ilvl, "bullet")
        indent = "  " * ilvl
        if fmt not in ("bullet", "none", ""):
            key = (num_id or "default", ilvl)
            next_val = ordered_counters.get(key, 0) + 1
            ordered_counters[key] = next_val
            return "list", f"{indent}{next_val}. "
        return "list", f"{indent}- " if ilvl > 0 else ""

    return "text", ""


def _parse_ooxml_table(
    tbl_elem: Any,
    rels: dict[str, Any],
    report: FidelityReport | None,
) -> tuple[TableData | None, list[TableData]]:
    """Parse `<w:tbl>` handling `gridSpan` (`colspan`), `vMerge` (`rowspan`) and nested tables."""
    nested_tables: list[TableData] = []
    tr_elems = [ch for ch in tbl_elem if local_tag(ch) == "tr"]
    if not tr_elems:
        return None, nested_tables

    # First pass: collect grid cells per row with `(col_start, colspan, vmerge_mode, text, is_hdr)`
    # `vmerge_mode`: None | "restart" | "continue"
    parsed_grid: list[list[dict[str, Any]]] = []
    any_explicit_header = False
    for tr in tr_elems:
        is_row_hdr = False
        for tr_ch in tr:
            if local_tag(tr_ch) == "trPr" and any(local_tag(p) == "tblHeader" for p in tr_ch):
                is_row_hdr = True
                any_explicit_header = True

        col_cursor = 0
        row_items: list[dict[str, Any]] = []
        for tc in tr:
            if local_tag(tc) != "tc":
                continue
            colspan = 1
            vmerge: str | None = None
            cell_paras: list[str] = []
            for tc_ch in tc:
                lt = local_tag(tc_ch)
                if lt == "tcPr":
                    for pr in tc_ch:
                        pr_lt = local_tag(pr)
                        if pr_lt == "gridSpan":
                            val = w_attr(pr, "val")
                            if val.isdigit():
                                colspan = max(1, int(val))
                        elif pr_lt == "vMerge":
                            vm_val = w_attr(pr, "val")
                            vmerge = "restart" if vm_val == "restart" else "continue"
                elif lt == "p":
                    txt, figs, tbs, _ = extract_paragraph_content(tc_ch, rels, report)
                    for part in (txt, *figs, *tbs):
                        if part:
                            cell_paras.append(part)
                elif lt == "tbl":
                    sub_td, deeper = _parse_ooxml_table(tc_ch, rels, report)
                    if sub_td is not None:
                        nested_tables.append(sub_td)
                    nested_tables.extend(deeper)

            row_items.append(
                {
                    "col": col_cursor,
                    "colspan": colspan,
                    "rowspan": 1,
                    "vmerge": vmerge,
                    "text": "\n".join(cell_paras).strip(),
                    "header": is_row_hdr,
                }
            )
            col_cursor += colspan
        parsed_grid.append(row_items)

    # Resolve `vMerge="continue"` by incrementing `rowspan` on the active origin cell at `col`
    active_vmerge: dict[int, dict[str, Any]] = {}
    for r_idx, row_items in enumerate(parsed_grid):
        next_active: dict[int, dict[str, Any]] = {}
        for item in row_items:
            col = int(item["col"])
            vm = item["vmerge"]
            if vm == "restart":
                next_active[col] = item
            elif vm == "continue" and col in active_vmerge:
                origin = active_vmerge[col]
                origin["rowspan"] = int(origin["rowspan"]) + 1
                if item["text"]:
                    origin["text"] = (
                        f"{origin['text']}\n{item['text']}".strip()
                        if origin["text"]
                        else item["text"]
                    )
                item["skip"] = True
                next_active[col] = origin
            elif not any_explicit_header and r_idx == 0 and len(parsed_grid) >= 2:
                item["header"] = True
            if any_explicit_header is False and r_idx == 0 and len(parsed_grid) >= 2:
                item["header"] = True
        active_vmerge = next_active

    table_rows: list[TableRow] = []
    for row_items in parsed_grid:
        cells = tuple(
            TableCell(
                text=str(it["text"]),
                colspan=int(it["colspan"]),
                rowspan=int(it["rowspan"]),
                header=bool(it["header"]),
            )
            for it in row_items
            if not it.get("skip")
        )
        if cells:
            table_rows.append(TableRow(cells=cells))

    if not table_rows:
        return None, nested_tables
    return TableData(rows=tuple(table_rows)), nested_tables


def _collect_section_furniture(doc: Any) -> tuple[list[str], list[str]]:
    """Extract deduplicated non-empty header and footer strings across document sections."""
    headers: list[str] = []
    footers: list[str] = []
    seen_h: set[str] = set()
    seen_f: set[str] = set()
    for section in doc.sections:
        for hdr in (section.header, section.first_page_header):
            if hdr is None:
                continue
            txt = "\n".join(p.text.strip() for p in hdr.paragraphs if p.text.strip()).strip()
            if txt and txt not in seen_h:
                seen_h.add(txt)
                headers.append(txt)
        for ftr in (section.footer, section.first_page_footer):
            if ftr is None:
                continue
            txt = "\n".join(p.text.strip() for p in ftr.paragraphs if p.text.strip()).strip()
            if txt and txt not in seen_f:
                seen_f.add(txt)
                footers.append(txt)
    return headers, footers


def _split_unpaged_sections(
    pages_blocks: list[list[Block]],
    top_section_block_indices: list[int],
    doc_id: str,
) -> list[list[Block]]:
    """Split a long single-page DOCX at top-level numbered section boundaries (`2.`, `3.`, ...)."""
    if (
        len(pages_blocks) != 1
        or len(pages_blocks[0]) < _UNPAGED_SPLIT_MIN_BLOCKS
        or len(top_section_block_indices) < _UNPAGED_SPLIT_MIN_SECTIONS
    ):
        return pages_blocks
    flat = pages_blocks[0]
    cuts = top_section_block_indices[1:]
    split_pages: list[list[Block]] = []
    start = 0
    for cut in cuts:
        if cut > start:
            split_pages.append(flat[start:cut])
            start = cut
    if start < len(flat):
        split_pages.append(flat[start:])
    reindexed: list[list[Block]] = []
    for p_idx, p_blocks in enumerate(split_pages):
        reindexed.append(
            [
                Block(
                    id=f"{doc_id}-p{p_idx}-b{b_idx}",
                    type=b.type,
                    text=b.text,
                    bbox=b.bbox,
                    confidence=b.confidence,
                    tables=b.tables,
                )
                for b_idx, b in enumerate(p_blocks)
            ]
        )
    return reindexed


def _rendered_break(elem: Any) -> str:
    """Where Word's own pagination put a page start in this element, if anywhere.

    Word writes `<w:lastRenderedPageBreak/>` at every page start it laid out when the file
    was saved. A docx has no other record of its pages: without these marks a regulation
    with no hard breaks was one "page", split at its numbered sections, and «стр. 6» was a
    ten-line chapter while «стр. 7» was two pages of Word. `"before"` - the element starts
    the page; `"inside"` - the page starts within it, so the next element is on a new page.
    """
    seen_text = False
    for node in elem.iter():
        tag = local_tag(node)
        if tag == "t" and node.text and node.text.strip():
            seen_text = True
        elif tag == "lastRenderedPageBreak":
            return "inside" if seen_text else "before"
    return ""


def parse_docx(
    data: bytes,
    doc_id: str,
    report: FidelityReport | None = None,
) -> list[Page]:
    """Parse DOCX bytes into ordered pages with headings, lists, tables, figures and notes."""
    check_zip_bomb(data)
    footnotes, num_formats = inspect_docx_archive(data, report)
    doc = docx.Document(io.BytesIO(data))
    if report is not None:
        core_title = (doc.core_properties.title or "").strip()
        if core_title:
            report.frontmatter_title = core_title
    rels: dict[str, Any] = dict(doc.part.rels)
    style_names = _style_names_by_id(doc)

    headers, footers = _collect_section_furniture(doc)
    pages_blocks: list[list[Block]] = [[]]
    total_blocks = 0
    ordered_counters: dict[tuple[str, int], int] = {}
    multi_para_doc = sum(1 for p in doc.paragraphs if p.text and p.text.strip()) >= 3
    seen_body_para = False
    top_section_block_indices: list[int] = []
    # Word's own page starts, when the file carries them (a file saved by another editor
    # does not, and keeps the section split below).
    rendered_pages = any(
        local_tag(node) == "lastRenderedPageBreak" for node in doc.element.body.iter()
    )

    def new_page() -> None:
        if pages_blocks[-1]:
            pages_blocks.append([])

    def emit(kind: BlockType, text_val: str, tables: tuple[TableData, ...] = ()) -> None:
        nonlocal total_blocks
        if total_blocks >= MAX_DOCX_BLOCKS:
            raise PermanentError(f"DOCX block limit exceeded: > {MAX_DOCX_BLOCKS} blocks")
        p_idx = len(pages_blocks) - 1
        b_idx = len(pages_blocks[-1])
        pages_blocks[-1].append(
            Block(
                id=f"{doc_id}-p{p_idx}-b{b_idx}",
                type=kind,
                text=text_val,
                tables=tables,
            )
        )
        total_blocks += 1

    for h_txt in headers:
        emit("header", h_txt)

    for child in doc.element.body:
        lt = local_tag(child)
        rendered = _rendered_break(child) if rendered_pages else ""
        if rendered == "before":
            new_page()
        if lt == "p":
            p = Paragraph(child, doc)
            text, figures, textboxes, has_break = extract_paragraph_content(child, rels, report)
            if text:
                is_first_body_para = not seen_body_para
                seen_body_para = True
                b_type, prefix = _classify_paragraph(p, num_formats, ordered_counters, style_names)
                is_top_section = False
                if b_type == "text":
                    is_heading, is_top_section = _is_normal_heading(
                        p,
                        text,
                        is_first_body_para=is_first_body_para,
                        multi_para_doc=multi_para_doc,
                    )
                    if is_heading:
                        b_type = "title"
                elif b_type == "title" and _TOP_SECTION_RE.match(text.strip()):
                    is_top_section = True
                final_txt = (
                    f"{prefix}{text}" if prefix and not text.startswith(prefix.strip()) else text
                )
                if is_top_section and len(pages_blocks) == 1:
                    top_section_block_indices.append(len(pages_blocks[0]))
                emit(b_type, final_txt)
            for fig_alt in figures:
                emit("figure", fig_alt)
            for tb_txt in textboxes:
                emit("text", tb_txt)
            if has_break and pages_blocks[-1]:
                pages_blocks.append([])
        elif lt == "tbl":
            td, nested = _parse_ooxml_table(child, rels, report)
            if td is not None and td.rows:
                emit("table", td.text(), tables=(td,))
            for sub_td in nested:
                if sub_td.rows:
                    emit("table", sub_td.text(), tables=(sub_td,))
        # A paragraph or a table that runs over a page edge stays on the page it starts on;
        # what follows it is on the next one.
        if rendered == "inside":
            new_page()

    # Drop trailing empty page if a section break stood at the very end of the body
    if len(pages_blocks) > 1 and not pages_blocks[-1]:
        pages_blocks.pop()

    for note_txt in footnotes:
        emit("footnote", note_txt)
    for f_txt in footers:
        emit("footer", f_txt)

    pages_blocks = _split_unpaged_sections(pages_blocks, top_section_block_indices, doc_id)

    return [
        Page(index=idx, ordered=True, blocks=tuple(p_blocks))
        for idx, p_blocks in enumerate(pages_blocks)
    ]
