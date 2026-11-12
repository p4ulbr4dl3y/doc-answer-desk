import { Fragment, useRef, useState } from 'react'

import { useDismiss } from '@/hooks/useDismiss'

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
export function ActionsMenu({ label, items }: { label: string; items: readonly MenuItem[] }) {
  const [open, setOpen] = useState(false)
  // The menu hangs from the trigger, but never off the screen: a trigger on the left half
  // opens to the right, one on the right half opens to the left.
  const [align, setAlign] = useState<'left' | 'right'>('right')
  const buttonRef = useRef<HTMLButtonElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  // A click away closes the menu and still does what it was aimed at: an invisible sheet
  // over the page would cost the reader that click.
  useDismiss(open, () => setOpen(false), [menuRef, buttonRef])

  function close() {
    setOpen(false)
    buttonRef.current?.focus()
  }

  if (items.length === 0) return null

  return (
    <div className="relative">
      <button
        type="button"
        ref={buttonRef}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={label}
        onClick={() => {
          const rect = buttonRef.current?.getBoundingClientRect()
          if (rect) setAlign(rect.left + rect.width / 2 < window.innerWidth / 2 ? 'left' : 'right')
          setOpen((value) => !value)
        }}
        className="inline-flex size-11 items-center justify-center rounded-control text-ink-faint transition-colors can-hover:bg-rule/60 can-hover:text-ink aria-expanded:bg-rule aria-expanded:text-ink md:size-8"
      >
        <svg viewBox="0 0 24 24" fill="currentColor" className="size-4" aria-hidden="true">
          <circle cx="5" cy="12" r="1.5" />
          <circle cx="12" cy="12" r="1.5" />
          <circle cx="19" cy="12" r="1.5" />
        </svg>
      </button>
      {open ? (
        <>
          {/* The ref is on the panel, not on the list: the arrow handler needs the keys that
              start on a group heading, and `useDismiss` needs the whole popover as its own
              area. */}
          <div
            ref={menuRef}
            className={`absolute top-full z-30 mt-1 w-max min-w-44 max-w-[calc(100vw-1.5rem)] rounded-panel border border-rule-strong bg-sheet p-1 shadow-pop ${
              align === 'left' ? 'left-0' : 'right-0'
            }`}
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
          </div>
        </>
      ) : null}
    </div>
  )
}
