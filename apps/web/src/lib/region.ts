import type { RegionReport } from '@/api/types'
import type { PageSize } from '@/lib/bbox'

import { draftBlock, type DraftBlock } from './corrections'

/** A rectangle a person drew on a scan, in the page's own units (not fractions). */
export type RegionBox = { x0: number; y0: number; x1: number; y1: number }

/**
 * The smallest drag worth a model call, as a share of the page.
 *
 * A drag under a couple of percent is a click that slipped, and the engine would answer
 * about a smudge. The server has its own floor in pixels; this one exists so a stray drag
 * never leaves the screen waiting.
 */
export const MIN_REGION_FRACTION = 0.02

/**
 * The rectangle between two points of a drag, in page units, or `null` when it is a slip.
 *
 * The viewer works in fractions of the raster because the raster's size is whatever
 * `max_side` produced; the engine and the store want the page's own units. One conversion,
 * here, so the box a person drew and the box the server clips cannot disagree.
 */
export function regionBox(
  page: PageSize,
  from: { x: number; y: number },
  to: { x: number; y: number },
): RegionBox | null {
  const width = Math.abs(from.x - to.x)
  const height = Math.abs(from.y - to.y)
  if (width < MIN_REGION_FRACTION || height < MIN_REGION_FRACTION) return null
  if (page.width <= 0 || page.height <= 0) return null
  const left = Math.min(from.x, to.x) * page.width
  const top = Math.min(from.y, to.y) * page.height
  return {
    x0: Math.round(left),
    y0: Math.round(top),
    x1: Math.round(left + width * page.width),
    y1: Math.round(top + height * page.height),
  }
}

/**
 * The blocks a region read, as blocks an editor can hold.
 *
 * Nothing is accepted yet: this is a draft, and the page is written by the same save as any
 * other correction. A region block keeps the place it was cut from (`bbox`) so a citation can
 * point at it, and the id is minted here because the same region may be read twice — two
 * blocks with one id would collide on the page.
 */
export function regionDraft(blocks: RegionReport['blocks'], seed: string): DraftBlock[] {
  return blocks.map((block, position) =>
    draftBlock({
      id: `${seed}-${position}`,
      type: block.type,
      text: block.text,
      // The report answers with a named box; the page stores four numbers. Both are the
      // same rectangle, and only one of them can be written back.
      bbox: block.bbox ? [block.bbox.x0, block.bbox.y0, block.bbox.x1, block.bbox.y1] : null,
    }),
  )
}
