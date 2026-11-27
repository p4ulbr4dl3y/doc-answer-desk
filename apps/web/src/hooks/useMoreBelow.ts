import { useEffect, useState, type RefObject } from 'react'

import { moreBelow } from '@/lib/scroll'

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
