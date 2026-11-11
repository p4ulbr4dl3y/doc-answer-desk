"""AST-based CommonMark + GFM table Markdown parser with YAML frontmatter (ADR-0088)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

import yaml
from markdown_it import MarkdownIt
from markdown_it.token import Token
from ocrrag_core import Block, Page, PermanentError, TableCell, TableData, TableRow

from .encoding import decode_text_bytes
from .fidelity import FidelityReport

MAX_MARKDOWN_CHARS: Final[int] = 16 * 1024 * 1024
_HTML_TAG_RE: Final = re.compile(r"<[^>]+>")
_UNSAFE_SCHEME_RE: Final = re.compile(r"^\s*(?:javascript|vbscript|data):", re.IGNORECASE)


def _extract_frontmatter(text: str, report: FidelityReport | None) -> tuple[str, dict[str, str]]:
    """Strip leading YAML frontmatter (`--- ... ---`) and record scalar metadata."""
    if not text.startswith("---"):
        return text, {}
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return text, {}
    end_idx = -1
    for idx in range(1, min(len(lines), 200)):
        if lines[idx].strip() in ("---", "..."):
            end_idx = idx
            break
    if end_idx < 0:
        return text, {}

    raw_yaml = "".join(lines[1:end_idx])
    rest = "".join(lines[end_idx + 1 :])
    try:
        loaded = yaml.safe_load(raw_yaml)
    except yaml.YAMLError:
        return text, {}
    if not isinstance(loaded, dict):
        return rest, {}

    meta: dict[str, str] = {}
    keys: list[str] = []
    for k, v in loaded.items():
        key_str = str(k).strip()
        if not key_str:
            continue
        keys.append(key_str)
        if isinstance(v, (str, int, float, bool)):
            meta[key_str.lower()] = str(v).strip()
    if report is not None:
        report.frontmatter_keys.extend(keys)
        if meta.get("title"):
            report.frontmatter_title = meta["title"]
    return rest, meta


def _safe_href(href: str) -> str:
    cleaned = href.strip()
    if not cleaned or _UNSAFE_SCHEME_RE.match(cleaned):
        return ""
    return cleaned


def _render_inline(
    children: Sequence[Token] | None,
    report: FidelityReport | None,
) -> tuple[str, list[str] | None]:
    """Render inline tokens to clean text, returning `(text, standalone_image_alts_or_None)`.

    When the inline stream consists *only* of image token(s) (and optional whitespace),
    `standalone_image_alts` lists each image's alt text (possibly empty) so the caller can
    emit `Block(type="figure")` or count `dropped_images`.
    """
    if not children:
        return "", None

    non_ws = [
        t for t in children if not (t.type in ("text", "softbreak") and not t.content.strip())
    ]
    if non_ws and all(t.type == "image" for t in non_ws):
        alts: list[str] = []
        for img in non_ws:
            alt = _render_inline_plain(img.children) or img.content.strip()
            alts.append(alt.strip())
        return "", alts

    out: list[str] = []
    idx = 0
    while idx < len(children):
        tok = children[idx]
        if tok.type in ("text", "code_inline"):
            out.append(tok.content)
        elif tok.type in ("softbreak", "hardbreak"):
            out.append("\n")
        elif tok.type == "link_open":
            href = _safe_href(str(tok.attrGet("href") or ""))
            inner_parts: list[str] = []
            idx += 1
            depth = 1
            while idx < len(children) and depth > 0:
                cur = children[idx]
                if cur.type == "link_open":
                    depth += 1
                elif cur.type == "link_close":
                    depth -= 1
                    if depth == 0:
                        break
                elif cur.type in ("text", "code_inline"):
                    inner_parts.append(cur.content)
                elif cur.type in ("softbreak", "hardbreak"):
                    inner_parts.append(" ")
                idx += 1
            label = "".join(inner_parts).strip()
            if href and label and href != label and not href.startswith("#"):
                out.append(f"{label} ({href})")
            elif label:
                out.append(label)
            elif href:
                out.append(href)
        elif tok.type == "image":
            alt = (_render_inline_plain(tok.children) or tok.content).strip()
            if alt:
                out.append(alt)
            elif report is not None:
                report.dropped_images += 1
        elif tok.type == "html_inline" and report is not None:
            report.dropped_html += 1
        idx += 1

    return "".join(out).strip(), None


def _render_inline_plain(children: Sequence[Token] | None) -> str:
    if not children:
        return ""
    parts: list[str] = []
    for tok in children:
        if tok.type in ("text", "code_inline"):
            parts.append(tok.content)
        elif tok.type in ("softbreak", "hardbreak"):
            parts.append(" ")
    return "".join(parts)


def _consume_list(
    tokens: Sequence[Token],
    start: int,
    level: int,
    report: FidelityReport | None,
) -> tuple[list[str], int]:
    """Consume a `bullet_list_open` or `ordered_list_open` subtree into indented lines."""
    open_tok = tokens[start]
    is_ordered = open_tok.type == "ordered_list_open"
    close_type = "ordered_list_close" if is_ordered else "bullet_list_close"
    start_num_attr = open_tok.attrGet("start")
    item_num = int(start_num_attr) if start_num_attr and str(start_num_attr).isdigit() else 1

    lines: list[str] = []
    idx = start + 1
    while idx < len(tokens):
        tok = tokens[idx]
        if tok.type == close_type:
            return lines, idx + 1
        if tok.type == "list_item_open":
            idx += 1
            prefix = f"{'  ' * level}{item_num}. " if is_ordered else f"{'  ' * level}- "
            item_num += 1
            item_text_parts: list[str] = []
            nested_lines: list[str] = []
            while idx < len(tokens) and tokens[idx].type != "list_item_close":
                inner = tokens[idx]
                if inner.type in ("bullet_list_open", "ordered_list_open"):
                    sub_lines, idx = _consume_list(tokens, idx, level + 1, report)
                    nested_lines.extend(sub_lines)
                    continue
                if inner.type == "inline":
                    rendered, alts = _render_inline(inner.children, report)
                    if alts is not None:
                        for alt in alts:
                            if alt:
                                item_text_parts.append(alt)
                            elif report is not None:
                                report.dropped_images += 1
                    elif rendered:
                        item_text_parts.append(rendered)
                elif inner.type in ("fence", "code_block"):
                    code_txt = inner.content.rstrip("\n")
                    if code_txt:
                        item_text_parts.append(code_txt)
                idx += 1
            if item_text_parts:
                joined = " ".join(part.replace("\n", " ") for part in item_text_parts).strip()
                lines.append(f"{prefix}{joined}")
            lines.extend(nested_lines)
            if idx < len(tokens) and tokens[idx].type == "list_item_close":
                idx += 1
            continue
        idx += 1
    return lines, idx


def _consume_table(
    tokens: Sequence[Token],
    start: int,
    report: FidelityReport | None,
) -> tuple[TableData | None, int]:
    rows: list[TableRow] = []
    idx = start + 1
    while idx < len(tokens):
        tok = tokens[idx]
        if tok.type == "table_close":
            idx += 1
            break
        if tok.type == "tr_open":
            idx += 1
            cells: list[TableCell] = []
            while idx < len(tokens) and tokens[idx].type != "tr_close":
                cell_tok = tokens[idx]
                if cell_tok.type in ("th_open", "td_open"):
                    is_header = cell_tok.type == "th_open"
                    close_cell = "th_close" if is_header else "td_close"
                    idx += 1
                    cell_text = ""
                    while idx < len(tokens) and tokens[idx].type != close_cell:
                        if tokens[idx].type == "inline":
                            rendered, _ = _render_inline(tokens[idx].children, report)
                            cell_text = rendered
                        idx += 1
                    cells.append(TableCell(text=cell_text.strip(), header=is_header))
                idx += 1
            if cells:
                rows.append(TableRow(cells=tuple(cells)))
        idx += 1

    if not rows:
        return None, idx
    return TableData(rows=tuple(rows)), idx


def _consume_blockquote(
    tokens: Sequence[Token],
    start: int,
    report: FidelityReport | None,
) -> tuple[str, int]:
    parts: list[str] = []
    depth = 1
    idx = start + 1
    while idx < len(tokens) and depth > 0:
        tok = tokens[idx]
        if tok.type == "blockquote_open":
            depth += 1
        elif tok.type == "blockquote_close":
            depth -= 1
            if depth == 0:
                idx += 1
                break
        elif tok.type == "inline":
            rendered, _ = _render_inline(tok.children, report)
            if rendered:
                parts.append(rendered)
        elif tok.type in ("fence", "code_block"):
            info = tok.info.strip() if tok.info else ""
            body = tok.content.rstrip("\n")
            parts.append(f"```{info}\n{body}\n```")
            if report is not None:
                report.code_blocks += 1
        idx += 1
    if not parts:
        return "", idx
    quoted_lines = [f"> {line}" if line else ">" for part in parts for line in part.splitlines()]
    return "\n".join(quoted_lines), idx


def parse_markdown(
    data: bytes,
    doc_id: str,
    report: FidelityReport | None = None,
) -> list[Page]:
    """Parse Markdown bytes via CommonMark + GFM AST into structured `Page` blocks."""
    raw_text, _ = decode_text_bytes(data, report=report)
    if len(raw_text) > MAX_MARKDOWN_CHARS:
        raise PermanentError(f"Markdown length limit exceeded: > {MAX_MARKDOWN_CHARS} chars")

    body_text, frontmatter = _extract_frontmatter(raw_text, report)
    fn_def_re = re.compile(
        r"^\[\^([^\]]+)\]:[ \t]+(.+(?:\n(?:[ \t]{2,}|\t).+)*)",
        re.MULTILINE,
    )
    footnotes: list[tuple[str, str]] = []
    for match in fn_def_re.finditer(body_text):
        fn_id = match.group(1).strip()
        fn_txt = " ".join(ln.strip() for ln in match.group(2).splitlines() if ln.strip())
        if fn_id and fn_txt:
            footnotes.append((fn_id, fn_txt))
    if footnotes:
        body_text = fn_def_re.sub("", body_text)

    md = MarkdownIt("commonmark").enable("table")
    tokens = md.parse(body_text)

    blocks: list[Block] = []
    block_idx = 0

    def emit(b_type: str, text_val: str, tables: tuple[TableData, ...] = ()) -> None:
        nonlocal block_idx
        blocks.append(
            Block(
                id=f"{doc_id}-p0-b{block_idx}",
                type=b_type,  # type: ignore[arg-type]
                text=text_val,
                tables=tables,
            )
        )
        block_idx += 1

    # Emit frontmatter title as leading title block if body has no leading H1 with same text
    fm_title = frontmatter.get("title", "").strip()
    if fm_title:
        emit("title", fm_title)

    idx = 0
    while idx < len(tokens):
        tok = tokens[idx]
        if tok.type == "heading_open":
            heading_txt = ""
            idx += 1
            while idx < len(tokens) and tokens[idx].type != "heading_close":
                if tokens[idx].type == "inline":
                    heading_txt, _ = _render_inline(tokens[idx].children, report)
                idx += 1
            idx += 1
            cleaned_h = heading_txt.strip()
            if cleaned_h and not (block_idx == 1 and fm_title and cleaned_h == fm_title):
                emit("title", cleaned_h)
            continue

        if tok.type == "paragraph_open":
            para_txt = ""
            image_alts: list[str] | None = None
            idx += 1
            while idx < len(tokens) and tokens[idx].type != "paragraph_close":
                if tokens[idx].type == "inline":
                    para_txt, image_alts = _render_inline(tokens[idx].children, report)
                idx += 1
            idx += 1
            if image_alts is not None:
                for alt in image_alts:
                    if alt:
                        emit("figure", alt)
                    elif report is not None:
                        report.dropped_images += 1
            elif para_txt:
                emit("text", para_txt)
            continue

        if tok.type in ("fence", "code_block"):
            info = tok.info.strip().split()[0] if tok.info and tok.info.strip() else ""
            code_body = tok.content.rstrip("\n")
            fenced = f"```{info}\n{code_body}\n```"
            emit("text", fenced)
            if report is not None:
                report.code_blocks += 1
            idx += 1
            continue

        if tok.type in ("bullet_list_open", "ordered_list_open"):
            list_lines, idx = _consume_list(tokens, idx, 0, report)
            if list_lines:
                emit("list", "\n".join(list_lines))
            continue

        if tok.type == "table_open":
            table_data, idx = _consume_table(tokens, idx, report)
            if table_data is not None and table_data.rows:
                emit("table", table_data.text(), tables=(table_data,))
            continue

        if tok.type == "blockquote_open":
            quote_txt, idx = _consume_blockquote(tokens, idx, report)
            if quote_txt:
                emit("text", quote_txt)
            continue

        if tok.type == "html_block":
            if report is not None:
                report.dropped_html += 1
            visible = " ".join(_HTML_TAG_RE.sub(" ", tok.content).split()).strip()
            if visible:
                emit("text", visible)
            idx += 1
            continue

        idx += 1

    for fn_id, fn_txt in footnotes:
        emit("footnote", f"[{fn_id}] {fn_txt}")

    return [Page(index=0, ordered=True, blocks=tuple(blocks))]
