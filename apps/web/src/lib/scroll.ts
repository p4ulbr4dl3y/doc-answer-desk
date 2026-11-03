import { useEffect, useState, type RefObject } from 'react'

/**
 * Whether a box is hiding something under its bottom edge.
 *
 * The source panel and the question index both hold more than they show, and a cut word at
 * the edge looks like a rendering bug unless the box admits it. The scrollbar does not admit
 * it: on a Mac it is an overlay that appears only while the wheel is moving.
 */

export type ScrollBox = {
  scrollTop: number
  clientHeight: number
  scrollHeight: number
}

/**
 * True while there is text under the bottom edge.
 *
 * A couple of pixels of slack, because a fractional device pixel ratio rounds the three
 * numbers differently and a box that fits exactly must not claim to be cut.
 */
export function moreBelow(box: ScrollBox, slack = 2): boolean {
  return box.scrollHeight - box.clientHeight - box.scrollTop > slack
}

/**
 * The smallest scroll that brings a row inside its box, in window coordinates.
 *
 * `scrollIntoView` would do it in one call and take the page with it; the index has to
 * follow the reader without moving what the reader is reading.
 */
export function revealInBox(
  box: { top: number; bottom: number },
  row: { top: number; bottom: number },
  scrollTop: number,
  margin = 4,
): number {
  if (row.top < box.top) return scrollTop + row.top - box.top - margin
  if (row.bottom > box.bottom) return scrollTop + row.bottom - box.bottom + margin
  return scrollTop
}

/**
 * `moreBelow` for a live element: re-measured when it scrolls, when the window resizes, and
 * when its content changes size — a source panel keeps the same box while the passage inside
 * it grows, and the answer arrives after the panel opens.
 *
 * `key` re-measures on demand: a different source is a different amount of text.
 */
export function useMoreBelow(ref: RefObject<HTMLElement | null>, key?: unknown): boolean {
  const [more, setMore] = useState(false)

  useEffect(() => {
    const element = ref.current
    if (!element) return

    let frame = 0
    const measure = () => {
      frame = 0
      setMore(moreBelow(element))
    }
    // One measure per frame: a scroll fires dozens of events and reads layout in each.
    const schedule = () => {
      if (frame) return
      frame = window.requestAnimationFrame(measure)
    }

    measure()
    element.addEventListener('scroll', schedule, { passive: true })
    window.addEventListener('resize', schedule)

    const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(schedule) : undefined
    observer?.observe(element)
    // The scroller's own box rarely changes; what grows when an answer arrives is inside it.
    const inner = element.firstElementChild
    if (observer && inner) observer.observe(inner)

    return () => {
      if (frame) window.cancelAnimationFrame(frame)
      element.removeEventListener('scroll', schedule)
      window.removeEventListener('resize', schedule)
      observer?.disconnect()
    }
  }, [ref, key])

  return more
}

/** How close to the last pixel still counts as reading the end of the dialogue. */
export const FOLLOW_SLACK = 160

/** Whether a reader at this position is near enough to the end to be carried by new text. */
export function atEnd(
  scrollY: number,
  scrollHeight: number,
  viewportHeight: number,
  slack = FOLLOW_SLACK,
): boolean {
  return scrollHeight - scrollY - viewportHeight < slack
}

/**
 * Whether the dialogue should pull the reader to its end, decided on the first page.
 *
 * A reload restores the reader to the place they were in, and that place is theirs: the
 * answer that lands afterwards must not take it away. Only a reader already at the top —
 * a fresh dialogue, or a page the browser has not scrolled yet — is carried to the end.
 */
export function followOnLoad(
  scrollY: number,
  scrollHeight: number,
  viewportHeight: number,
  slack = FOLLOW_SLACK,
): boolean {
  if (scrollY <= 0) return true
  return atEnd(scrollY, scrollHeight, viewportHeight, slack)
}

/**
 * Whether the thing at the top of the page has left the window.
 *
 * Sticky chrome that repeats the page's title is only worth its line once the title it
 * repeats is gone — before that it is the same words twice, eight pixels apart. The
 * observer is on the title itself rather than on the scroll position, so a title of two
 * lines and a title of one line both hand over at the same moment.
 */
export function useScrolledPast(ref: RefObject<HTMLElement | null>): boolean {
  const [past, setPast] = useState(false)

  useEffect(() => {
    const element = ref.current
    if (!element) return
    if (typeof IntersectionObserver !== 'function') return

    const observer = new IntersectionObserver(
      (entries) => {
        const entry = entries[0]
        if (!entry) return
        // Out of the window on the top side, not merely intersecting less.
        setPast(!entry.isIntersecting && entry.boundingClientRect.bottom <= 0)
      },
      { threshold: 0 },
    )
    observer.observe(element)
    return () => observer.disconnect()
  }, [ref])

  return past
}
