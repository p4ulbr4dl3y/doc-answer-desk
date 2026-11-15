import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import type { KeyboardEvent } from 'react'

import { useDismiss } from '@/hooks/useDismiss'
import { optionTone } from '@/lib/listbox'
import { panelShift } from '@/lib/popover'

import { HOVER_STEP } from './button'

/**
 * `field` is a control with its own box; `inline` is the value of a labelled line —
 * "Фрагментов в ответе 10" — where a second bordered rectangle would only repeat the
 * label above it and take a row of its own.
 */
export type SelectOption = { value: string; label: string }

type SelectVariant = 'field' | 'inline'

const SELECT_TRIGGER: Record<SelectVariant, string> = {
  field:
    'flex min-h-11 w-full items-center justify-between gap-3 rounded-control border border-rule-strong bg-sheet px-2.5 text-left text-small text-ink transition-colors duration-150 ease-out-quick enabled:can-hover:border-ink-faint focus-visible:border-ink disabled:cursor-not-allowed disabled:text-ink-faint md:min-h-9',
  inline: `flex min-h-11 items-center gap-1 rounded-control px-1.5 text-small text-ink transition-colors duration-150 ease-out-quick enabled:can-hover:${HOVER_STEP} focus-visible:${HOVER_STEP} disabled:cursor-not-allowed disabled:text-ink-faint md:min-h-8`,
}

/** How much room a list wants under its control before flipping upward. */
const LIST_ROOM = 256

/** Where a popup sits, in window coordinates, so it can be drawn outside its own parent. */
type Anchor = { top: number; bottom: number; left: number; right: number }

/**
 * A select drawn by this interface, not by the operating system: the native popup cannot
 * inherit paper, ink or the marker, and on a Mac it lands in the middle of the page as a
 * dark blue menu. The keyboard and the ARIA contract are kept in full (combobox pattern),
 * because replacing the widget must not cost a keyboard user anything.
 */
