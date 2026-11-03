import {
  useEffect,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
  type RefObject,
} from 'react'

/**
 * The surface that comes up from the bottom edge on a phone and stands in the margin on a
 * wide screen — one box, one set of manners.
 *
 * Below `lg` this is a modal surface: it covers what the reader was reading, so the page
 * behind it must not scroll under the thumb, the keyboard must stay inside it, and the
 * reader who closes it must land back on the control that opened it. Above `lg` it is a
 * column in the margin and none of that applies — which is why the mode is decided in
 * JavaScript and not left to CSS: `role` and `aria-modal` cannot be a media query.
 */

/** The breakpoint where the margin is wide enough to hold a panel. */
const PANEL_MEDIA = '(min-width: 64rem)'

function usePanelMode(): boolean {
  const [panel, setPanel] = useState(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return true
    return window.matchMedia(PANEL_MEDIA).matches
  })
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return
    const query = window.matchMedia(PANEL_MEDIA)
    const read = () => setPanel(query.matches)
    read()
    query.addEventListener('change', read)
    return () => query.removeEventListener('change', read)
  }, [])
  return panel
}

/** Everything a keyboard can reach inside the surface, in reading order. */
const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

/**
 * Where the surface stands on a wide screen.
 *
 * `margin` is a column beside the argument — a page that reserved a rail for it. `over`
 * is a surface the page does not have room for: a list the reader opened to make a
 * choice, which must not push the page it is about up by its own height.
 */
export type SheetPlace = 'margin' | 'over'

const PLACE: Record<SheetPlace, string> = {
  margin:
    'lg:sticky lg:top-20 lg:max-h-[calc(100dvh-7rem)] lg:self-start lg:rounded-panel lg:border-rule lg:shadow-none',
  // Where the quick switcher stands: a third of the way down, the same width, so two
  // surfaces of the same kind cannot arrive in two different places.
  over: 'lg:inset-x-auto lg:bottom-auto lg:top-[10vh] lg:left-1/2 lg:w-[min(32rem,calc(100vw-4rem))] lg:max-h-[min(78dvh,40rem)] lg:-translate-x-1/2 lg:rounded-panel lg:border-rule-strong lg:shadow-pop',
}

export function Sheet({
  label,
  onDismiss,
  children,
  className = '',
  innerRef,
  place = 'margin',
}: {
  /** What the surface holds, in words: it is what a screen reader announces on entry. */
  label: string
  onDismiss: () => void
  children: ReactNode
  className?: string
  /** The surface's own box, for a panel that scopes shortcuts to itself. */
  innerRef?: RefObject<HTMLElement | null>
  place?: SheetPlace
}) {
  const own = useRef<HTMLElement>(null)
  const ref = innerRef ?? own
  const panel = usePanelMode()
  const over = place === 'over'
  // Over the page is a dialog in both modes; beside it, only a phone needs the trap.
  const sheet = !panel || over
  const [drag, setDrag] = useState(0)
  const gesture = useRef<{ startY: number; startedAt: number } | null>(null)
  const dismiss = useRef(onDismiss)
  useEffect(() => {
    dismiss.current = onDismiss
  }, [onDismiss])

  // The surface appears: focus follows it, the way it follows a dialog, so a reader on a
  // keyboard is where they are looking. `preventScroll` keeps the window where they left it.
  // Whoever opened it gets their focus back when it goes — the citation, or the count.
  useEffect(() => {
    const opening = document.activeElement as HTMLElement | null
    ref.current?.focus({ preventScroll: true })
    return () => opening?.focus?.({ preventScroll: true })
  }, [ref])

  // A sheet covers the page it came from. A page that scrolls under a thumb that is
  // dragging a sheet reads as a sheet that is not attached to anything.
  useEffect(() => {
    if (!sheet) return
    const previous = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      document.body.style.overflow = previous
    }
  }, [sheet])

  // Escape closes it, as it closes every transient surface on the screen; Tab stays inside
  // while it is modal, because the page behind it is not reachable to the reader either.
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        dismiss.current()
        return
      }
      if (event.key !== 'Tab' || !sheet) return
      const box = ref.current
      if (!box) return
      // The list is the controls the surface holds, not the ones a layout engine happens
      // to have measured: `offsetParent` is null for every element in a test renderer, and
      // a trap that believes it is empty is no trap at all.
      const items = [...box.querySelectorAll<HTMLElement>(FOCUSABLE)]
      if (items.length === 0) return
      const first = items[0]
      const last = items[items.length - 1]
      if (!first || !last) return
      if (
        event.shiftKey &&
        (document.activeElement === first || !box.contains(document.activeElement))
      ) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [sheet, ref])

  function dragStart(event: ReactPointerEvent<HTMLDivElement>) {
    // A mouse does not drag a bottom sheet; it clicks or scrolls.
    if (event.pointerType === 'mouse') return
    // A touch pointer is captured by its target implicitly, so the move and up events keep
    // arriving at the handle after the finger has left it.
    gesture.current = { startY: event.clientY, startedAt: event.timeStamp }
  }

  function dragMove(event: ReactPointerEvent<HTMLDivElement>) {
    if (!gesture.current) return
    setDrag(Math.max(0, event.clientY - gesture.current.startY))
  }

  function dragEnd(event: ReactPointerEvent<HTMLDivElement>) {
    const start = gesture.current
    gesture.current = null
    if (!start) return
    const distance = event.clientY - start.startY
    const elapsed = Math.max(event.timeStamp - start.startedAt, 1)
    setDrag(0)
    // A flick counts even when it is short: velocity is what the hand meant.
    if (distance > 60 || (distance > 20 && distance / elapsed > 0.5)) dismiss.current()
  }

  return (
    <>
      {over ? (
        // The page behind a surface the reader did not come from: it stays readable, it just
        // cannot be pressed. Clicking it is the same gesture as closing.
        <div
          key="scrim"
          aria-hidden="true"
          onClick={onDismiss}
          className="fixed inset-0 z-30 bg-ink/25"
        />
      ) : null}
      <aside
        ref={ref}
        tabIndex={-1}
        // In the margin it stays an `aside` — one panel of the page, beside the argument.
        // Over the page it is a dialog, because that is what it behaves like.
        role={sheet ? 'dialog' : undefined}
        aria-modal={sheet ? true : undefined}
        aria-label={label}
        style={{ transform: drag > 0 ? `translateY(${drag}px)` : undefined }}
        className={`outline-none fixed inset-x-0 bottom-[calc(3.5rem+env(safe-area-inset-bottom))] z-40 flex max-h-[70dvh] flex-col rounded-t-panel border border-rule-strong bg-sheet shadow-pop ${
          drag > 0 ? '' : 'transition-transform duration-150 ease-out-quick'
        } ${PLACE[place]} ${className}`}
      >
        <div
          className="flex touch-none items-center justify-center py-1.5 lg:hidden"
          onPointerDown={dragStart}
          onPointerMove={dragMove}
          onPointerUp={dragEnd}
          onPointerCancel={dragEnd}
        >
          <span className="h-1 w-10 rounded-full bg-rule-strong" aria-hidden="true" />
        </div>
        {children}
      </aside>
    </>
  )
}
