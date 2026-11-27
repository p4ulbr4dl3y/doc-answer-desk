import { Link, useNavigate } from '@tanstack/react-router'
import { useEffect, useMemo, useRef } from 'react'

import type { Citation } from '@/api/types'
import { snippetText, stripLeadingName, withoutTableRows } from '@/lib/snippet'
import { windowSlice } from '@/lib/table-slice'
import { tableMeta, windowRows } from '@/lib/page-table'
import { citationKey } from '@/lib/citation'
import { citationSearch } from '@/lib/sourceView'
import { pageLabel } from '@/lib/format'
import { isTypingTarget } from '@/lib/keys'
import { useMoreBelow } from '@/hooks/useMoreBelow'

import type { DocumentRef } from './Answer'
import { CitationPanel } from './CitationPanel'
import { CopyButton } from './CopyButton'
import { Sheet } from './Sheet'
import { HOVER_STEP } from './button'
import { CloseButton } from './ui'

/** Which source the answer called this one, and the question the fragment answered. */
export type SourceMeta = {
  /** The number the answer printed next to this citation, `[n]`. */
  number: number
  /** The question that found it: the fallback for a source the answer never cited. */
  question: string
  /** The sentence that cited it, so the panel shows what is being checked. */
  claim?: string
}

/**
 * The name the document screen shows: the server's one rule, carried by the citation.
 *
 * Two absences, two sentences. A document the index no longer has is «недоступен», and the
 * panel stops offering its page. A fragment of a live turn has no name because nothing has
 * named it yet — the answer is still arriving — and saying it is gone would be a verdict
 * about a document nothing has looked up.
 */
function documentTitleOf(ref: DocumentRef | undefined): string {
  if (ref?.title) return ref.title
  if (ref?.missing) return 'Документ недоступен'
  if (ref?.unnamed) return 'Источник ещё не назван'
  return 'Документ'
}

function documentTitle(documents: Map<string, DocumentRef>, documentId: string): string {
  return documentTitleOf(documents.get(documentId))
}

/**
 * The passage behind a citation, next to the answer rather than on top of it. On a wide
 * screen this is a column with tabs; on a phone it is a sheet that leaves the dialogue
 * visible. Nothing here locks the page: reading a source is not a mode.
 */
