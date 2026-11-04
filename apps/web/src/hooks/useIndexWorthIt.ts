import { useEffect, useState, type RefObject } from 'react'

import { indexWorthIt } from '@/lib/toc'

/**
 * Whether this dialogue earns an index, measured rather than guessed.
 *
 * The messages are measured, not the page: the page also holds the composer resting on its
 * bottom edge, and a field the reader can already see must not be the thing that tips the
 * count. The measurement follows the dialogue while an answer streams and while older
 * messages fold in, so the verdict does not wait for a resize.
 */
export function useIndexWorthIt(count: number, ref: RefObject<HTMLElement | null>): boolean {
  const [box, setBox] = useState({ height: 0, windowHeight: 0 })
  useEffect(() => {
    const read = () => {
      const height = ref.current?.scrollHeight ?? 0
      const windowHeight = window.innerHeight
      setBox((prev) =>
        prev.height === height && prev.windowHeight === windowHeight
          ? prev
          : { height, windowHeight },
      )
    }
    read()
    window.addEventListener('resize', read)
    const node = ref.current
    const observer = node && typeof ResizeObserver === 'function' ? new ResizeObserver(read) : null
    if (node && observer) observer.observe(node)
    return () => {
      window.removeEventListener('resize', read)
      observer?.disconnect()
    }
    // The first read happens before the dialogue has loaded, when there is no node to
    // measure yet; `count` brings the effect back once there is one, and the observer takes
    // over from there.
  }, [ref, count])
  return indexWorthIt(count, box.height, box.windowHeight)
}
