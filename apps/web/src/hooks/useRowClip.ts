import { useLayoutEffect, useState, type RefObject } from 'react'

/**
 * The height at which a table's box ends on a row boundary.
 *
 * A table is cut so the reader sees whole rows. The old rule counted rows in the data -
 * "more than six, so cut it" - and the number that height holds is a fact about the layout,
 * not about the data: the same seven rows are three on a phone and seven on a sheet, so the
 * clip cut a table that had already ended and left half a row on screen.
 *
 * Measured, then: the top of the first row that will not be shown *is* the clip, because it
 * is a row boundary whatever the row heights, the font the system chose and the `rowspan`
 * above it. Returns `null` when the table is short enough to stand whole.
 */
export function useRowClip(
  ref: RefObject<HTMLElement | null>,
  key: unknown,
  maxRows: number,
): number | null {
  const [height, setHeight] = useState<number | null>(null)

  useLayoutEffect(() => {
    const box = ref.current
    if (!box) return

    let frame = 0
    const measure = () => {
      frame = 0
      const rows = box.querySelectorAll('tbody tr')
      if (rows.length <= maxRows) {
        setHeight(null)
        return
      }
      const first = rows[maxRows]
      if (!first) {
        setHeight(null)
        return
      }
      const boxTop = box.getBoundingClientRect().top
      const rowTop = first.getBoundingClientRect().top
      // `scrollTop` is what the reader has already scrolled past: the boundary is where the
      // row begins in the table, not where it happens to be in the viewport.
      const limit = Math.round(rowTop - boxTop + box.scrollTop)
      setHeight(limit > 0 ? limit : null)
    }
    const schedule = () => {
      if (frame) return
      frame = window.requestAnimationFrame(measure)
    }

    measure()
    const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(schedule) : undefined
    observer?.observe(box)
    window.addEventListener('resize', schedule)
    return () => {
      if (frame) window.cancelAnimationFrame(frame)
      observer?.disconnect()
      window.removeEventListener('resize', schedule)
    }
  }, [ref, key, maxRows])

  return height
}
