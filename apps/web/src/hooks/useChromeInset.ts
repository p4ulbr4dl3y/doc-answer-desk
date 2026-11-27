import { useEffect, useState } from 'react'

import { stickyTopInset } from '@/lib/popover'

/**
 * The window-top inset of the sticky chrome, as a value a component can hold on to.
 *
 * An element that sticks to the top of the window has to know what is already sticking
 * there — the masthead exists on a wide screen and is hidden on a phone, and its height is
 * its content's, not a constant. Measured once on arrival and again whenever the window
 * changes its mind about the layout.
 */
export function useChromeInset(): number {
  const [inset, setInset] = useState(0)
  useEffect(() => {
    const seen = new Set<Element>()
    let resizer: ResizeObserver | undefined
    const measure = () => setInset(stickyTopInset())
    const watch = () => {
      if (typeof document === 'undefined') return
      for (const node of document.querySelectorAll('header, [data-sticky-chrome="true"]')) {
        if (seen.has(node)) continue
        seen.add(node)
        resizer?.observe(node)
      }
    }
    measure()
    window.addEventListener('resize', measure)
    if (typeof ResizeObserver === 'function') {
      resizer = new ResizeObserver(measure)
      watch()
    }
    // The chrome mounts after the data: the toolbar appears once the document loads,
    // long after this effect ran, and the first measure only saw the masthead. Rescan
    // when the tree changes (at most once a frame), or the inset freezes short and a
    // rail that trusted it slides under the tools' strip.
    let queued = false
    const rescan = () => {
      queued = false
      watch()
      measure()
    }
    let mutations: MutationObserver | undefined
    if (typeof MutationObserver === 'function' && typeof document !== 'undefined') {
      mutations = new MutationObserver(() => {
        if (queued) return
        queued = true
        if (typeof requestAnimationFrame === 'function') {
          requestAnimationFrame(rescan)
        } else {
          rescan()
        }
      })
      mutations.observe(document.documentElement, { childList: true, subtree: true })
    }
    return () => {
      window.removeEventListener('resize', measure)
      resizer?.disconnect()
      mutations?.disconnect()
    }
  }, [])
  return inset
}
