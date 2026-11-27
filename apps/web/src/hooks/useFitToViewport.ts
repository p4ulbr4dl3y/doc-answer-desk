import { useEffect, type RefObject } from 'react'

/**
 * Caps a scroller's height at the space between its top edge and the bottom of the window.
 *
 * A sticky column cannot know from CSS whether it has stuck yet. Its list was capped for the
 * stuck position (`100dvh - 9rem`), so on arrival - when the column still stands below the
 * page header - the bottom of the queue sat under the window edge: the last tickets could
 * not be seen, and the wheel over the list had nothing left to scroll the page with. The
 * cap now follows where the list actually is, on every scroll and resize.
 *
 * `media` limits it to the layouts where the element scrolls on its own; elsewhere the
 * inline cap is removed and the stylesheet decides.
 */
export function useFitToViewport(
  ref: RefObject<HTMLElement | null>,
  { media = '(min-width: 1024px)', gap = 16 }: { media?: string; gap?: number } = {},
): void {
  useEffect(() => {
    const element = ref.current
    if (!element || typeof window.matchMedia !== 'function') return
    const query = window.matchMedia(media)
    let frame = 0

    const fit = () => {
      frame = 0
      if (!query.matches) {
        element.style.maxHeight = ''
        return
      }
      const top = Math.max(0, element.getBoundingClientRect().top)
      element.style.maxHeight = `${Math.max(160, window.innerHeight - top - gap)}px`
    }
    const schedule = () => {
      if (frame) return
      frame = window.requestAnimationFrame(fit)
    }

    fit()
    window.addEventListener('scroll', schedule, { passive: true })
    window.addEventListener('resize', schedule)
    query.addEventListener('change', schedule)
    return () => {
      if (frame) window.cancelAnimationFrame(frame)
      window.removeEventListener('scroll', schedule)
      window.removeEventListener('resize', schedule)
      query.removeEventListener('change', schedule)
      element.style.maxHeight = ''
    }
  }, [ref, media, gap])
}
