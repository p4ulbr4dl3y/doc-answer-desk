import { Link } from '@tanstack/react-router'
import { useMemo } from 'react'

import type { DocumentRef } from '@/api/queries'
import type { SearchHit, TextSpan } from '@/api/types'
import { highlight } from '@/lib/document'
import { markTerms, segmentsFromSpans } from '@/lib/evidence'
import { pageLabel } from '@/lib/format'
import { tableMeta, windowRows } from '@/lib/page-table'
import { windowSlice } from '@/lib/table-slice'
import { hasSelection } from '@/lib/selection'
import { tidyPassage, withoutTableRows } from '@/lib/snippet'

import { CopyButton } from '@/components/CopyButton'
import { PanelErrorBoundary } from '@/components/PanelErrorBoundary'
import { TablePreview } from '@/components/TablePreview'

/** The matched words, marked the way the product marks text: a highlighter sweep. */
function Snippet({
  text,
  rawPassage,
  query,
  spans,
  terms,
}: {
  text: string
  rawPassage: string
  query: string
  spans?: readonly TextSpan[]
  terms?: readonly string[]
}) {
  const segments = useMemo(() => {
    if (!query && (spans?.length ?? 0) === 0 && (terms?.length ?? 0) === 0) {
      return text ? [{ text, hit: false }] : []
    }
    if ((spans?.length ?? 0) > 0 && text === rawPassage) {
      return segmentsFromSpans(text, spans ?? [])
    }
    if ((terms?.length ?? 0) > 0) {
      return markTerms(text, terms ?? [])
    }
    return highlight(text, query)
  }, [text, rawPassage, query, spans, terms])

  return (
    <>
      {segments.map((segment, index) =>
        segment.hit ? (
          <mark key={index} className="highlight text-ink">
            {segment.text}
          </mark>
        ) : (
          <span key={index}>{segment.text}</span>
        ),
      )}
    </>
  )
}

/**
 * One found place: which document, which page, and the words around the match.
 *
 * The row is one target. The name is the link and its `::after` covers the rest of the row,
 * the way a corpus row works; the actions used to live in a second column of their own, and
 * ten rows meant ten pairs of identical captions at the same right edge, which the eye reads
 * as a list of controls rather than a list of places.
 *
 * The row prints the server's window, not the chunk. A chunk runs to 3200 characters and
 * begins where the previous one ended, so its head is somebody else's argument and the words
 * that matched are usually past any clip a row can apply - a highlight that marks nothing is
 * worse than no highlight, because the row then claims a match it does not show. The window
 * is a row's budget (`SEARCH_SNIPPET_CHARS`), so the row needs no clip of its own: what it
 * prints is what it has, and the passage is one click away.
 *
 * The link carries the passage, not only the page: `?blocks=` is the same address a citation
 * opens (ADR-0096), so the page marks the words instead of leaving the reader to find them.
 */
