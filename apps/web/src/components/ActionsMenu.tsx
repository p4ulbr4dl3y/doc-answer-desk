import { useRef, useState } from 'react'

export type MenuItem = {
  label: string
  onSelect: () => void
  /** Destructive actions read in rust and never sit first in the list. */
  danger?: boolean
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
        className="inline-flex size-11 items-center justify-center rounded-control text-ink-faint transition-colors hover:bg-rule/60 hover:text-ink md:size-8"
      >
        <svg viewBox="0 0 24 24" fill="currentColor" className="size-4" aria-hidden="true">
          <circle cx="5" cy="12" r="1.5" />
          <circle cx="12" cy="12" r="1.5" />
          <circle cx="19" cy="12" r="1.5" />
        </svg>
      </button>
      {open ? (
        <>
          <div aria-hidden="true" className="fixed inset-0 z-10" onClick={() => setOpen(false)} />
          <div
            role="menu"
            aria-label={label}
            className={`absolute top-full z-20 mt-1 w-max min-w-44 max-w-[calc(100vw-1.5rem)] rounded-panel border border-rule-strong bg-sheet p-1 shadow-pop ${
              align === 'left' ? 'left-0' : 'right-0'
            }`}
            onKeyDown={(event) => {
              if (event.key === 'Escape') close()
            }}
          >
            {items.map((item, index) => (
              <button
                key={item.label}
                type="button"
                role="menuitem"
                autoFocus={index === 0}
                onClick={() => {
                  setOpen(false)
                  item.onSelect()
                }}
                className={`flex min-h-11 w-full items-center whitespace-nowrap rounded-control px-2.5 py-2 text-left text-small transition-colors focus:outline-none md:min-h-0 ${
                  item.danger
                    ? 'text-rust hover:bg-rust-soft focus:bg-rust-soft'
                    : 'text-ink hover:bg-paper focus:bg-paper'
                }`}
              >
                {item.label}
              </button>
            ))}
          </div>
        </>
      ) : null}
    </div>
  )
}
