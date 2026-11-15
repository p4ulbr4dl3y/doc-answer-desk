import { useLayoutEffect, useState, type RefObject } from 'react'

export type ScrollEdges = { left: boolean; right: boolean }

const SLACK = 1

/**
 * Whether a horizontal scroll container currently hides content past its left or right edge.
 * Used by `.scroll-x` / `.scroll-frame` so edge shadows appear only while columns are
 * actually off-screen — never on tables that already fit or in `pairs` mode.
 */
export function useScrollEdges(
  ref: RefObject<HTMLElement | null>,
  key?: unknown,
  enabled = true,
): ScrollEdges {
  const [edges, setEdges] = useState<ScrollEdges>({ left: false, right: false })

  useLayoutEffect(() => {
    const element = ref.current
    if (!enabled || !element) {
      setEdges((prev) => (prev.left || prev.right ? { left: false, right: false } : prev))
      return
    }

    let frame = 0
    let scheduled = false
    const measure = () => {
      scheduled = false
      frame = 0
      const maxScroll = element.scrollWidth - element.clientWidth
      const left = maxScroll > SLACK && element.scrollLeft > SLACK
      const right = maxScroll > SLACK && element.scrollLeft < maxScroll - SLACK
      setEdges((prev) => (prev.left === left && prev.right === right ? prev : { left, right }))
    }

    const schedule = () => {
      if (scheduled) return
      scheduled = true
      frame = window.requestAnimationFrame(measure)
    }

    measure()
    element.addEventListener('scroll', schedule, { passive: true })
    window.addEventListener('resize', schedule)

    const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(schedule) : undefined
    observer?.observe(element)
    const inner = element.firstElementChild
    if (observer && inner) observer.observe(inner)

    return () => {
      if (frame) window.cancelAnimationFrame(frame)
      element.removeEventListener('scroll', schedule)
      window.removeEventListener('resize', schedule)
      observer?.disconnect()
    }
  }, [ref, key, enabled])

  return edges
}