export function Select({
  value,
  options,
  onChange,
  label,
  className = '',
  disabled = false,
  variant = 'field',
}: {
  value: string
  options: readonly SelectOption[]
  onChange: (value: string) => void
  /** Accessible name; the visible label sits next to the control. */
  label: string
  className?: string
  disabled?: boolean
  variant?: SelectVariant
}) {
  const id = useId()
  const root = useRef<HTMLDivElement>(null)
  const listRef = useRef<HTMLDivElement>(null)
  const [open, setOpen] = useState(false)
  const [anchor, setAnchor] = useState<Anchor | null>(null)
  const [place, setPlace] = useState<{ shift: number; up: boolean; maxHeight?: number }>({
    shift: 0,
    up: false,
  })
  const selected = Math.max(
    0,
    options.findIndex((option) => option.value === value),
  )
  const [active, setActive] = useState(selected)
  const optionId = (index: number) => `${id}-option-${index}`

  useDismiss(open, () => setOpen(false), [root, listRef])

  // The list is drawn at the top of the document, not inside its own row: a popover that
  // caps its height with `overflow-y-auto` — the request settings do — would slice a list
  // that hangs below the control, and the reader would see half a menu and a scrollbar
  // around it. The anchor is re-measured while it is open, so the list follows the panel
  // it belongs to when that panel scrolls or the window changes.
  useEffect(() => {
    if (!open) return
    function measure() {
      const element = root.current
      if (!element) return
      const box = element.getBoundingClientRect()
      setAnchor({ top: box.top, bottom: box.bottom, left: box.left, right: box.right })
    }
    measure()
    window.addEventListener('scroll', measure, true)
    window.addEventListener('resize', measure)
    return () => {
      window.removeEventListener('scroll', measure, true)
      window.removeEventListener('resize', measure)
    }
  }, [open])

  useLayoutEffect(() => {
    const panel = listRef.current
    if (!open || !anchor || !panel) return
    const rect = panel.getBoundingClientRect()
    const rawLeft =
      variant === 'inline'
        ? Math.min(anchor.right, window.innerWidth - 8) - rect.width
        : anchor.left
    const shift = panelShift(rawLeft, rect.width, window.innerWidth)
    const below = window.innerHeight - anchor.bottom - 12
    const above = anchor.top - 12
    const up = below < Math.min(LIST_ROOM, rect.height || LIST_ROOM) && above > below
    const maxHeight = Math.max(120, Math.min(LIST_ROOM, up ? above : below))
    if (shift !== place.shift || up !== place.up || maxHeight !== place.maxHeight) {
      setPlace({ shift, up, maxHeight })
    }
  }, [open, anchor, variant, place])

  useEffect(() => {
    if (!open) return
    document.getElementById(`${id}-option-${active}`)?.scrollIntoView({ block: 'nearest' })
  }, [active, open, id])

  function choose(index: number) {
    const option = options[index]
    if (option) onChange(option.value)
    setOpen(false)
  }

  function onKeyDown(event: KeyboardEvent<HTMLButtonElement>) {
    if (!open) {
      if (['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(event.key)) {
        event.preventDefault()
        setActive(selected)
        setOpen(true)
      }
      return
    }

    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      const step = event.key === 'ArrowDown' ? 1 : -1
      setActive((index) => (index + step + options.length) % options.length)
      return
    }
    if (event.key === 'Home' || event.key === 'End') {
      event.preventDefault()
      setActive(event.key === 'Home' ? 0 : options.length - 1)
      return
    }
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      choose(active)
      return
    }
    if (event.key === 'Escape' || event.key === 'Tab') {
      if (event.key === 'Escape') event.preventDefault()
      setOpen(false)
    }
  }

  return (
    <div ref={root} className={`relative ${className}`}>
      <button
        type="button"
        role="combobox"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={`${id}-list`}
        aria-activedescendant={open ? optionId(active) : undefined}
        aria-label={label}
        disabled={disabled}
        onClick={() => {
          if (open) {
            setOpen(false)
            return
          }
          setPlace({ shift: 0, up: false })
          setActive(selected)
          setOpen(true)
        }}
        onKeyDown={onKeyDown}
        className={SELECT_TRIGGER[variant]}
      >
        <span className="truncate" title={options[selected]?.label}>
          {options[selected]?.label ?? ''}
        </span>
        <svg
          viewBox="0 0 12 8"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.6"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
          className={`size-3 shrink-0 text-ink-faint transition-transform duration-150 ease-out-quick ${
            open ? 'rotate-180' : ''
          }`}
        >
          <path d="M1 1.5 6 6.5l5-5" />
        </svg>
      </button>

      {open && anchor
        ? createPortal(
            <div
              ref={listRef}
              role="listbox"
              id={`${id}-list`}
              aria-label={label}
              style={{
                position: 'fixed',
                minWidth: anchor.right - anchor.left,
                maxHeight: place.maxHeight,
                ...(place.up
                  ? { bottom: window.innerHeight - anchor.top + 4 }
                  : { top: anchor.bottom + 4 }),
                ...(variant === 'inline'
                  ? { right: Math.max(8, window.innerWidth - anchor.right) }
                  : { left: anchor.left }),
                ...(place.shift ? { transform: `translateX(${place.shift}px)` } : {}),
              }}
              className="z-40 max-h-64 w-max max-w-64 overflow-y-auto rounded-panel border border-rule-strong bg-sheet p-1 shadow-pop"
              onMouseDown={(event) => event.preventDefault()}
            >
              {options.map((option, index) => {
                const isSelected = option.value === value
                return (
                  <div
                    key={option.value}
                    id={optionId(index)}
                    role="option"
                    aria-selected={isSelected}
                    onMouseEnter={() => setActive(index)}
                    onClick={() => choose(index)}
                    className={`flex min-h-11 cursor-pointer items-center justify-between gap-3 rounded-control px-2.5 py-1.5 text-small md:min-h-0 ${optionTone(
                      index === active,
                    )} ${isSelected ? 'font-medium' : ''}`}
                  >
                    <span className="truncate" title={option.label}>
                      {option.label}
                    </span>
                    {isSelected ? (
                      <svg
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="2"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        aria-hidden="true"
                        className="size-3.5 shrink-0"
                      >
                        <path d="m5 12 4.5 4.5L19 7" />
                      </svg>
                    ) : null}
                  </div>
                )
              })}
            </div>,
            document.body,
          )
        : null}
    </div>
  )
}