export function SearchHitRow({
  hit,
  document,
  file,
  query,
}: {
  hit: SearchHit
  document: DocumentRef | null | undefined
  /** Set only when another result carries the same title and the file is what differs. */
  file: string | undefined
  query: string
}) {
  // The server's verdict decides whether this row is under «Найдено» or under «ближайшее по
  // смыслу». A near-miss is not highlighted: the words of the query are not in it, and
  // lighting up a coincidental stem there would undo the boundary the list just drew.
  const marking = hit.matched ? query : ''
  const name = document?.name ?? 'Документ'
  // A page number means something only when there is more than one page to choose from.
  const page = document ? document.pages > 1 || hit.page_to > hit.page_from : false
  // The server cut the window from plain text; a hit recorded before it did carries the
  // markup in `snippet`, and `tidyPassage` only repairs the column wrap either way.
  // `passage`, not `window`: a local `window` hides the global object, and the click
  // handler below reads `window.getSelection()` (a type error, and a trap for the next edit).
  const passage = hit.snippet_plain || hit.snippet || hit.text_plain || hit.text
  // A window that is a table is drawn as the grid it is, and its rows leave the paragraph:
  // printing both says the same numbers twice, the second time without their headings. The
  // heading and the prose around the table stay — they are what the text alone can say.
  // `table_row` is null on an old server, prose, and a table the parser did not split; all
  // three take the old path unchanged (ADR-0118).
  const table = useMemo(() => (hit.table_row ? windowRows(hit.table_row) : []), [hit.table_row])
  const previewMeta = useMemo(
    () => (hit.table_row ? tableMeta(hit.table_row) : undefined),
    [hit.table_row],
  )
  const hasTable = Boolean(hit.table_row && table.length > 0)
  const text = useMemo(
    () => tidyPassage(table.length > 0 ? withoutTableRows(passage) : passage),
    [passage, table.length],
  )
  // Keep document order when a heading or sentence precedes the `|` table rows in `passage`.
  const proseFirst = useMemo(() => {
    if (!hasTable || !text) return false
    const firstLine = passage.split('\n').find((line) => line.trim() !== '')
    return Boolean(firstLine && !firstLine.trimStart().startsWith('|'))
  }, [hasTable, passage, text])

  const tableBlock =
    hit.table_row && table.length > 0 ? (
      <div className="relative z-[1] mt-2">
        <PanelErrorBoundary title="Не удалось отобразить таблицу" resetKey={hit.chunk_id}>
          <TablePreview
            rows={table}
            meta={previewMeta}
            query={marking}
            index={hit.table_row.index}
            total={hit.table_row.total}
          />
        </PanelErrorBoundary>
      </div>
    ) : null

  const proseBlock = text ? (
    <p className="prose-text relative z-[1] mt-2 whitespace-pre-line break-words">
      <Snippet
        text={text}
        rawPassage={passage}
        query={marking}
        spans={hit.matched ? hit.snippet_highlights : undefined}
        terms={hit.matched ? hit.highlight_terms : undefined}
      />
    </p>
  ) : null

  return (
    <li className="row-lift group relative px-4 py-4">
      {/* The words stay at the reading measure the answer uses: a fragment running the width
          of the card would leave half of every row empty and the eye with a long walk back. */}
      <div className="min-w-0 max-w-measure">
        {/* The page stays on the title's line, and the title wraps instead of being cut:
            «Сводная статистическая информация ... на 1 июня» and «... на 1 декабря» are
            different documents that truncate to the same row. */}
        <div className="flex items-baseline gap-x-2">
          <Link
            to="/corpus/$documentId"
            params={{ documentId: hit.document_id }}
            search={{
              page_from: hit.page_from,
              page_to: hit.page_to,
              // A hit from a server that sent no blocks opens the page alone, which is
              // what every row did before this field existed.
              ...((hit.block_ids ?? []).length > 0 ? { blocks: hit.block_ids } : {}),
            }}
            title={name}
            // A click that ends a selection belongs to the selection: the reader has just
            // dragged across the fragment to copy it, and taking them to the document would
            // throw the selection away (ADR-0118, prototype). A click with nothing selected
            // is still the row's own action.
            onClick={(event) => {
              if (hasSelection(window.getSelection())) event.preventDefault()
            }}
            className="line-clamp-3 min-w-0 break-words font-medium text-ink underline-offset-4 after:absolute after:inset-0 after:content-[''] can-hover:underline can-hover:decoration-marker can-hover:decoration-2 focus-visible:underline focus-visible:decoration-marker focus-visible:decoration-2"
          >
            {name}
          </Link>
          {page ? (
            <span className="numeric shrink-0 font-mono text-caption text-ink-faint">
              {pageLabel(hit.page_from, hit.page_to)}
            </span>
          ) : null}
        </div>
        {file ? (
          <p className="numeric truncate font-mono text-caption text-ink-faint" title={file}>
            {file}
          </p>
        ) : null}
        {proseFirst ? proseBlock : tableBlock}
        {proseFirst ? tableBlock : proseBlock}
        {/* A row of a table is not a sentence, and the divider between its cells is not one
            either: «Наименование · Сумма · Арендная плата · 120 000» read as prose is four
            values in a row with nothing saying which column is which. The label says what
            the window is, and only when it is one (ADR-0098). */}
        {/* The label and the copy share a line: one says what the window is, the other takes
            it away with the headings, the way the dock does for the same window (ADR-0118).
            A copy beside a label and not on the row itself — the row is one link, and a
            control inside it would have to fight the link's own hit area. */}
        {hit.table || table.length > 0 ? (
          <div className="mt-1 flex items-center justify-between gap-2">
            {hit.table ? (
              <p className="font-mono text-caption text-ink-faint">Строка таблицы</p>
            ) : (
              <span />
            )}
            {hit.table_row ? (
              // Above the link's `::after` cover, or a press would open the document.
              <span className="relative z-10">
                <CopyButton
                  text={windowSlice(hit.table_row)}
                  idle="Скопировать строки таблицы"
                  done="Строки таблицы скопированы"
                />
              </span>
            ) : null}
          </div>
        ) : null}
      </div>
    </li>
  )
}
