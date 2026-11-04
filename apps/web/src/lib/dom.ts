/** Everything a keyboard can reach inside a surface, in reading order. */
const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

/**
 * Keep Tab inside a modal surface.
 *
 * A dialog that announces `aria-modal` and lets Tab walk into the page behind it is a
 * dialog in name only: the reader lands on a control they cannot see. The list is the
 * controls the surface holds, not the ones a layout engine happens to have measured —
 * `offsetParent` is null for every element in a test renderer, and a trap that believes
 * it is empty is no trap at all.
 *
 * Returns whether the event was handled, so a caller can keep its own key handling.
 */
export function trapTab(event: KeyboardEvent, box: HTMLElement | null): boolean {
  if (event.key !== 'Tab' || !box) return false
  const items = [...box.querySelectorAll<HTMLElement>(FOCUSABLE)]
  if (items.length === 0) return false
  const first = items[0]
  const last = items[items.length - 1]
  if (!first || !last) return false
  const active = document.activeElement
  if (!box.contains(active)) {
    event.preventDefault()
    ;(event.shiftKey ? last : first).focus()
    return true
  }
  if (event.shiftKey && active === first) {
    event.preventDefault()
    last.focus()
    return true
  }
  if (!event.shiftKey && active === last) {
    event.preventDefault()
    first.focus()
    return true
  }
  return false
}
