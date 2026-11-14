import { useLayoutEffect, useRef, useState, type RefObject } from 'react'

import { overflows } from '@/lib/table-fit'

/**
 * Whether the grid fits the box it stands in, measured rather than guessed from a column
 * count.
 *
 * ADR-0118 asks one question of a fragment: does the table's `min-content` fit the space?
 * Four columns of payments are 322 px, which fits a phone's 324 and not a citation panel's
 * 304 — the same table, the same column count, two different answers. Nothing about the data
 * can tell those apart, so the box is measured.
 *
 * The width the table *needs* is learned from a layout that overflows: a grid wider than its
 * box reports its content width in `scrollWidth`, and that number is the table's min-content.
 * A grid that fits reports the box's width instead, which says nothing about how small it
 * could get — so `needed` is only ever written while overflowing, and remembered.
 *
 * Remembering it is what makes the answer stable in both directions. Drawing records means
 * the grid is not in the document, so a widened window has nothing left to measure; without
 * the remembered width the preview would stay in records until it was remounted. With it,
 * only the box changes: `needed <= clientWidth` is a grid again, and the next overflowing
 * measurement refreshes the number.
 *
 * `key` is the content — different rows are a different table, and the width the last one
 * needed says nothing about this one.
 *
 * `useLayoutEffect` because the record layout corrects the grid before the first paint rather
 * than being a second state the reader watches arrive.
 */
export function useFitsAsGrid(ref: RefObject<HTMLElement | null>, key?: unknown): boolean {
  const [fits, setFits] = useState(true)
  // The widest the content has been seen to need. Not state: it feeds no render of its own,
  // and writing state from a measurement is a render loop.
  const needed = useRef(0)

  useLayoutEffect(() => {
    needed.current = 0
  }, [key])

  useLayoutEffect(() => {
    const box = ref.current
    if (!box) return

    let frame = 0
    const measure = () => {
      frame = 0
      const grid = box.querySelector<HTMLElement>('[data-grid]')
      if (grid && overflows({ scrollWidth: grid.scrollWidth, clientWidth: box.clientWidth })) {
        needed.current = grid.scrollWidth
      }
      setFits(needed.current - box.clientWidth <= 1)
    }
    // One measure per frame: a resize fires dozens of events and reads layout in each.
    const schedule = () => {
      if (frame) return
      frame = window.requestAnimationFrame(measure)
    }

    measure()
    window.addEventListener('resize', schedule)
    const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(schedule) : undefined
    observer?.observe(box)

    return () => {
      if (frame) window.cancelAnimationFrame(frame)
      window.removeEventListener('resize', schedule)
      observer?.disconnect()
    }
  }, [ref, key])

  return fits
}
