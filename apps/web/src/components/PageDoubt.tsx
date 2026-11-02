import { doubtWords, type Doubt } from '@/lib/review'

/**
 * The receipt for a click: the list said page 40 is worth a look, this says why, in one word.
 *
 * It carries no button and no badge count: the sentence lives in the list once, and a page
 * that repeats it turns a report into decoration. A page with nothing to report renders
 * nothing at all, so the note is a fact about this page, not a frame around every one.
 */
export function PageDoubt({ reasons }: { reasons: readonly Doubt[] }) {
  if (reasons.length === 0) return null
  return (
    <p className="mb-2 flex flex-wrap items-baseline gap-x-2 text-caption text-ink-faint">
      <span className="rule-label">Разметка</span>
      <span>{doubtWords(reasons)}</span>
    </p>
  )
}
