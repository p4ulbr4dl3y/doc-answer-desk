import { useEffect, useState, type RefObject } from 'react'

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
