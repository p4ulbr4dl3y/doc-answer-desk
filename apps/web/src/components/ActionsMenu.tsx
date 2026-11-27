import { Fragment, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'

import { useDismiss } from '@/hooks/useDismiss'
import { panelShift } from '@/lib/popover'

export type MenuItem = {
  label: string
  onSelect: () => void
  /** Destructive actions read in rust and never sit first in the list. */
  danger?: boolean
  disabled?: boolean
  /** A heading over the item: the first item of a group carries it. */
  groupLabel?: string
}

/**
 * The one place a row keeps its rare actions. A dialogue and a document open the same
 * menu from the same button, so the gesture, the keys and the focus return never drift
 * apart between screens.
 */
/** The trigger, measured in the window: where the panel hangs from and how much room it has. */
type Anchor = {
  top: number
  bottom: number
  right: number
  viewport: { width: number; height: number }
}

function measureTrigger(button: HTMLButtonElement | null): Anchor | null {
  const rect = button?.getBoundingClientRect()
  if (!rect) return null
  return {
    top: rect.top,
    bottom: rect.bottom,
    right: rect.right,
    viewport: { width: window.innerWidth, height: window.innerHeight },
  }
}

export function ActionsMenu({ label, items }: { label: string; items: readonly MenuItem[] }) {
  const [open, setOpen] = useState(false)
  const [anchor, setAnchor] = useState<Anchor | null>(null)
  // The way the measured panel actually ended up: slid back inside the window, or turned
  // upwards because under the trigger there is no room left.
  const [place, setPlace] = useState({ shift: 0, up: false })
  const buttonRef = useRef<HTMLButtonElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  // A click away closes the menu and still does what it was aimed at: an invisible sheet
  // over the page would cost the reader that click.
  useDismiss(open, () => setOpen(false), [menuRef, buttonRef])

  function close() {
    setOpen(false)
    buttonRef.current?.focus()
  }

  // The panel is drawn at the top of the document, not inside the column that holds the
  // trigger. A pane that scrolls — the text half of "Скан и текст" — cuts a panel that
  // reaches over its edge, and puts a scrollbar under the part that left: of a menu that
  // hangs to the right, the reader saw "Скача", "Табли" and "Выбра". The point it hangs
  // from is measured again while it is open, so the panel follows its trigger when the page
  // moves under it.
  useEffect(() => {
    if (!open) return
    function measure() {
      const next = measureTrigger(buttonRef.current)
      if (next) setAnchor(next)
    }
    measure()
    window.addEventListener('scroll', measure, true)
    window.addEventListener('resize', measure)
    return () => {
      window.removeEventListener('scroll', measure, true)
      window.removeEventListener('resize', measure)
    }
  }, [open])

  // The side and the shift are measured, not chosen by a breakpoint. Both are read from
  // where the panel would sit with nothing applied to it, so a shift that is already in
  // place is not counted twice and the effect settles in one pass.
  useLayoutEffect(() => {
    const panel = menuRef.current
    if (!open || !anchor || !panel) return
    const rect = panel.getBoundingClientRect()
    const shift = panelShift(
      Math.min(anchor.right, anchor.viewport.width - 8) - rect.width,
      rect.width,
      anchor.viewport.width,
    )
    const below = anchor.viewport.height - anchor.bottom - 12
    const above = anchor.top - 12
    const up = rect.height > below && above > below
    if (shift !== place.shift || up !== place.up) setPlace({ shift, up })
  }, [open, anchor, place])

  if (items.length === 0) return null

  return (
    <div>
      <button
        type="button"
        ref={buttonRef}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={label}
        onClick={() => {
          if (open) {
            setOpen(false)
            return
          }
          setPlace({ shift: 0, up: false })
          setAnchor(measureTrigger(buttonRef.current))
          setOpen(true)
        }}
        className="inline-flex size-11 items-center justify-center rounded-control text-ink-faint transition-colors can-hover:bg-rule/60 can-hover:text-ink aria-expanded:bg-rule aria-expanded:text-ink md:size-8"
      >
        <svg viewBox="0 0 24 24" fill="currentColor" className="size-4" aria-hidden="true">
          <circle cx="5" cy="12" r="1.5" />
          <circle cx="12" cy="12" r="1.5" />
          <circle cx="19" cy="12" r="1.5" />
        </svg>
      </button>
      {open && anchor
        ? createPortal(
            <div
              ref={menuRef}
              style={{
                position: 'fixed',
                // The panel's right edge lines up with the trigger's, and it hangs below it
                // until the window runs out — then it turns upwards over the trigger.
                ...(place.up
                  ? { bottom: anchor.viewport.height - anchor.top + 4 }
                  : { top: anchor.bottom + 4 }),
                right: Math.max(8, anchor.viewport.width - anchor.right),
                maxHeight: Math.max(
                  120,
                  place.up ? anchor.top - 12 : anchor.viewport.height - anchor.bottom - 12,
                ),
                ...(place.shift ? { transform: `translateX(${place.shift}px)` } : {}),
              }}
              className="z-40 w-max min-w-44 max-w-[calc(100vw-1rem)] overflow-y-auto rounded-panel border border-rule-strong bg-sheet p-1 shadow-pop"
              onKeyDown={(event) => {
                if (event.key === 'Escape') {
                  // The menu closes, not the surface that holds it: an Escape that closed
                  // both at once would take the reader two steps back for one key.
                  event.stopPropagation()
                  close()
                  return
                }
                if (event.key === 'Tab') {
                  event.preventDefault()
                  close()
                  return
                }
                // A menu that focuses its first item owes the arrows to the hand that opened
                // it from the keyboard: Tab would walk out of the menu and into the page.
                if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
                const found = [
                  ...(menuRef.current?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? []),
                ]
                if (found.length === 0) return
                event.preventDefault()
                const at = found.indexOf(document.activeElement as HTMLElement)
                const step = event.key === 'ArrowDown' ? 1 : -1
                const next =
                  at === -1
                    ? step === 1
                      ? 0
                      : found.length - 1
                    : (at + step + found.length) % found.length
                found[next]?.focus()
              }}
            >
              <div role="menu" aria-label={label}>
                {items.map((item, index) => (
                  <Fragment key={item.label}>
                    {/* A group heading is not an item: it is not focusable, it is not a menu
                    command, and a screen reader announces it as a separator with a name
                    rather than reading it as something that can be chosen. */}
                    {item.groupLabel ? (
                      <>
                        {index > 0 ? (
                          <div role="separator" className="my-1 border-t border-rule" />
                        ) : null}
                        <p
                          role="presentation"
                          className="px-2.5 pb-0.5 pt-1 font-mono text-caption text-ink-faint"
                        >
                          {item.groupLabel}
                        </p>
                      </>
                    ) : null}
                    <button
                      type="button"
                      role="menuitem"
                      disabled={item.disabled}
                      autoFocus={index === 0}
                      onClick={() => {
                        if (item.disabled) return
                        setOpen(false)
                        item.onSelect()
                      }}
                      // The first item takes focus so the keyboard works at once, but a menu opened
                      // by a mouse must not look as if something in it is already chosen: the fill
                      // follows `:focus-visible`, which a click does not set and an Enter does.
                      // That fill and its marker stroke are the whole focus mark; the app's ink
                      // ring would draw a second frame around them (DESIGN §5, §7).
                      className={`flex min-h-11 w-full items-center whitespace-nowrap rounded-control px-2.5 py-1.5 text-left text-small transition-colors md:min-h-0 ${
                        item.disabled
                          ? 'cursor-not-allowed text-ink-faint'
                          : item.danger
                            ? 'text-rust can-hover:bg-rust-soft can-hover:text-rust focus-visible:bg-rust-soft focus-visible:outline-none'
                            : 'text-ink can-hover:bg-marker-soft/60 can-hover:text-ink focus-visible:bg-marker-soft/60 focus-visible:outline-none'
                      }`}
                    >
                      {item.label}
                    </button>
                  </Fragment>
                ))}
              </div>
            </div>,
            document.body,
          )
        : null}
    </div>
  )
}
