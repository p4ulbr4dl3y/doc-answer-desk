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
    const measure = () => setInset(stickyTopInset())
    measure()
    window.addEventListener('resize', measure)
    const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(measure) : undefined
    if (observer && typeof document !== 'undefined') {
      for (const node of document.querySelectorAll('header, [data-sticky-chrome="true"]')) {
        observer.observe(node)
      }
    }
    return () => {
      window.removeEventListener('resize', measure)
      observer?.disconnect()
    }
  }, [])
  return inset
}
