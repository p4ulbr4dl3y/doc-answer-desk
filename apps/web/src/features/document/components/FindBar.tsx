import { Button, CloseButton } from '@/components/ui'
import { pagesLabel } from '@/lib/format'

/**
 * Find in the text, on the one sticky strip the screen allows while it is open.
 *
 * The counter counts hits, not pages, and speaks the ordinal it is counting — «3 из 40» is
 * the reader's place in the matches, not a number they have to work out. The arrows wrap:
 * from the last hit the next one is the first, because a search that stops at the end makes
 * the reader scroll back to the beginning by hand.
 */
export function FindBar({
  query,
  hits,
  hit,
  onQuery,
  onJump,
  onClose,
}: {
  query: string
  hits: number
  hit: number
  onQuery: (value: string) => void
  onJump: (index: number) => void
  onClose: () => void
}) {
  return (
    <div
      data-sticky-chrome="true"
      className="sticky top-[env(safe-area-inset-top)] z-10 -mx-1 bg-paper px-1 py-2 md:top-14"
    >
      <div className="flex flex-wrap items-center gap-2">
        <label className="min-w-0 flex-1">
          <span className="sr-only">Найти в тексте документа</span>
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
                onJump(hit + (event.shiftKey ? -1 : 1))
              }
            }}
            placeholder="Найти в тексте"
            className="field"
          />
        </label>
        {query.trim().length >= 2 ? (
          <div className="flex items-center gap-1 text-caption text-ink-soft">
            <span className="numeric px-1 font-mono" aria-live="polite">
              {hits === 0 ? 'не найдено' : `${hit + 1} из ${hits}`}
            </span>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => onJump(hit - 1)}
              disabled={hits === 0}
              aria-label="Предыдущее совпадение"
              title={hits === 0 ? 'Совпадений нет' : 'Предыдущее совпадение'}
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
            >
              ↓
            </Button>
          </div>
        ) : null}
        <CloseButton label="Закрыть поиск" onClick={onClose} />
      </div>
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
