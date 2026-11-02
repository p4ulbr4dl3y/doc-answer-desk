/** Which way a popover leaves its trigger, and how much room it has on that side. */
export type PanelSide = 'up' | 'down'
export type Panel = { side: PanelSide; size: number }

/** How tall a panel wants to be before it starts scrolling inside itself. */
const PANEL_IDEAL = 416

/**
 * Which way a panel leaves the box it measures against, and how tall it may be there. The
 * box is what the panel grows from: the composer card in a chat, the trigger's own row in a
 * masthead. The side is measured rather than assumed — a panel that only ever opened upwards
 * lost its own search field off the top of a short window.
 */
export function roomAround(box: DOMRect | null | undefined, ideal = PANEL_IDEAL): Panel {
  if (!box) return { side: 'up', size: 320 }
  const above = Math.max(0, Math.round(box.top - 16))
  const below = Math.max(0, Math.round(window.innerHeight - box.bottom - 16))
  // A side that holds the whole panel wins; when neither does, the roomier one wins and the
  // list scrolls inside it. The panel keeps its own size on a tall window instead of
  // becoming a wall: it is a chooser, not a screen.
  const side: PanelSide = above >= ideal || above > below ? 'up' : 'down'
  const room = side === 'up' ? above : below
  return { side, size: Math.min(ideal, Math.max(180, room)) }
}

/**
 * The distance from the container's right edge to the trigger's right edge. A panel lines up
 * with the control that opened it instead of with the edge of its container, so it never
 * reaches across the buttons beside that control.
 */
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
