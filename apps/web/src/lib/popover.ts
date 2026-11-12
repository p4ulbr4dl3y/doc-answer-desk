/** Which way a popover leaves its trigger, and how much room it has on that side. */
export type PanelSide = 'up' | 'down' | 'over'
export type Panel = { side: PanelSide; size: number }

/** How tall a panel wants to be before it starts scrolling inside itself. */
const PANEL_IDEAL = 416

/** Field, a hint and a row or two: under this a chooser is not a chooser. */
const PANEL_USABLE = 200 // boundary-allow: WB05 ADR-0067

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
  for (const node of document.querySelectorAll('header, [data-sticky-chrome="true"]')) {
    const position = window.getComputedStyle(node).position
    if (position !== 'sticky' && position !== 'fixed') continue
    const rect = node.getBoundingClientRect()
    if (rect.top > inset + 8) continue
    inset = Math.max(inset, Math.round(rect.bottom))
  }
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
 * Where a panel hangs inside its row: as wide as it wants until the viewport is narrower,
 * and aligned with the trigger's right edge so the panel extends to the left. If extending
 * leftwards would carry the panel past the viewport's left edge, shift it rightwards to keep
 * a 16px margin from the screen edge.
 */
export function panelAnchor(
  trigger: Pick<DOMRect, 'right'>,
  row: Pick<DOMRect, 'right'>,
  viewportWidth: number,
  ideal = 352,
): { offset: number; width: number } {
  const width = Math.round(Math.min(ideal, Math.max(200, viewportWidth - 32))) // boundary-allow: WB05 ADR-0067
  const hang = Math.max(0, Math.round(row.right - trigger.right))
  const spill = Math.max(0, Math.round(16 - (trigger.right - width)))
  return { offset: Math.max(0, hang - spill), width }
}

/**
 * How far a panel slides to stay inside the window. A panel hangs from a trigger, and a
 * trigger near an edge would carry the panel out of the window — where the part that leaves
 * is the right half of every label, because a menu does not wrap its lines.
 *
 * Measured from where the panel would sit if nothing moved it, so the same numbers always
 * give the same answer and the shift can be applied again without counting itself twice.
 */
export function panelShift(left: number, width: number, viewportWidth: number, margin = 8): number {
  // Nothing to clamp before the panel has a size: an unmeasured panel is not a wide one.
  if (width <= 0) return 0
  const wanted = left - margin
  if (wanted < 0) return -wanted
  const over = left + width + margin - viewportWidth
  // Sliding left is capped by the left margin: a panel wider than the window ends up at the
  // left edge and keeps its right side visible, instead of trading one clipped edge for another.
  return over > 0 ? -Math.min(over, wanted) : 0
}
