import { useEffect, useEffectEvent } from 'react'

/**
 * One dismissal for everything that hangs over the page.
 *
 * Clicking away closes a menu, a select and a popover - and the click still lands where it
 * was aimed. The other way to do this, an invisible full-screen sheet that closes the menu
 * on `click`, swallows the first click instead: the same gesture costs a click in one
 * corner of the app and nothing in another. So: one rule, `pointerdown` on the document,
 * and the targets that belong to the open thing are spared.
 *
 * Escape is not here. It is not the same act: it must also return focus, and the thing
 * that opened knows where focus belongs.
 */
export function useDismiss(
  open: boolean,
  onDismiss: () => void,
  within: readonly React.RefObject<Element | null>[],
): void {
  // The effect listens once per opening: the handler and the refs are read at call time, so
  // a new array on every render neither resubscribes nor closes something stale.
  const dismiss = useEffectEvent((target: Node) => {
    if (within.some((ref) => ref.current?.contains(target))) return
    onDismiss()
  })

  useEffect(() => {
    if (!open) return
    function onPointerDown(event: PointerEvent) {
      if (event.target instanceof Node) dismiss(event.target)
    }
    document.addEventListener('pointerdown', onPointerDown)
    return () => document.removeEventListener('pointerdown', onPointerDown)
  }, [open])
}
