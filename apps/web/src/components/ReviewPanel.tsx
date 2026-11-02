import { useMemo, useState } from 'react'

import type { Page } from '@/api/types'
import { pageLabel } from '@/lib/format'
import { DOUBT_ORDER, DOUBT_WORD, doubtsOf, type Doubt, type PageDoubt } from '@/lib/review'

import { Button } from './ui'

const LEGEND: Record<Doubt, string> = {
  empty: 'ничего не распознано',
  order: 'разрез не нашёлся, строки могут читаться поперёк колонок',
  text: 'шапка или колонтитул несёт смысл и будет выброшен',
  boxes: 'у блока нет координат, страницу нечем разметить',
}

/** A reason and the pages that carry it: the reason is the fact, a page is an instance. */
function groups(doubts: PageDoubt[]): { reason: Doubt; pages: number[] }[] {
  return DOUBT_ORDER.map((reason) => ({
    reason,
    pages: doubts.filter((doubt) => doubt.reasons.includes(reason)).map((doubt) => doubt.index),
  })).filter((group) => group.pages.length > 0)
}

/**
 * The pages whose reading the machine got wrong or cannot decide, in its own words.
 *
 * It is a report, not a workbench: a reader sees how many pages are worth a look, opens
 * the list, lands on the page. Editing the layout is a later step — a page version needs
 * a server that keeps it (ADR-0044), and a screen that pretends to save is worse than one
 * that only points.
 *
 * Silent loss is why this exists at all: a dropped header takes two per cent of the
 * corpus' text with it, and nothing on the page says so.
 */
export function ReviewPanel({
  pages,
  onGoToPage,
}: {
  pages: readonly Page[]
  /** A page is a place inside the document, so the list only moves the reader there. */
  onGoToPage: (index: number) => void
}) {
  const doubts = useMemo(() => doubtsOf(pages), [pages])
  const [open, setOpen] = useState(false)

  // A document whose reading is clean says nothing: a zero here would be a badge, not news.
  if (doubts.length === 0) return null

  const sorted = groups(doubts)

  return (
    <section
      className="border-t border-rule pt-3"
      aria-labelledby="review-heading"
      data-review-panel
    >
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <p id="review-heading" className="text-caption text-ink-soft">
          Разметка: <span className="numeric">{doubts.length}</span>{' '}
          {doubts.length === 1 ? 'страница' : 'страниц'} стоит проверить
        </p>
        <Button
          variant="ghost"
          size="sm"
          aria-expanded={open}
          aria-controls="review-list"
          onClick={() => setOpen((current) => !current)}
        >
          {open ? 'Скрыть' : 'Показать'}
        </Button>
      </div>

      {open ? (
        <div id="review-list" className="mt-3 space-y-2">
          {sorted.map((group) => (
            <div key={group.reason} className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
              <p className="rule-label w-24 shrink-0">
                {DOUBT_WORD[group.reason]} <span className="numeric">{group.pages.length}</span>
              </p>
              <p className="flex flex-wrap items-baseline gap-x-2 gap-y-1 font-mono text-caption">
                {group.pages.map((index) => (
                  <button
                    key={index}
                    type="button"
                    className="numeric rounded-control px-1 text-ink-soft underline decoration-rule-strong decoration-dotted underline-offset-4 transition-colors duration-150 ease-out-quick hover:text-ink hover:decoration-ink"
                    onClick={() => onGoToPage(index)}
                    aria-label={`Страница ${index + 1}`}
                    data-review-page={index}
                  >
                    {pageLabel(index, index).replace('стр. ', '')}
                  </button>
                ))}
              </p>
            </div>
          ))}
          <div className="space-y-0.5 pt-1 text-caption text-ink-faint">
            {sorted.map((group) => (
              <p key={group.reason} className="max-w-measure">
                <span className="text-ink-soft">{DOUBT_WORD[group.reason]}</span> —{' '}
                {LEGEND[group.reason]}.
              </p>
            ))}
          </div>
        </div>
      ) : null}
    </section>
  )
}
