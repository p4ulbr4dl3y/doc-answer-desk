import { useLayoutEffect, useState } from 'react'
import type { RefObject } from 'react'

import type { Panel, PanelSide } from '@/lib/popover'
import { panelAnchor, roomAround } from '@/lib/popover'

/**
 * Where a popover hangs: the offset that lines its right edge up with the control that
 * opened it, the width that keeps it inside the toolbar, and how much room that control has
 * before the window's edge. Measured on open and again on resize — a toolbar that wraps
 * moves its own triggers, and a panel that hung off a wrapped trigger would leave the screen
 * on the side its control sits on.
 */
export function usePanelAnchor(
  trigger: RefObject<HTMLButtonElement | null>,
  open: boolean,
  ideal = 352,
): { offset: number; width: number; panel: Panel } {
  const [anchor, setAnchor] = useState<{ offset: number; width: number; panel: Panel }>({
    offset: 0,
    width: ideal,
    panel: { side: 'down' as PanelSide, size: 0 },
  })
  useLayoutEffect(() => {
    if (!open) return
    const measure = () => {
      const node = trigger.current
      const row = node?.parentElement
      if (!node || !row) return
      const rect = node.getBoundingClientRect()
      // The toolbar row is only as wide as its buttons; the panel may use the masthead.
      const box = (node.closest('header') ?? row).getBoundingClientRect()
      setAnchor({ ...panelAnchor(rect, box, window.innerWidth, ideal), panel: roomAround(rect) })
    }
    measure()
    window.addEventListener('resize', measure)
    return () => window.removeEventListener('resize', measure)
  }, [open, ideal, trigger])
  return anchor
}
