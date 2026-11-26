import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import type { KeyboardEvent } from 'react'

import { useDismiss } from '@/hooks/useDismiss'
import { optionTone, revealOption } from '@/lib/listbox'
import { panelShift } from '@/lib/popover'

import { HOVER_STEP } from './button'
import { Icon } from './icons'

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
  align,
  placeholder,
}: {
  value: string
  /** The options, and — when the control may stand for none — the empty choice first. */
  options: readonly SelectOption[]
  onChange: (value: string) => void
  /** Accessible name; the visible label sits next to the control. */
  label: string
  className?: string
  disabled?: boolean
  variant?: SelectVariant
  /**
   * What "no choice" is called, when it is one. The empty option is prepended, so the
   * keyboard reaches it like any other row and `onChange('')` is a choice the caller asked
   * for rather than a missing value.
   */
  placeholder?: string
  /** Which edge of the trigger the popup anchors to (`inline` defaults to `end`). */
  align?: 'start' | 'end'
}) {
  const endAligned = (align ?? (variant === 'inline' ? 'end' : 'start')) === 'end'
  const id = useId()
  const root = useRef<HTMLDivElement>(null)
  const listRef = useRef<HTMLDivElement>(null)
  const [open, setOpen] = useState(false)
  const [anchor, setAnchor] = useState<Anchor | null>(null)
  const [place, setPlace] = useState<{ shift: number; up: boolean; maxHeight?: number }>({
    shift: 0,
    up: false,
  })
  // `-1` is a real state, not a missing row: an empty `value` means the choice is the
  // absence of one («Без привязки»), and a control that silently showed the first document
  // as chosen would publish a ruling attached to a regulation nobody picked.
  const rows = useMemo(
    () => (placeholder === undefined ? options : [{ value: '', label: placeholder }, ...options]),
    [options, placeholder],
  )
  const selected = rows.findIndex((option) => option.value === value)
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
    const rawLeft = endAligned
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
  }, [open, anchor, endAligned, place])

  useEffect(() => {
    if (!open) return
    // `lib/listbox` owns the one way a list brings its cursor back on screen, and it keeps
    // the optional call jsdom needs: a test has no layout, and a scroll that throws there
    // fails a suite that is about the control's choices (`revealOption`).
    revealOption(`${id}-option-${active}`)
  }, [active, open, id])

  /** The row Enter takes: the cursor, or — before a cursor was moved — the current value. */
  function target(): number {
    return active >= 0 ? active : selected
  }

  function choose(index: number) {
    const option = rows[index]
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
      setActive((index) => (index + step + rows.length) % rows.length)
      return
    }
    if (event.key === 'Home' || event.key === 'End') {
      event.preventDefault()
      setActive(event.key === 'Home' ? 0 : rows.length - 1)
      return
    }
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      choose(target())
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
        <span
          // `title` is the value's own words, so a truncated option stays readable on
          // hover; the empty choice has nothing to truncate and nothing to promise.
          title={rows[selected]?.label}
          className={`truncate ${selected >= 0 ? '' : 'text-ink-faint'}`}
        >
          {rows[selected]?.label ?? ''}
        </span>
        <Icon
          name="chevronDown"
          className={`size-3.5 text-ink-faint transition-transform duration-150 ease-out-quick ${
            open ? 'rotate-180' : ''
          }`}
        />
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
                ...(endAligned
                  ? { right: Math.max(8, window.innerWidth - anchor.right) }
                  : { left: anchor.left }),
                ...(place.shift ? { transform: `translateX(${place.shift}px)` } : {}),
              }}
              className="z-40 max-h-64 w-max max-w-64 overflow-y-auto rounded-panel border border-rule-strong bg-sheet p-1 shadow-pop"
              onMouseDown={(event) => event.preventDefault()}
            >
              {rows.map((option, index) => {
                const isSelected = option.value === value
                return (
                  <div
                    key={`${index}:${option.value}`}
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
                    {isSelected ? <Icon name="check" className="size-3.5" /> : null}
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
