import { useEffect, useState } from 'react'

/** Which way a popover leaves its trigger, and how much room it has on that side. */
export type PanelSide = 'up' | 'down' | 'over'
export type Panel = { side: PanelSide; size: number }

/** How tall a panel wants to be before it starts scrolling inside itself. */
const PANEL_IDEAL = 416

/** Field, a hint and a row or two: under this a chooser is not a chooser. */
const PANEL_USABLE = 200

/**
 * Which way a panel leaves the box it measures against, and how tall it may be there. The
 * box is what the panel grows from: the composer card in a chat, the trigger's own row in a
 * masthead. The side is measured rather than assumed — a panel that only ever opened upwards
 * lost its own search field off the top of a short window.
 */
export function roomAround(
  box: DOMRect | null | undefined,
  ideal = PANEL_IDEAL,
  insetTop = 0,
): Panel {
  if (!box) return { side: 'up', size: 320 }
  // The window top is not always free: a sticky masthead owns the first rows, and a panel
  // that counts them as its own room slides under the chrome — where the part that leaves
  // is whatever sits at the panel's top, which is its search field.
  const above = Math.max(0, Math.round(box.top - Math.max(0, insetTop) - 16))
  const below = Math.max(0, Math.round(window.innerHeight - box.bottom - 16))
  // A side that holds the whole panel wins; when neither does, the roomier one wins and the
  // list scrolls inside it. The panel keeps its own size on a tall window instead of
  // becoming a wall: it is a chooser, not a screen.
  const side: PanelSide = above >= ideal || above > below ? 'up' : 'down'
  const room = side === 'up' ? above : below
  // The size never exceeds the room it was measured in. It used to keep a 180px floor, and
  // on a short window over a tall card that floor pushed the panel out of the window —
  // where the part that left was the search field at its top.
  return { side, size: Math.min(ideal, room) }
}

/**
 * Neither side holds a chooser when the window is short and the card is tall. The panel then
 * covers the card it came from instead of hanging off its edge: the card is the thing the
 * panel is temporarily replacing, and a panel that fits the window keeps its field on screen.
 */
export function coverOwnCard(box: DOMRect, room: Panel, ideal = PANEL_IDEAL, insetTop = 0): Panel {
  if (room.size >= PANEL_USABLE) return room
  // The panel grows up from the card's bottom edge, so the chrome is the one thing that can
  // still swallow its top: keep the whole panel below the masthead.
  const ceiling = Math.max(0, insetTop)
  const cover = Math.min(ideal, Math.max(0, Math.round(box.bottom - ceiling - 16)))
  return cover > room.size ? { side: 'over', size: cover } : room
}

/**
 * The distance from the container's right edge to the trigger's right edge. A panel lines up
 * with the control that opened it instead of with the edge of its container, so it never
 * reaches across the buttons beside that control.
 */
/**
 * How much of the window top the sticky chrome takes. Measured, not assumed: no header means
 * the whole window is free, and a header that scrolled away does not eat room either.
 */
export function stickyTopInset(): number {
  if (typeof document === 'undefined') return 0
  let inset = 0
  for (const node of document.querySelectorAll('header')) {
    const position = window.getComputedStyle(node).position
    if (position !== 'sticky' && position !== 'fixed') continue
    const rect = node.getBoundingClientRect()
    if (rect.top > 8) continue
    inset = Math.max(inset, Math.round(rect.bottom))
  }
  return inset
}

/**
 * The same measurement, as a value a component can hold on to.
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
    return () => window.removeEventListener('resize', measure)
  }, [])
  return inset
}

export function anchorOffset(trigger: Element | null, container: Element | null): number {
  if (!trigger || !container) return 0
  return Math.max(
    0,
    Math.round(container.getBoundingClientRect().right - trigger.getBoundingClientRect().right),
  )
}

/**
 * Where a panel hangs inside its row: as wide as it wants until the row or the window is
 * narrower, and off the trigger's right edge unless that would carry it past the row's left
 * edge. A trigger near the middle of a wrapped toolbar still gets a panel that is readable,
 * just not one that overflows the screen.
 */
export function panelAnchor(
  trigger: Pick<DOMRect, 'right'>,
  row: Pick<DOMRect, 'width' | 'right'>,
  viewportWidth: number,
  ideal = 352,
): { offset: number; width: number } {
  const width = Math.round(Math.min(ideal, viewportWidth - 32, Math.max(200, row.width - 16)))
  const hang = Math.max(0, Math.round(row.right - trigger.right))
  return { offset: Math.max(0, Math.min(hang, Math.round(row.width - width - 8))), width }
}
