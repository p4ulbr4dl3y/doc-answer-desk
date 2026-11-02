import { Link } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent } from 'react'

import type { Citation } from '@/api/types'
import { cleanSnippet, snippetText, stripLeadingName } from '@/lib/answer'
import { citationKey } from '@/lib/citation'
import { highlight } from '@/lib/document'
import { pageLabel } from '@/lib/format'
import { isTypingTarget } from '@/lib/keys'

import type { DocumentRef } from './Answer'
import { CopyButton } from './CopyButton'

/** Which source the answer called this one, and the question the fragment answered. */
export type SourceMeta = {
  /** The number the answer printed next to this citation, `[n]`. */
  number: number
  /** The question that found it, so the passage can mark the words it answered. */
  question: string
}

/** The name the document screen shows: the OCR heading, else the stored title. */
function documentTitleOf(ref: DocumentRef | undefined): string {
  if (ref?.missing) return 'Документ недоступен'
  return ref?.title ?? 'Документ'
}

/** The name the document screen shows: the OCR heading, else the stored title. */
function documentTitle(documents: Map<string, DocumentRef>, documentId: string): string {
  const ref = documents.get(documentId)
  if (ref?.missing) return 'Документ недоступен'
  return ref?.title ?? 'Документ'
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
  const active = open.find((citation) => citationKey(citation) === activeKey) ?? open.at(-1)
  const activeTab = active ? citationKey(active) : null

  // Escape closes the sheet, as it closes every transient surface on the screen.
  const closeAll = useRef(onCloseAll)
  useEffect(() => {
    closeAll.current = onCloseAll
  }, [onCloseAll])
  useEffect(() => {
    if (open.length === 0) return
    function onKey(event: KeyboardEvent) {
      if (event.key === 'Escape') closeAll.current()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open.length])

  // J/K and the arrows walk the open sources, so a citation can be read without aiming.
  useEffect(() => {
    if (open.length < 2) return
    function onKey(event: KeyboardEvent) {
      if (isTypingTarget(event.target)) return
      const forward = event.key === 'j' || event.key === 'J' || event.key === 'ArrowRight'
      const back = event.key === 'k' || event.key === 'K' || event.key === 'ArrowLeft'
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

  // The sheet follows the finger instead of jumping: a drag that ends past the threshold
  // dismisses it, a short one relaxes back. Without the follow, a swipe feels like the
  // sheet ignored it and then vanished.
  // The panel is a region that appears: focus follows it, the way it follows a dialog,
  // so a reader on a keyboard is where they are looking and `J`/`K` answer at once.
  // `preventScroll` keeps the window where the reader left it.
  const panelRef = useRef<HTMLElement>(null)
  const activeTabKey = active ? citationKey(active) : null
  useEffect(() => {
    if (!activeTabKey) return
    panelRef.current?.focus({ preventScroll: true })
  }, [activeTabKey])

  const [drag, setDrag] = useState(0)
  const gesture = useRef<{ startY: number; startedAt: number } | null>(null)

  if (!active) return null

  const key = citationKey(active)
  const meta = sources.get(key)
  const activeIndex = open.findIndex((citation) => citationKey(citation) === key)

  /** The same walk as J/K, for a hand that is holding a pointer rather than a keyboard. */
  function step(direction: 1 | -1) {
    const next = open[(activeIndex + direction + open.length) % open.length]
    if (next) onActivate(citationKey(next))
  }

  function dragStart(event: ReactPointerEvent<HTMLDivElement>) {
    // A mouse does not drag a bottom sheet; it clicks or scrolls.
    if (event.pointerType === 'mouse') return
    // A touch pointer is captured by its target implicitly, so the move and up events keep
    // arriving at the handle after the finger has left it.
    gesture.current = { startY: event.clientY, startedAt: event.timeStamp }
  }

  function dragMove(event: ReactPointerEvent<HTMLDivElement>) {
    if (!gesture.current) return
    setDrag(Math.max(0, event.clientY - gesture.current.startY))
  }

  function dragEnd(event: ReactPointerEvent<HTMLDivElement>) {
    const start = gesture.current
    gesture.current = null
    if (!start) return
    const distance = event.clientY - start.startY
    const elapsed = Math.max(event.timeStamp - start.startedAt, 1)
    setDrag(0)
    // A flick counts even when it is short: velocity is what the hand meant.
    if (distance > 60 || (distance > 20 && distance / elapsed > 0.5)) onClose(key)
  }

  return (
    <aside
      ref={panelRef}
      tabIndex={-1}
      aria-label="Проверка источников"
      style={{ transform: drag > 0 ? `translateY(${drag}px)` : undefined }}
      className={`outline-none fixed inset-x-0 bottom-[calc(3.5rem+env(safe-area-inset-bottom))] z-30 flex max-h-[70dvh] flex-col rounded-t-panel border border-rule-strong bg-sheet shadow-pop lg:sticky lg:top-20 lg:max-h-[calc(100dvh-7rem)] lg:self-start lg:rounded-panel lg:border-rule lg:shadow-none ${
        drag > 0 ? '' : 'transition-transform duration-150 ease-out-quick'
      } ${className}`}
    >
      <div
        className="flex touch-none items-center justify-center py-1.5 lg:hidden"
        onPointerDown={dragStart}
        onPointerMove={dragMove}
        onPointerUp={dragEnd}
        onPointerCancel={dragEnd}
      >
        <span className="h-1 w-10 rounded-full bg-rule-strong" aria-hidden="true" />
      </div>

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
        <button
          type="button"
          onClick={() => onClose(key)}
          aria-label="Закрыть источник"
          className="-mr-2 flex size-11 shrink-0 items-center justify-center rounded-control text-title leading-none text-ink-faint can-hover:bg-paper can-hover:text-ink lg:size-8"
        >
          ×
        </button>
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
              className="flex size-11 items-center justify-center rounded-control text-read leading-none text-ink-soft transition-colors duration-150 ease-out-quick can-hover:bg-paper can-hover:text-ink lg:size-8"
            >
              ‹
            </button>
            <button
              type="button"
              onClick={() => step(1)}
              aria-label="Следующий источник"
              aria-keyshortcuts="J"
              title="Следующий источник (J)"
              className="flex size-11 items-center justify-center rounded-control text-read leading-none text-ink-soft transition-colors duration-150 ease-out-quick can-hover:bg-paper can-hover:text-ink lg:size-8"
            >
              ›
            </button>
          </div>
          {/* The keys are spoken, not drawn: the arrows next to them already do the same
              thing, and a pair of key caps would be the second statement of one action in
              the width of a 320px panel. `aria-keyshortcuts` reaches the reader who needs
              it; a mouse reader learns nothing from two letters they cannot press. */}
          <button
            type="button"
            onClick={onCloseAll}
            className="min-h-11 shrink-0 text-caption text-ink-faint transition-colors duration-150 ease-out-quick can-hover:text-ink lg:min-h-8"
          >
            Закрыть все
          </button>
        </div>
      ) : null}

      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3">
        <CitationPanel
          key={key}
          citation={active}
          document={documents.get(active.document_id)}
          question={meta?.question ?? ''}
        />
      </div>
    </aside>
  )
}

/**
 * One source, read without losing the answer that cited it: the quoted passage, and one
 * way to the page it came from. The page itself belongs to the document screen, which is
 * built to show a page; a copy of it inside a dock competed with that screen and made
 * every source look like a place to stay.
 */
function CitationPanel({
  citation,
  document: documentRef,
  question,
}: {
  citation: Citation
  document: DocumentRef | undefined
  question: string
}) {
  const gone = documentRef?.missing === true
  const pageRange = pageLabel(citation.page_from, citation.page_to)
  const name = documentTitleOf(documentRef)
  const passage = useMemo(
    () => highlight(stripLeadingName(snippetText(citation.snippet), name), question),
    [citation.snippet, question, name],
  )
  // The store keeps a fragment, not the page: a quote that stops mid-sentence is not the
  // source running out, and a reader who thinks it is will not go looking for the rest.
  // `snippetText` finishes every such quote with `…`, so the test is on what the server kept.
  const stored = cleanSnippet(citation.snippet)
  const cut = stored.length > 0 && !/[.!?…»)]\s*$/u.test(stored.trim())

  return (
    <div className="space-y-4">
      <section>
        {/* The quoted passage is the evidence, so it comes first: the source is already
            named above, and a row of controls over the quote only delayed it. The marker
            stays a rule on the left, never a coloured box. */}
        <blockquote className="border-l-2 border-marker pl-3">
          {/* The sheet is as wide as the phone and, on a tablet, as wide as the viewport:
              the quote keeps the reading measure it shares with the answer. */}
          <p className="max-w-measure whitespace-pre-wrap break-words font-serif text-read text-ink [hyphens:auto]">
            {passage.map((segment, index) =>
              segment.hit ? (
                // The highlighter is the product's own mark for "this is the text that
                // answered": the same sweep a hit in a list gets, not a colour of its own.
                <mark key={index} className="highlight text-ink">
                  {segment.text}
                </mark>
              ) : (
                <span key={index}>{segment.text}</span>
              ),
            )}
          </p>
        </blockquote>

        {gone ? (
          <p className="mt-2 text-caption leading-5 text-ink-faint">
            Документа больше нет ({pageRange}) — фрагмент сохранён вместе с ответом.
          </p>
        ) : null}

        {/* A quote that stops mid-sentence already ends with `…`, and the link below already
            leads to the rest: saying "this is a fragment" a third time, on every source,
            costs a line of the panel's evidence. It stays for a reader who cannot see that
            the ellipsis and the link are saying it. */}
        {cut && !gone ? (
          <p className="sr-only">Цитата сохранена обрывком — целиком в документе.</p>
        ) : null}

        {/* The actions wrap: a refused copy grows into a word, and the way to the document
            must not be pushed out of the panel by it. */}
        <div className="mt-1 flex flex-wrap items-center justify-between gap-x-2 gap-y-1 border-t border-rule pt-1">
          <CopyButton
            text={snippetText(citation.snippet)}
            idle="Скопировать фрагмент"
            done="Фрагмент скопирован"
          />
          {gone ? null : (
            <Link
              to="/corpus/$documentId"
              params={{ documentId: citation.document_id }}
              search={{ page_from: citation.page_from, page_to: citation.page_to }}
              className="inline-flex min-h-11 shrink-0 items-center gap-1 whitespace-nowrap text-caption text-ink-soft underline decoration-rule underline-offset-4 transition-colors duration-150 ease-out-quick can-hover:text-ink can-hover:decoration-ink-faint lg:min-h-8"
            >
              Открыть документ
              <span aria-hidden="true">→</span>
            </Link>
          )}
        </div>
      </section>
    </div>
  )
}