export function VerificationDock({
  open,
  activeKey,
  documents,
  sources,
  onActivate,
  onClose,
  onCloseAll,
  className = '',
}: {
  open: readonly Citation[]
  activeKey: string | null
  documents: Map<string, DocumentRef>
  /** The answer's own numbering of its sources (`[1]`, `[2]`), by citation key. */
  sources: Map<string, SourceMeta>
  onActivate: (key: string) => void
  onClose: (key: string) => void
  onCloseAll: () => void
  className?: string
}) {
  const active =
    open.find((citation) => {
      const key = citationKey(citation)
      return (
        key === activeKey ||
        `${citation.document_id}:${citation.page_from}:${citation.page_to}` === activeKey
      )
    }) ?? open.at(-1)
  const activeTab = active ? citationKey(active) : null

  // Enter and C are what a reader reaches for once they have read: the page, and the text.
  // They answer only when the panel itself holds focus; the buttons inside it press their
  // own keys, and the composer keeps its letters.
  const panelRef = useRef<HTMLElement>(null)
  const bodyRef = useRef<HTMLDivElement>(null)
  /** A passage longer than the panel keeps its own scrollbar — and says there is more. */
  const more = useMoreBelow(bodyRef, activeTab)
  const navigate = useNavigate()
  const copyRef = useRef<HTMLButtonElement>(null)

  // What the panel is about to show, and what its footer offers: the passage scrolls
  // inside the panel, so the two ways out of it cannot scroll with it.
  const activeDocument = active ? documents.get(active.document_id) : undefined
  const name = documentTitleOf(activeDocument)
  // A fragment of a live turn has no name yet because nothing has named it: it is not a
  // document that disappeared, so the panel keeps its way out to the page.
  const gone = activeDocument?.missing === true
  const pageRange = active ? pageLabel(active.page_from, active.page_to) : ''
  const quoted = useMemo(
    () =>
      // `snippet_plain` is the window cut from plain text; `snippet` may be markup on a
      // citation recorded before the field existed, and `snippetText` only then takes the
      // compatibility path - a table row stays rows instead of being glued into a paragraph.
      active ? stripLeadingName(snippetText(active.snippet, active.snippet_plain), name) : '',
    [active, name],
  )
  // A citation whose window is a table is drawn as a grid, and its rows leave the quote:
  // the same numbers twice, the second time without headings, is what ADR-0118 removed.
  const window = active?.table_row
  const table = useMemo(() => (window ? windowRows(window) : []), [window])
  const previewMeta = useMemo(() => (window ? tableMeta(window) : undefined), [window])
  // What the panel prints under the grid: the same window without its table rows. When the
  // window was nothing but rows this is empty, and no paragraph is printed at all rather
  // than an empty one.
  const shown = useMemo(
    () => (table.length > 0 ? withoutTableRows(quoted) : quoted),
    [quoted, table.length],
  )
  // What the copy button takes. A fragment of a table copies as columns, headings first:
  // `«| Период · Сумма» — Договор` lands in a spreadsheet as one cell of text (ADR-0118).
  // Every other fragment keeps the quote and its source, which is what a reader citing an
  // answer needs.
  const copied = useMemo(
    () => (window ? windowSlice(window) : gone ? quoted : `«${quoted}» — ${name}, ${pageRange}`),
    [window, gone, quoted, name, pageRange],
  )
  useEffect(() => {
    if (open.length === 0 || !active) return
    const citation = { ...active }
    function onKey(event: KeyboardEvent) {
      if (event.metaKey || event.ctrlKey || event.altKey) return
      if (!panelRef.current?.contains(document.activeElement)) return
      if (isTypingTarget(event.target)) return
      if (event.key === 'Enter') {
        if (gone) return
        event.preventDefault()
        if (event.isComposing || event.keyCode === 229) return
        void navigate({
          to: '/corpus/$documentId',
          params: { documentId: citation.document_id },
          search: citationSearch(citation),
        })
        return
      }
      if (event.code === 'KeyC') {
        event.preventDefault()
        copyRef.current?.click()
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [active, gone, open.length, navigate])

  // J/K and the arrows walk the open sources, so a citation can be read without aiming.
  // The letters use the physical key (`event.code`) and answer only while the panel holds
  // the focus: a document-level single-letter shortcut has no way for the reader to opt out.
  useEffect(() => {
    if (open.length < 2) return
    function onKey(event: KeyboardEvent) {
      if (isTypingTarget(event.target)) return
      if (!panelRef.current?.contains(document.activeElement)) return
      const forward = event.code === 'KeyJ' || event.key === 'ArrowRight'
      const back = event.code === 'KeyK' || event.key === 'ArrowLeft'
      if (!forward && !back) return
      const index = open.findIndex((citation) => citationKey(citation) === activeTab)
      if (index === -1) return
      const next = (index + (forward ? 1 : -1) + open.length) % open.length
      const citation = open[next]
      if (citation) onActivate(citationKey(citation))
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, activeTab, onActivate])

  // `J`/`K` answer as soon as the panel is focused, which it is on the way in: the surface
  // hands focus to itself and back to the citation when it goes.
  const activeTabKey = active ? citationKey(active) : null
  useEffect(() => {
    if (!activeTabKey) return
    panelRef.current?.focus({ preventScroll: true })
  }, [activeTabKey])

  if (!active) return null

  const key = citationKey(active)
  const meta = sources.get(key)
  const activeIndex = open.findIndex((citation) => citationKey(citation) === key)

  /** The same walk as J/K, for a hand that is holding a pointer rather than a keyboard. */
  function step(direction: 1 | -1) {
    const next = open[(activeIndex + direction + open.length) % open.length]
    if (next) onActivate(citationKey(next))
  }

  return (
    <Sheet
      label="Проверка источников"
      onDismiss={onCloseAll}
      innerRef={panelRef}
      className={className}
    >
      {/* The panel names one source at a time. Titles in a scrolling tab strip were
          clipped to "ИТ…" and said nothing the number does not: the sources are counted,
          not compared. */}
      <header className="flex items-start gap-2 border-b border-rule px-4 pb-2.5 pt-2">
        {/* The same square the sources list prints: the reader clicked `[2]` and the panel
            has to be the thing they clicked, not a tab counted from scratch. */}
        {meta ? (
          <span
            aria-hidden="true"
            className="numeric mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-control border border-ink bg-ink font-mono text-caption text-sheet"
          >
            {meta.number}
          </span>
        ) : null}
        <div className="min-w-0 flex-1">
          <h2
            className="line-clamp-3 break-words font-serif text-title-sm leading-6 text-ink"
            title={documentTitle(documents, active.document_id)}
          >
            {documentTitle(documents, active.document_id)}
          </h2>
          <p className="numeric mt-1 font-mono text-caption text-ink-faint">
            {pageLabel(active.page_from, active.page_to)}
            {open.length > 1 ? ` · ${activeIndex + 1} из ${open.length}` : ''}
          </p>
        </div>
        <CloseButton label="Закрыть источник" onClick={() => onClose(key)} className="-mr-2" />
      </header>

      {open.length > 1 ? (
        <div className="flex items-center justify-between gap-2 border-b border-rule px-4 py-1.5">
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => step(-1)}
              aria-label="Предыдущий источник"
              aria-keyshortcuts="K"
              title="Предыдущий источник (K)"
              className={`flex size-11 items-center justify-center rounded-control text-read leading-none text-ink-soft transition-colors duration-150 ease-out-quick can-hover:${HOVER_STEP} can-hover:text-ink lg:size-8`}
            >
              ‹
            </button>
            <button
              type="button"
              onClick={() => step(1)}
              aria-label="Следующий источник"
              aria-keyshortcuts="J"
              title="Следующий источник (J)"
              className={`flex size-11 items-center justify-center rounded-control text-read leading-none text-ink-soft transition-colors duration-150 ease-out-quick can-hover:${HOVER_STEP} can-hover:text-ink lg:size-8`}
            >
              ›
            </button>
          </div>
          {/* The keys are spoken, not drawn: the arrows next to them already do the same
              thing. Escape and the sheet's drag handle close the whole panel; the header
              cross closes only the source being read. */}
        </div>
      ) : null}

      {/* The scroller is the flex item itself: a wrapper with a percentage height inside a
          shrunk flex item resolves against the size before the shrink, which let a long
          passage spill out of the panel instead of scrolling inside it. */}
      <div
        ref={bodyRef}
        className={`min-h-0 flex-1 overflow-y-auto px-4 py-3 ${more ? 'scroll-shade' : ''}`}
      >
        <CitationPanel
          key={key}
          citation={active}
          text={shown}
          rows={table}
          tableMeta={previewMeta}
          index={window?.index ?? 0}
          total={window?.total}
          gone={gone}
          question={meta?.question ?? ''}
          claim={meta?.claim}
        />
      </div>

      {/* The passage scrolls; its two ways out do not. `/` and `C` still work from the
          panel, but a reader who has just read the last line should not have to find the
          footer by scrolling to it. */}
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-x-2 gap-y-1 border-t border-rule px-4 py-2">
        <CopyButton
          text={copied}
          idle="Скопировать фрагмент с источником"
          done="Фрагмент с источником скопирован"
          shortcut="C"
          buttonRef={copyRef}
        />
        {gone || !active ? null : (
          <Link
            to="/corpus/$documentId"
            params={{ documentId: active.document_id }}
            // The page *and* the passage: the citation named both, and a link that drops
            // the blocks sends the reader to a page to search it by eye.
            search={citationSearch(active)}
            aria-keyshortcuts="Enter"
            title="Открыть страницу (Enter)"
            className="inline-flex min-h-11 shrink-0 items-center gap-1 whitespace-nowrap text-caption text-ink-soft underline decoration-rule underline-offset-4 transition-colors duration-150 ease-out-quick can-hover:text-ink can-hover:decoration-ink-faint lg:min-h-8"
          >
            Открыть страницу
            <span aria-hidden="true">→</span>
          </Link>
        )}
      </div>
    </Sheet>
  )
}
