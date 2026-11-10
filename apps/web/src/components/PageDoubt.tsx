import type { Doubt } from '@/api/types'
import { doubtWords } from '@/lib/review'

/**
 * The receipt for a click: the list said page 40 is worth a look, this says why, in one word.
 *
 * It carries no button and no badge count: the sentence lives in the list once, and a page
 * that repeats it turns a report into decoration. A page with nothing to report renders
 * nothing at all, so the note is a fact about this page, not a frame around every one.
 *
 * The revision rides along because it is the one fact about a corrected page that is not on
 * the page: it says the text below is a person's, not the machine's, and it is the number a
 * second writer has to agree with.
 */
export function PageDoubt({
  reasons,
  revision = 0,
  className = 'mb-2',
}: {
  reasons: readonly Doubt[]
  /** 0 while the page is the machine's reading; the server's number once it is a person's. */
  revision?: number
  className?: string
}) {
  const words = doubtWords(reasons)
  if (words === '' && revision === 0) return null
  return (
    <p className={`flex flex-wrap items-baseline gap-x-2 text-caption text-ink-faint ${className}`}>
      {words === '' ? null : <span>{words}</span>}
      {revision > 0 ? (
        <span data-page-corrected>
          {/* A comma, not a middot: the revision is part of the same fact «исправлена
              человеком», not a second, unrelated measurement. */}
          исправлена человеком, ревизия <span className="numeric">{revision}</span>
        </span>
      ) : null}
    </p>
  )
}
