"""Safe stdlib HTML document parser extracting headings, lists, tables, code and links."""

from __future__ import annotations

from html.parser import HTMLParser
from typing import Final

from ocrrag_core import Block, BlockType, Page, PermanentError, TableCell, TableData, TableRow

from .encoding import decode_text_bytes
from .fidelity import FidelityReport

MAX_HTML_CHARS: Final[int] = 16 * 1024 * 1024
_SKIP_TAGS: Final[frozenset[str]] = frozenset(
    {"script", "style", "noscript", "template", "svg", "nav"}
)
_CHROME_TAGS: Final[frozenset[str]] = frozenset({"header", "footer", "aside"})
_HEADING_TAGS: Final[frozenset[str]] = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_PARA_TAGS: Final[frozenset[str]] = frozenset({"p", "blockquote", "section", "article", "main"})


def _safe_span(raw: str | None) -> int:
    if not raw:
        return 1
    try:
        val = int(raw.strip())
    except ValueError:
        return 1
    return max(1, min(val, 100))


class _StructuredHtmlParser(HTMLParser):
    def __init__(self, report: FidelityReport | None, *, has_main_region: bool = False) -> None:
        super().__init__(convert_charrefs=True)
        self.report = report
        self._has_main_region = has_main_region
        self._main_depth = 0
        self.items: list[tuple[BlockType, str, tuple[TableData, ...]]] = []
        self._skip_depth = 0
        self._in_title = False
        self._title_buf: list[str] = []
        self._in_pre = False
        self._pre_buf: list[str] = []
        self._list_stack: list[tuple[bool, int]] = []  # (is_ordered, next_num)
        self._list_lines: list[str] = []
        self._li_buf: list[str] | None = None
        self._li_prefix: str = ""
        self._in_table = 0
        self._rows: list[TableRow] = []
        self._current_row: list[TableCell] | None = None
        self._cell_buf: list[str] | None = None
        self._cell_header = False
        self._cell_colspan = 1
        self._cell_rowspan = 1
        self._block_kind: BlockType | None = None
        self._block_buf: list[str] = []
        self._link_href: str = ""
        self._link_start_idx: int = -1

    def _active_buf(self) -> list[str] | None:
        if self._skip_depth > 0:
            return None
        if self._in_title:
            return self._title_buf
        if self._in_pre:
            return self._pre_buf
        if self._cell_buf is not None:
            return self._cell_buf
        if self._li_buf is not None:
            return self._li_buf
        return self._block_buf

    def _flush_block(self) -> None:
        raw = "".join(self._block_buf)
        self._block_buf.clear()
        kind = self._block_kind or "text"
        self._block_kind = None
        cleaned = "\n".join(" ".join(ln.split()) for ln in raw.splitlines()).strip()
        if cleaned:
            self.items.append((kind, cleaned, ()))

    def _flush_li(self) -> None:
        if self._li_buf is not None:
            txt = " ".join("".join(self._li_buf).split()).strip()
            if txt:
                self._list_lines.append(f"{self._li_prefix}{txt}")
            self._li_buf = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): v for k, v in attrs}
        if t in ("main", "article") and self._skip_depth == 0:
            self._main_depth += 1
        skip_chrome = self._has_main_region and self._main_depth == 0 and t in _CHROME_TAGS
        if t in _SKIP_TAGS or skip_chrome:
            if self._skip_depth == 0 and t == "script" and self.report is not None:
                self.report.dropped_scripts += 1
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return

        if t == "title":
            self._in_title = True
            self._title_buf.clear()
        elif t == "br":
            buf = self._active_buf()
            if buf is not None:
                buf.append("\n")
        elif t == "img":
            alt = (attr_map.get("alt") or attr_map.get("title") or "").strip()
            if alt:
                if self._cell_buf is not None:
                    self._cell_buf.append(alt)
                else:
                    self._flush_block()
                    self.items.append(("figure", alt, ()))
            elif self.report is not None:
                self.report.dropped_images += 1
        elif t == "a":
            href = (attr_map.get("href") or "").strip()
            buf = self._active_buf()
            if href and not href.lower().startswith(("javascript:", "vbscript:", "data:", "#")):
                self._link_href = href
                self._link_start_idx = len(buf) if buf is not None else -1
        elif t == "pre":
            self._flush_block()
            self._in_pre = True
            self._pre_buf.clear()
        elif t == "table":
            if self._in_table == 0:
                self._flush_block()
                self._rows = []
            self._in_table += 1
        elif t == "tr" and self._in_table == 1:
            self._current_row = []
        elif t in ("th", "td") and self._in_table == 1 and self._current_row is not None:
            self._cell_buf = []
            self._cell_header = t == "th"
            self._cell_colspan = _safe_span(attr_map.get("colspan"))
            self._cell_rowspan = _safe_span(attr_map.get("rowspan"))
        elif t in ("ul", "ol") and self._in_table == 0:
            if not self._list_stack:
                self._flush_block()
                self._list_lines = []
            else:
                self._flush_li()
            self._list_stack.append((t == "ol", 1))
        elif t == "li" and self._list_stack and self._in_table == 0:
            self._flush_li()
            level = len(self._list_stack) - 1
            is_ord, num = self._list_stack[-1]
            self._list_stack[-1] = (is_ord, num + 1)
            self._li_prefix = f"{'  ' * level}{num}. " if is_ord else f"{'  ' * level}- "
            self._li_buf = []
        elif t in _HEADING_TAGS and self._in_table == 0:
            self._flush_block()
            self._block_kind = "title"
        elif t in _PARA_TAGS and self._in_table == 0 and not self._list_stack:
            self._flush_block()
            self._block_kind = "text"

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        skip_chrome = self._has_main_region and self._main_depth == 0 and t in _CHROME_TAGS
        if t in _SKIP_TAGS or skip_chrome:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if t in ("main", "article") and self._main_depth > 0:
            self._main_depth -= 1

        if t == "title":
            self._in_title = False
            title_txt = " ".join("".join(self._title_buf).split()).strip()
            self._title_buf.clear()
            if title_txt:
                self.items.insert(0, ("title", title_txt, ()))
        elif t == "a" and self._link_href:
            buf = self._active_buf()
            if buf is not None and 0 <= self._link_start_idx <= len(buf):
                label = "".join(buf[self._link_start_idx :]).strip()
                if label and label != self._link_href:
                    buf.append(f" ({self._link_href})")
                elif not label:
                    buf.append(self._link_href)
            self._link_href = ""
            self._link_start_idx = -1
        elif t == "pre" and self._in_pre:
            self._in_pre = False
            code = "".join(self._pre_buf).strip("\n")
            self._pre_buf.clear()
            if code:
                self.items.append(("text", f"```\n{code}\n```", ()))
                if self.report is not None:
                    self.report.code_blocks += 1
        elif t in ("th", "td") and self._in_table == 1 and self._current_row is not None:
            txt = "\n".join(
                " ".join(ln.split()) for ln in "".join(self._cell_buf or []).splitlines()
            ).strip()
            self._current_row.append(
                TableCell(
                    text=txt,
                    colspan=self._cell_colspan,
                    rowspan=self._cell_rowspan,
                    header=self._cell_header,
                )
            )
            self._cell_buf = None
        elif t == "tr" and self._in_table == 1 and self._current_row is not None:
            if any(c.text for c in self._current_row):
                self._rows.append(TableRow(cells=tuple(self._current_row)))
            self._current_row = None
        elif t == "table" and self._in_table > 0:
            self._in_table -= 1
            if self._in_table == 0 and self._rows:
                td = TableData(rows=tuple(self._rows))
                self.items.append(("table", td.text(), (td,)))
                self._rows = []
        elif t == "li" and self._list_stack and self._in_table == 0:
            self._flush_li()
        elif t in ("ul", "ol") and self._list_stack and self._in_table == 0:
            self._flush_li()
            self._list_stack.pop()
            if not self._list_stack and self._list_lines:
                self.items.append(("list", "\n".join(self._list_lines), ()))
                self._list_lines = []
        elif (t in _HEADING_TAGS or t in _PARA_TAGS) and self._in_table == 0:
            self._flush_block()

    def handle_data(self, data: str) -> None:
        buf = self._active_buf()
        if buf is not None:
            buf.append(data)


