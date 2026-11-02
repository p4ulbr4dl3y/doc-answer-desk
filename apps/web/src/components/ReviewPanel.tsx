import { useState } from 'react'

import type { CorrectionPage } from '@/api/types'
import { pageLabel } from '@/lib/format'
import { DOUBT_NOTE, DOUBT_ORDER, DOUBT_WORD, type Doubt } from '@/lib/review'

import { Button } from './ui'

/** A reason and the pages that carry it: the reason is the fact, a page is an instance. */
function groups(pages: readonly CorrectionPage[]): { reason: Doubt; pages: number[] }[] {
  return DOUBT_ORDER.map((reason) => ({
    reason,
    pages: pages.filter((page) => page.reasons.includes(reason)).map((page) => page.index),
  })).filter((group) => group.pages.length > 0)
}

/**
 * The pages whose reading the machine got wrong or cannot decide, in its own words.
 *
 * A report, not a workbench: a reader sees how many pages are worth a look, opens the list,
 * lands on the page and corrects it there. The reasons and the revisions come from the
 * server (`/documents/{id}/review`), which is also the code that will chunk the page — the
 * list cannot promise a check the chunker does not perform.
 *
 * Silent loss is why this exists at all: a dropped header takes two per cent of the
 * corpus' text with it, and nothing on the page says so.
 */
export function ReviewPanel({
  pages,
  corrected,
  onGoToPage,
}: {
  /** The server's report: one row per page that needs a reader. */
  pages: readonly CorrectionPage[]
  /** How many pages of this document are already a person's; zero says nothing. */
  corrected: number
  /** A page is a place inside the document, so the list only moves the reader there. */
  onGoToPage: (index: number) => void
}) {
  const [open, setOpen] = useState(false)

  // A document whose reading is clean says nothing: a zero here would be a badge, not news.
  if (pages.length === 0) return null

  const sorted = groups(pages)

  return (
    <section
      className="border-t border-rule pt-3"
      aria-labelledby="review-heading"
      data-review-panel
    >
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <p id="review-heading" className="text-caption text-ink-soft">
          Разметка: <span className="numeric">{pages.length}</span>{' '}
          {pages.length === 1 ? 'страница' : 'страниц'} стоит проверить
          {corrected > 0 ? (
            <>
              {' · '}
              {/* One form for every count: «исправлено 1» needs no agreement, «1 исправлена»
                  makes a reader stop at a line that is only reporting a number. */}
              исправлено <span className="numeric">{corrected}</span>
            </>
          ) : null}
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
                {DOUBT_NOTE[group.reason]}.
              </p>
            ))}
          </div>
        </div>
      ) : null}
    </section>
  )
}
