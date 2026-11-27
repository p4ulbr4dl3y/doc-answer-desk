/**
 * Where an OCR block sits on a page, and how to draw it over a raster of any size.
 *
 * The store keeps a bbox in the page frame (`Page.width` x `Page.height`), while the
 * viewer renders the same page at whatever long side it asked for. The bridge is a
 * fraction of the page: it survives a different DPI, a different `max_side` and a re-render
 * after a cache miss, so a highlight cannot drift away from the word it marks.
 */

export type PageSize = { width: number; height: number }

/** A rectangle in fractions of the page: `0..1` on both axes. */
export type FractionRect = { x: number; y: number; width: number; height: number }

function clamp01(value: number): number {
  return Math.min(1, Math.max(0, value))
}

/**
 * Six decimals is far below one pixel on any real page, and it keeps CSS and assertions
 * from inheriting binary noise such as `0.19999999999999998`.
 */
function round6(value: number): number {
  return Math.round(value * 1e6) / 1e6
}

/**
 * A bbox as page fractions, or `null` when there is nothing drawable.
 *
 * A legacy document may have geometry `0x0`, and OCR occasionally reports a box that
 * overruns the page by a pixel; both are facts about old data, not errors to throw at a
 * reader. A reversed box (bottom-right stored first) is normalized rather than dropped.
 */
export function bboxFraction(
  bbox: readonly number[] | null | undefined,
  page: PageSize,
): FractionRect | null {
  if (!bbox || bbox.length !== 4) return null
  if (page.width <= 0 || page.height <= 0) return null
  const [x0, y0, x1, y1] = bbox
  if (x0 === undefined || y0 === undefined || x1 === undefined || y1 === undefined) return null
  if (![x0, y0, x1, y1].every((value) => Number.isFinite(value))) return null
  const left = clamp01(Math.min(x0, x1) / page.width)
  const right = clamp01(Math.max(x0, x1) / page.width)
  const top = clamp01(Math.min(y0, y1) / page.height)
  const bottom = clamp01(Math.max(y0, y1) / page.height)
  const width = right - left
  const height = bottom - top
  if (width <= 0 || height <= 0) return null
  return {
    x: round6(left),
    y: round6(top),
    width: round6(width),
    height: round6(height),
  }
}

/**
 * The same box in pixels of a raster rendered at `rendered` size.
 *
 * Hex/percent layouts use `bboxFraction`; this form exists for callers that measure the
 * image themselves (scroll-into-view, hit testing) and for proving the scale in tests.
 */
export function scaleBBox(
  bbox: readonly number[] | null | undefined,
  page: PageSize,
  rendered: PageSize,
): FractionRect | null {
  if (rendered.width <= 0 || rendered.height <= 0) return null
  const fraction = bboxFraction(bbox, page)
  if (!fraction) return null
  return {
    x: round6(fraction.x * rendered.width),
    y: round6(fraction.y * rendered.height),
    width: round6(fraction.width * rendered.width),
    height: round6(fraction.height * rendered.height),
  }
}