def parse_html(
    data: bytes,
    doc_id: str,
    report: FidelityReport | None = None,
) -> list[Page]:
    """Parse HTML bytes into ordered `Page` blocks without executing or retaining markup."""
    text, _ = decode_text_bytes(data, report=report)
    if len(text) > MAX_HTML_CHARS:
        raise PermanentError(f"HTML length limit exceeded: > {MAX_HTML_CHARS} chars")

    lower_head = text[:65536].lower()
    has_main = "<main" in lower_head or "<article" in lower_head
    parser = _StructuredHtmlParser(report, has_main_region=has_main)
    parser.feed(text)
    parser._flush_li()
    if parser._list_lines:
        parser.items.append(("list", "\n".join(parser._list_lines), ()))
    parser._flush_block()
    parser.close()

    # Deduplicate identical leading <title> + <h1>
    deduped: list[tuple[BlockType, str, tuple[TableData, ...]]] = []
    for item in parser.items:
        if (
            len(deduped) == 1
            and deduped[0][0] == "title"
            and item[0] == "title"
            and deduped[0][1] == item[1]
        ):
            continue
        deduped.append(item)

    blocks = tuple(
        Block(id=f"{doc_id}-p0-b{idx}", type=kind, text=txt, tables=tables)
        for idx, (kind, txt, tables) in enumerate(deduped)
    )
    return [Page(index=0, ordered=True, blocks=blocks)]
