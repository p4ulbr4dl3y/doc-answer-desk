import { Fragment, useRef, useState } from 'react'
import type { ReactElement } from 'react'

import { pageHasNoRaster, usePageRaster } from '@/api/queries'
import type { Page } from '@/api/types'
import { useCopy } from '@/hooks/useCopy'
import { useMoreBelow } from '@/hooks/useMoreBelow'
import type { Block, TableRow } from '@/lib/document'
import { highlight, NOTE_CHARS } from '@/lib/document'
import { charsLabel, plural } from '@/lib/format'
import { toCsv, toTsv } from '@/lib/table'

import { ActionsMenu } from './ActionsMenu'
import { ScanPage } from './ScanPage'
import { HOVER_STEP } from './button'
import { Button } from './ui'

/**
 * The query's own words in a block. A wash, not a stroke: one hit on a page is the current
 * one and takes the full marker, the rest are where the word also appears.
 */
function Text({ value, query }: { value: string; query: string }) {
  const segments = highlight(value, query)
  return (
    <>
      {segments.map((segment, index) =>
        segment.hit ? (
          <mark key={index} data-hit="true" className="marker-soft px-0.5 text-inherit">
            {segment.text}
          </mark>
        ) : (
          <Fragment key={index}>{segment.text}</Fragment>
        ),
      )}
    </>
  )
}

/** A cell short enough to be a label or a number, and not prose. */
const SHORT_CELL = 24

/**
 * A table on a phone has one honest choice: keep the columns whole and let the box scroll,
 * or squeeze them until words are cut in half. Six columns in 322px is never readable, so
 * short cells hold their line, the table takes the width it needs, and `.scroll-x` says
 * there is more. Long cells are prose and still wrap — hyphenated, not chopped.
 */
function cellText(text: string): string {
  const wraps = 'whitespace-pre-line break-words hyphens-auto'
  // Only a narrow screen needs the trade: a phone cannot fit six columns, and a label cut
  // in half reads worse than a scroll. On a sheet there is room, and wrapping is right.
  return text.trim().length <= SHORT_CELL ? `${wraps} max-md:whitespace-pre` : wraps
}

/** A cell that is only a number, so it can be read down its column. */
function numericCell(text: string): boolean {
  return /^[\d\s.,%−-]+$/.test(text.trim())
}

