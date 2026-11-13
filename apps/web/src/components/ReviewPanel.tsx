import { useState } from 'react'

import type { CorrectionPage } from '@/api/types'
import { pageLabel, plural } from '@/lib/format'
import { DOUBT_NOTE, DOUBT_ORDER, doubtWord, type Doubt } from '@/lib/review'

import { Button } from './ui'

/** A reason and the pages that carry it: the reason is the fact, a page is an instance. */
function groups(pages: readonly CorrectionPage[]): { reason: Doubt; pages: number[] }[] {
  return DOUBT_ORDER.map((reason) => ({
    reason,
    pages: pages.filter((page) => page.reasons.includes(reason)).map((page) => page.index),
  })).filter((group) => group.pages.length > 0)
}

/** One form with noun and predicate agreement for human corrections. */
function CorrectedLabel({ count }: { count: number }) {
  const verb = plural(count, 'исправлена', 'исправлено', 'исправлено')
  const noun = plural(count, 'страница', 'страницы', 'страниц')
  return (
    <>
      {verb} <span className="numeric">{count}</span> {noun}
    </>
  )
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
  next,
  onReview,
  reindexed,
  reindexing,
}: {
  /** The server's report: one row per page that needs a reader. */
  pages: readonly CorrectionPage[]
  /** How many pages of this document are already a person's; zero says nothing. */
  corrected: number
  /** A page is a place inside the document, so the list only moves the reader there. */
  onGoToPage: (index: number) => void
  /**
   * The page the report still asks for, next after the one on screen (ADR-0109). Absent
   * while a draft is open: another page must not cost the reader the one they are typing.
   */
  next?: number | null
  /** Go to that page and open it for correction: one step, not a hunt through the list. */
  onReview?: (index: number) => void
  /** How many chunks the last rebuild wrote; absent until one ran. */
  reindexed?: number | null
  /** Rebuild is in flight: say what is happening without offering a second trigger. */
  reindexing?: boolean
}) {
  const [open, setOpen] = useState(false)

  // A corrected page stays in the payload so its revision can be reached, but it is not a
  // page «стоит проверить»: counting it would tell the reader there is work where a person
  // already finished it.
  const doubtful = pages.filter((page) => page.reasons.length > 0)

  // A document whose reading is clean says nothing: a zero here would be a badge, not news.
  if (doubtful.length === 0 && corrected === 0) return null

  const sorted = groups(doubtful)

  return (
    <section
      className="border-t border-rule pt-3"
      aria-labelledby="review-heading"
      data-review-panel
    >
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <p id="review-heading" className="text-caption text-ink-soft">
          {doubtful.length === 0 ? (
            <>
              Разметка: <CorrectedLabel count={corrected} />
            </>
          ) : (
            <>
              Разметка: <span className="numeric">{doubtful.length}</span>{' '}
              {plural(doubtful.length, 'страница', 'страницы', 'страниц')} стоит проверить
              {corrected > 0 ? (
                <>
                  {' · '}
                  <CorrectedLabel count={corrected} />
                </>
              ) : null}
            </>
          )}
        </p>
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          {reindexing ? (
            <span role="status" className="text-caption text-ink-faint">
              Обновляю поиск…
            </span>
          ) : null}
          {reindexed != null ? (
            <span className="text-caption text-ink-faint" data-review-reindexed>
              фрагментов: <span className="numeric">{reindexed}</span>
            </span>
          ) : null}
          {next != null && onReview ? (
            <Button variant="secondary" size="sm" onClick={() => onReview(next)} data-review-next>
              Проверить страницу <span className="numeric">{next + 1}</span>
            </Button>
          ) : null}
          {doubtful.length > 0 ? (
            <Button
              variant="ghost"
              size="sm"
              aria-expanded={open}
              aria-controls="review-list"
              onClick={() => setOpen((current) => !current)}
            >
              {open ? 'Скрыть' : 'Показать'}
            </Button>
          ) : null}
        </div>
      </div>

      {open ? (
        <div id="review-list" className="mt-3 space-y-2">
          {sorted.map((group) => (
            <div key={group.reason} className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
              <p className="rule-label w-24 shrink-0">
                {doubtWord(group.reason)} <span className="numeric">{group.pages.length}</span>
              </p>
              <p className="flex flex-wrap items-baseline gap-x-2 gap-y-1 font-mono text-caption">
                {group.pages.map((index) => (
                  <button
                    key={index}
                    type="button"
                    className="numeric inline-flex min-h-11 min-w-11 items-center justify-center rounded-control px-1.5 text-ink-soft underline decoration-rule-strong decoration-dotted underline-offset-4 transition-colors duration-150 ease-out-quick can-hover:text-ink can-hover:decoration-ink md:min-h-7 md:min-w-0"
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
                <span className="text-ink-soft">{doubtWord(group.reason)}</span> —{' '}
                {DOUBT_NOTE[group.reason]}.
              </p>
            ))}
          </div>
        </div>
      ) : null}
    </section>
  )
}
