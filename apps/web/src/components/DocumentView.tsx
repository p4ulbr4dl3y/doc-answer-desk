import { Fragment, useState } from 'react'

import type { Page } from '@/api/types'
import { copyText } from '@/lib/clipboard'
import type { Block, TableRow } from '@/lib/document'
import { highlight } from '@/lib/document'
import { toCsv, toTsv } from '@/lib/table'

import { ScanPage } from './ScanPage'
import { Button } from './ui'

function Text({ value, query }: { value: string; query: string }) {
  const segments = highlight(value, query)
  return (
    <>
      {segments.map((segment, index) =>
        segment.hit ? (
          <mark key={index} data-hit="true" className="marker px-0.5 text-inherit">
            {segment.text}
          </mark>
        ) : (
          <Fragment key={index}>{segment.text}</Fragment>
        ),
      )}
    </>
  )
}

function Table({ rows, query }: { rows: TableRow[]; query: string }) {
  const [expanded, setExpanded] = useState(false)
  const [notice, setNotice] = useState('')
  const head = rows[0]
  if (!head) return null
  const body = rows.slice(1)
  // The core parsed the table and kept the declared header flags; nothing to infer.
  const header = rows.length > 1 && head.header
  const long = rows.length > 6

  async function copy(text: string) {
    setNotice((await copyText(text)) ? 'Скопировано' : 'Не удалось скопировать')
  }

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
    <div className="my-3" data-table="true">
      <div className="mb-2 flex flex-wrap items-center gap-1">
        <Button variant="secondary" size="sm" onClick={() => void copy(toTsv(rows))}>
          Копировать
        </Button>
        <Button variant="ghost" size="sm" onClick={downloadCsv}>
          Скачать
        </Button>
        {long ? (
          <Button variant="ghost" size="sm" onClick={() => setExpanded((value) => !value)}>
            {expanded ? 'Свернуть' : 'Развернуть'}
          </Button>
        ) : null}
        {notice ? (
          <span role="status" className="px-1 font-mono text-caption text-ink-faint">
            {notice}
          </span>
        ) : null}
      </div>
      <div
        className={`overflow-x-auto border border-rule ${
          long && !expanded ? 'max-h-80 overflow-y-hidden' : ''
        }`}
      >
        <table className="w-full border-collapse text-left text-sm">
          {header ? (
            <thead className="bg-paper">
              <tr>
                {head.cells.map((cell, index) => (
                  <th
                    key={index}
                    scope="col"
                    colSpan={cell.colspan}
                    rowSpan={cell.rowspan}
                    className="border-b border-rule px-3 py-2 align-top font-mono text-caption uppercase tracking-[0.1em] text-ink-faint"
                  >
                    <span className="whitespace-pre-line break-words">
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
                    className="border-r border-rule/70 px-3 py-2 last:border-r-0"
                  >
                    <span className="whitespace-pre-line break-words">
                      <Text value={cell.text} query={query} />
                    </span>
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

/** A scanned page, read as a page: headings, paragraphs and real tables. */
function TextBlocks({ blocks, query }: { blocks: Block[]; query: string }) {
  return (
    // The sheet is wider than a comfortable line; the text sits in its own measure.
    <div className="mx-auto w-full max-w-[68ch] space-y-3">
      {blocks.map((block, index) => {
        if (block.kind === 'heading') {
          return (
            <h3
              key={index}
              id={block.id ? `block-${block.id}` : undefined}
              data-block-id={block.id}
              className="scroll-mt-24 pt-2 font-serif text-title leading-7 tracking-[-0.01em] text-ink"
            >
              <Text value={block.text} query={query} />
            </h3>
          )
        }
        if (block.kind === 'table') {
          return (
            <div
              key={index}
              id={block.id ? `block-${block.id}` : undefined}
              data-block-id={block.id}
            >
              <Table rows={block.rows} query={query} />
            </div>
          )
        }
        return (
          <p
            key={index}
            id={block.id ? `block-${block.id}` : undefined}
            data-block-id={block.id}
            className="prose-text scroll-mt-24 break-words"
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
              : 'text-ink-soft hover:bg-paper hover:text-ink'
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
  mode: controlled,
  onModeChange,
}: {
  blocks: Block[]
  query: string
  scan?: PageScan | undefined
  mode?: ViewMode
  onModeChange?: (mode: ViewMode) => void
}) {
  const [own, setOwn] = useState<ViewMode>(scan?.defaultMode ?? 'text')
  const mode = controlled ?? own
  const setMode = onModeChange ?? setOwn
  const text = <TextBlocks blocks={blocks} query={query} />

  if (!scan) return text

  return (
    // The layout follows the column the page is in, not the window: a 352px dock must
    // stack text and scan even on a 1440px screen.
    <div className="@container">
      {onModeChange === undefined ? <ViewSwitch mode={mode} onChange={setMode} /> : null}
      {mode === 'text' ? text : null}
      {mode === 'scan' ? (
        <ScanPage
          documentId={scan.documentId}
          page={scan.page}
          activeBlockIds={scan.blockIds ?? []}
          expandable={scan.expandable}
          flat={scan.flat}
        />
      ) : null}
      {mode === 'split' ? (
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
