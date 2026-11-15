import { Button, CloseButton } from '@/components/ui'
import { pagesLabel } from '@/lib/format'

/**
 * Find in the text: a compact inline capsule in the toolbar.
 *
 * It sits directly in the toolbar row instead of floating over the document or pushing
 * content down. The counter counts hits, not pages, and speaks the ordinal it is counting —
 * «3 из 40» is the reader's place in the matches. The arrows wrap: from the last hit the
 * next one is the first.
 */
export function FindBar({
  query,
  hits,
  hit,
  onQuery,
  onJump,
  onClose,
  deadEnd = false,
  className = '',
  windowed = false,
}: {
  query: string
  hits: number
  hit: number
  onQuery: (value: string) => void
  onJump: (index: number) => void
  onClose: () => void
  /**
   * This document has no answer, and the row under the strip says so and offers the corpus
   * (ADR-0109). The capsule then prints neither the count nor the arrows: on a 320px phone
   * «не найдено» and two dead arrows left the query field zero pixels wide — the reader
   * could not see the word they were told was not there. One statement, below, in words.
   */
  deadEnd?: boolean
  className?: string
  /** Only part of the document is loaded: the count is about those pages, and says so. */
  windowed?: boolean
}) {
  return (
    <div
      role="search"
      aria-label="Поиск по документу"
      className={`flex h-11 min-w-0 flex-1 items-center gap-1.5 rounded-control border border-rule-strong bg-sheet px-2 box-border has-[:focus-visible]:border-ink sm:flex-none sm:w-72 md:h-8 lg:w-80 ${className}`}
    >
      <label className="flex min-w-0 flex-1 items-center gap-1.5">
        <svg
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.6"
          className="size-4 shrink-0 text-ink-faint"
          aria-hidden="true"
        >
          <circle cx="11" cy="11" r="6.5" />
          <path d="m16 16 4.5 4.5" />
        </svg>
        <span className="sr-only">
          Найти в тексте документа, включая таблицы{windowed ? ' на показанных страницах' : ''}
        </span>
        <input
          autoFocus
          type="search"
          value={query}
          onChange={(event) => onQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Escape') {
              onClose()
              return
            }
            // Enter is the same gesture as the down arrow, Shift+Enter as the up one:
            // the reader who typed the word should not have to reach for the pointer.
            if (event.key === 'Enter' && hits > 0) {
              event.preventDefault()
              if (event.isComposing || event.keyCode === 229) return
              onJump(hit + (event.shiftKey ? -1 : 1))
            }
          }}
          placeholder="Найти в тексте и таблицах"
          className="w-full bg-transparent text-read text-ink placeholder:text-ink-faint focus-visible:outline-none md:text-small"
        />
      </label>
      {query.trim().length >= 2 && !deadEnd ? (
        <div className="flex shrink-0 items-center gap-0.5 text-caption text-ink-soft">
          <span className="numeric px-0.5 font-mono text-caption" aria-live="polite">
            {hits === 0 ? 'не найдено' : `${hit + 1} из ${hits}`}
            {/* A window is not the document: the count stops at the loaded pages, and a
                count that stops silently is a count that lies about the document. */}
            {windowed && hits > 0 ? (
              <span className="hidden pl-1 text-ink-faint sm:inline">на этих страницах</span>
            ) : null}
          </span>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => onJump(hit - 1)}
            disabled={hits === 0}
            aria-label="Предыдущее совпадение"
            title={hits === 0 ? 'Совпадений нет' : 'Предыдущее совпадение'}
            className="h-7 w-7 min-h-0 px-0 md:h-6 md:w-6"
          >
            ↑
          </Button>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => onJump(hit + 1)}
            disabled={hits === 0}
            aria-label="Следующее совпадение"
            title={hits === 0 ? 'Совпадений нет' : 'Следующее совпадение'}
            className="h-7 w-7 min-h-0 px-0 md:h-6 md:w-6"
          >
            ↓
          </Button>
        </div>
      ) : null}
      <CloseButton label="Закрыть поиск" onClick={onClose} size="sm" />
    </div>
  )
}

/**
 * A window of the document, and the two ways out of it.
 *
 * A citation may open a document at page 40 of 300; the strip says which pages are on
 * screen and lets the window move, so the reader is not asked to scroll a document that only
 * partly arrived. «Весь документ» drops the window for a corpus small enough to hold.
 */
export function WindowNav({
  from,
  to,
  pageCount,
  span,
  onShift,
  onShowAll,
}: {
  from: number
  to: number
  pageCount: number
  span: number
  onShift: (delta: number) => void
  onShowAll: () => void
}) {
  return (
    <div className="flex flex-wrap items-center gap-2 text-caption text-ink-faint">
      <span>Показаны: {pagesLabel(from, to)}</span>
      <Button variant="ghost" size="sm" onClick={() => onShift(-(span + 1))} disabled={from === 0}>
        ← Раньше
      </Button>
      <Button
        variant="ghost"
        size="sm"
        onClick={() => onShift(span + 1)}
        disabled={to >= pageCount - 1}
      >
        Позже →
      </Button>
      <Button variant="ghost" size="sm" onClick={onShowAll}>
        Весь документ
      </Button>
    </div>
  )
}