function Table({ rows, query }: { rows: TableRow[]; query: string }) {
  const [expanded, setExpanded] = useState(false)
  const scrollerRef = useRef<HTMLDivElement>(null)
  const { state, copy } = useCopy()
  // The table speaks about itself in the same words an answer does: one act, one feedback.
  const notice =
    state === 'failed' ? 'Не удалось скопировать' : state === 'copied' ? 'Скопировано' : ''
  const head = rows[0]
  /** A cut table says so: the last row is not the end of the table. */
  const more = useMoreBelow(scrollerRef, `${rows.length}:${expanded}`)
  if (!head) return null
  const body = rows.slice(1)
  // The core parsed the table and kept the declared header flags; nothing to infer.
  const header = rows.length > 1 && head.header
  const long = rows.length > 6
  const cut = long && !expanded

  function downloadCsv() {
    const blob = new Blob([toCsv(rows)], { type: 'text/csv;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = 'таблица.csv'
    link.rel = 'noopener'
    link.click()
    URL.revokeObjectURL(url)
  }

  return (
    // One control per table instead of a row of them: a document with ninety-nine tables
    // used to put three buttons above each, inside the text the reader came for. The menu
    // keeps the same actions one click away and out of the reading flow.
    <div className="my-3" data-table="true">
      <div className="mb-1 flex items-center justify-end gap-2">
        {notice ? (
          <span role="status" className="mr-auto pl-1 font-mono text-caption text-ink-faint">
            {notice}
          </span>
        ) : null}
        <ActionsMenu
          label="Действия с таблицей"
          items={[
            { label: 'Копировать как текст', onSelect: () => void copy(toTsv(rows)) },
            { label: 'Скачать CSV', onSelect: downloadCsv },
            ...(long
              ? [
                  {
                    label: expanded ? 'Свернуть таблицу' : 'Показать всю таблицу',
                    onSelect: () => setExpanded((value) => !value),
                  },
                ]
              : []),
          ]}
        />
      </div>
      {/* `.scroll-x` fades the edge that still hides columns; the sheet is the backdrop. */}
      <div
        ref={scrollerRef}
        className={`scroll-x overflow-x-auto border border-rule ${
          cut ? 'max-h-80 overflow-y-hidden' : ''
        } ${cut && more ? 'scroll-shade' : ''}`}
      >
        <table className="numeric w-full border-collapse text-left text-body">
          {header ? (
            <thead className="bg-paper">
              <tr>
                {head.cells.map((cell, index) => (
                  <th
                    key={index}
                    scope="col"
                    colSpan={cell.colspan}
                    rowSpan={cell.rowspan}
                    className={`rule-label border-b border-rule px-3 py-2 align-top ${
                      numericCell(cell.text) ? 'text-right' : ''
                    }`}
                  >
                    <span className={cellText(cell.text)}>
                      <Text value={cell.text} query={query} />
                    </span>
                  </th>
                ))}
              </tr>
            </thead>
          ) : null}
          <tbody className="divide-y divide-rule/70">
            {(header ? body : rows).map((row, rowIndex) => (
              <tr key={rowIndex} className="align-top">
                {row.cells.map((cell, cellIndex) => (
                  <td
                    key={cellIndex}
                    colSpan={cell.colspan}
                    rowSpan={cell.rowspan}
                    className={`numeric border-r border-rule/70 px-3 py-2 last:border-r-0 ${
                      numericCell(cell.text) ? 'text-right' : ''
                    }`}
                  >
                    <span className={cellText(cell.text)}>
                      <Text value={cell.text} query={query} />
                    </span>
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {cut ? (
        <div className="mt-2 flex justify-center">
          <Button variant="ghost" size="sm" onClick={() => setExpanded(true)}>
            Показать все {rows.length} {plural(rows.length, 'строку', 'строки', 'строк')}
          </Button>
        </div>
      ) : null}
    </div>
  )
}

/** A scanned page, read as a page: headings, paragraphs and real tables. */
function TextBlocks({ blocks, query }: { blocks: Block[]; query: string }) {
  return (
    // The sheet is wider than a comfortable line; the text sits in its own measure.
    // Spacing is per block because a wrapped line is not a new paragraph: the page's own
    // whitespace said which blocks are consecutive lines, and those keep their line pitch.
    <div className="mx-auto w-full max-w-measure">
      {blocks.map((block, index) => {
        const gap = index === 0 || block.tight ? 'mt-0' : 'mt-3'
        if (block.kind === 'heading') {
          return (
            /* The page's blocks are the second level of the document, not the third: the
               screen's own `h1` is the document's name, and `h3` under it skipped a level —
               a screen reader reading the outline heard a document that starts at the third
               rank of heading for no reason it could see. */
            <h2
              key={index}
              id={block.id ? `block-${block.id}` : undefined}
              data-block-id={block.id}
              className="mt-5 scroll-mt-24 font-serif text-title tracking-[-0.01em] text-ink first:mt-0" // design-allow: R3 ADR-0038
            >
              <Text value={block.text} query={query} />
            </h2>
          )
        }
        if (block.kind === 'table') {
          return (
            <div
              key={index}
              id={block.id ? `block-${block.id}` : undefined}
              data-block-id={block.id}
              className={`mt-4 first:mt-0 ${gap === 'mt-0' ? 'mt-0' : ''}`}
            >
              <Table rows={block.rows} query={query} />
            </div>
          )
        }
        if (block.kind === 'note' && block.text.length > NOTE_CHARS) {
          // A note longer than `NOTE_CHARS` is offered rather than printed: one footnote of
          // the Constitution lists every publication date its article was amended in, and as
          // a paragraph it made its page eleven screens tall. It opens itself when the
          // reader's search found something inside it — a mark inside a closed disclosure is
          // a hit the page cannot show.
          const hit =
            query.trim().length > 0 && block.text.toLowerCase().includes(query.trim().toLowerCase())
          return (
            <details
              key={index}
              id={block.id ? `block-${block.id}` : undefined}
              data-block-id={block.id}
              open={hit}
              className={`group scroll-mt-24 ${gap}`}
            >
              <summary className="flex min-h-11 cursor-pointer list-none items-center gap-2 text-caption text-ink-soft md:min-h-9">
                <span
                  aria-hidden="true"
                  className="text-ink-faint transition-transform duration-150 ease-out-quick group-open:rotate-90"
                >
                  ›
                </span>
                Примечание
                <span className="text-ink-faint">· {charsLabel(block.text.length)}</span>
              </summary>
              <p className="prose-text mt-2 break-words">
                <Text value={block.text} query={query} />
              </p>
            </details>
          )
        }
        return (
          <p
            key={index}
            id={block.id ? `block-${block.id}` : undefined}
            data-block-id={block.id}
            className={`prose-text scroll-mt-24 break-words ${gap}`}
          >
            <Text value={block.text} query={query} />
          </p>
        )
      })}
    </div>
  )
}

export type ViewMode = 'text' | 'scan' | 'split'

export type PageScan = {
  documentId: string
  page: Page
  /** Blocks named by the citation that opened this page; empty means no highlight. */
  blockIds?: readonly string[]
  defaultMode?: ViewMode
  /** The page screen opens the scan in a zooming viewer; a dock keeps its own size. */
  expandable?: boolean
  /** Inside a page sheet the scan needs no frame of its own. */
  flat?: boolean
}

const VIEW_MODES: readonly { value: ViewMode; label: string }[] = [
  { value: 'text', label: 'Текст' },
  { value: 'scan', label: 'Скан' },
  { value: 'split', label: 'Скан и текст' },
]

export function ViewSwitch({
  mode,
  onChange,
}: {
  mode: ViewMode
  onChange: (mode: ViewMode) => void
}) {
  return (
    <div
      role="group"
      aria-label="Как показать страницу"
      className="mb-2 inline-flex rounded-control border border-rule-strong bg-sheet p-0.5 text-caption"
    >
      {VIEW_MODES.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={mode === option.value}
          onClick={() => onChange(option.value)}
          className={`inline-flex min-h-11 items-center rounded-control px-3 transition-colors duration-150 ease-out-quick md:min-h-7 md:px-2 ${
            mode === option.value
              ? 'bg-ink text-sheet'
              : `text-ink-soft can-hover:${HOVER_STEP} can-hover:text-ink`
          }`}
        >
          {option.label}
        </button>
      ))}
    </div>
  )
}

/**
 * A canonical page in whichever form the reader asked for. Text is the default because it
 * is searchable and cheap; a scan is the evidence, not the interface. `mode` is optional:
 * a screen that shows many pages keeps one switch above the list and passes the mode down,
 * while a single page in a dock owns its own switch.
 *
 * The layout follows the column the page is in, not the window: a 352px dock must stack
 * text and scan even on a 1440px screen. Stacked, the scan comes first - a citation opens
 * the dock to show the pixels, and the quoted text is already above it.
 */
export function DocumentView({
  blocks,
  query,
  scan,
  mode,
  onModeChange,
}: {
  blocks: Block[]
  query: string
  scan?: PageScan | undefined
  mode?: ViewMode
  onModeChange?: (mode: ViewMode) => void
}) {
  const text = <TextBlocks blocks={blocks} query={query} />
  // A page with nothing to switch to does not mount the switch's machinery: the text
  // path stays hook-free, so a screen that shows fifty pages asks one question about one
  // of them, not fifty.
  if (!scan) return text
  return <PagedText text={text} scan={scan} controlled={mode} onModeChange={onModeChange} />
}

/**
 * The page with its switch. The raster is asked about before anything is drawn: a page
 * added as text has no image, and "Скан" would only report its own absence.
 */
function PagedText({
  text,
  scan,
  controlled,
  onModeChange,
}: {
  text: ReactElement
  scan: PageScan
  controlled: ViewMode | undefined
  onModeChange: ((mode: ViewMode) => void) | undefined
}) {
  const [own, setOwn] = useState<ViewMode>(scan.defaultMode ?? 'text')
  const raster = usePageRaster(scan.documentId, scan.page.index)
  if (raster.isError && pageHasNoRaster(raster.error)) return text

  const mode = controlled ?? own
  const setMode = onModeChange ?? setOwn
  // Until the raster is known to exist the page stays text: a split that resolves into
  // one column is a jump the reader did not ask for.
  const shown: ViewMode = raster.isSuccess ? mode : 'text'

  return (
    // The layout follows the column the page is in, not the window: a 352px dock must
    // stack text and scan even on a 1440px screen.
    <div className="@container">
      {onModeChange === undefined && raster.isSuccess ? (
        <ViewSwitch mode={mode} onChange={setMode} />
      ) : null}
      {shown === 'text' ? text : null}
      {shown === 'scan' ? (
        <ScanPage
          documentId={scan.documentId}
          page={scan.page}
          activeBlockIds={scan.blockIds ?? []}
          expandable={scan.expandable}
          flat={scan.flat}
        />
      ) : null}
      {shown === 'split' ? (
        <div className="grid gap-3 @min-[26rem]:grid-cols-2">
          <div className="min-w-0 @max-[26rem]:order-2">{text}</div>
          <div className="@max-[26rem]:order-1">
            <ScanPage
              documentId={scan.documentId}
              page={scan.page}
              activeBlockIds={scan.blockIds ?? []}
              expandable={scan.expandable}
              flat={scan.flat}
            />
          </div>
        </div>
      ) : null}
    </div>
  )
}
