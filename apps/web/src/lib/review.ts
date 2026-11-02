import type { Page, PageBlock } from '@/api/types'
import { bboxFraction, type FractionRect } from '@/lib/bbox'

/**
 * Which pages a reader should check before trusting the machine's reading of them.
 *
 * This is a report, not the chunker. It mirrors the two rules the chunker runs — a page is
 * ordered by geometry only if some band separates it, and text of a boilerplate type is
 * dropped — and adds the one case the chunker cannot see at all: a block with no box.
 *
 * The numbers behind the thresholds are in `docs/experiments/2026-11-02-layout-audit.md`:
 * on 2 569 real pages a tenth have no band, and a third of those are pages with fewer than
 * three lines, where a straight y-sort is not a guess but the right answer.
 */

/** Same band as `reading_order.DEFAULT_GAP_RATIO`; a page is "cut" when a band is this wide. */
const GAP_RATIO = 0.02

/** A page this sparse cannot be read out of order: there is no order to get wrong. */
const MIN_BLOCKS = 3

/** Two lines of a header are a running head; a paragraph typed as one is a sentence. */
const LONG_TEXT = 120

/** Types the chunker drops by default. Keep in step with `LayoutSettings.drop_types`. */
const BOILERPLATE: ReadonlySet<string> = new Set(['header', 'footer', 'page_number'])

export type Doubt = 'empty' | 'order' | 'text' | 'boxes'

/** Worst first: a page with nothing on it is a bigger problem than a missing box. */
export const DOUBT_ORDER: readonly Doubt[] = ['empty', 'order', 'text', 'boxes']

export const DOUBT_WORD: Record<Doubt, string> = {
  empty: 'пусто',
  order: 'порядок',
  text: 'текст',
  boxes: 'рамки',
}

export type PageDoubt = { index: number; reasons: Doubt[] }

function hasText(block: PageBlock): boolean {
  return block.text.trim().length > 0
}

/**
 * The widest band that no box crosses along one axis, as a fraction of that axis.
 *
 * A band is measured between the far edge of everything seen so far and the near edge of
 * the next box, which is what makes two columns share a band and a paragraph plus a
 * full-width heading not.
 */
function widestBand(spans: readonly (readonly [number, number])[]): number {
  if (spans.length < 2) return 0
  const ordered = [...spans].sort((left, right) => left[0] - right[0])
  const low = Math.min(...ordered.map((span) => span[0]))
  const high = Math.max(...ordered.map((span) => span[1]))
  if (high <= low) return 0
  let reach = ordered[0]![1]
  let best = 0
  for (const [start, end] of ordered.slice(1)) {
    best = Math.max(best, start - reach)
    reach = Math.max(reach, end)
  }
  return best / (high - low)
}

function findsACut(rects: readonly FractionRect[]): boolean {
  const columns = widestBand(rects.map((rect) => [rect.x, rect.x + rect.width] as const))
  if (columns >= GAP_RATIO) return true
  const rows = widestBand(rects.map((rect) => [rect.y, rect.y + rect.height] as const))
  return rows >= GAP_RATIO
}

/**
 * Why a page is worth a look. Orders are checked first because a misplaced line is the
 * only defect that changes what the page says rather than how much of it survives.
 */
export function pageDoubts(page: Page): Doubt[] {
  if (page.blocks.length === 0) return ['empty']

  const reasons: Doubt[] = []
  // The cut is tested on every placed block, pictures included: a picture spanning the
  // gutter is exactly what makes the chunker fall back to a y-sort and read across columns.
  const placed = page.blocks
    .map((block) => bboxFraction(block.bbox, page))
    .filter((rect): rect is FractionRect => rect !== null)
  const body = page.blocks.filter(hasText)

  if (placed.length < page.blocks.length) reasons.push('boxes')

  if (body.length >= MIN_BLOCKS && placed.length === page.blocks.length && !findsACut(placed)) {
    reasons.push('order')
  }
  if (body.some((block) => BOILERPLATE.has(block.type) && block.text.length > LONG_TEXT)) {
    reasons.push('text')
  }
  return reasons.sort((left, right) => DOUBT_ORDER.indexOf(left) - DOUBT_ORDER.indexOf(right))
}

/** Every page that needs a reader, worst first, in document order within a reason. */
export function doubtsOf(pages: readonly Page[]): PageDoubt[] {
  return pages
    .map((page) => ({ index: page.index, reasons: pageDoubts(page) }))
    .filter((doubt) => doubt.reasons.length > 0)
    .sort(
      (left, right) =>
        DOUBT_ORDER.indexOf(left.reasons[0]!) - DOUBT_ORDER.indexOf(right.reasons[0]!) ||
        left.index - right.index,
    )
}
