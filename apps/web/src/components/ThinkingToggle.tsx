import { useEffect, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { createPortal } from 'react-dom'

import { useDismiss } from '@/hooks/useDismiss'
import { roomAround, stickyTopInset } from '@/lib/popover'

import { Button } from './ui'

export type ThinkingMode = 'auto' | 'on' | 'off'

export type ThinkingOption = {
  value: ThinkingMode
  short: string
  label: string
  description: string
}

const THINKING_OPTIONS = [
  {
    value: 'auto',
    short: 'авто',
    label: 'авто (рекомендуется)',
    description: 'быстрый ответ, рассуждения при сомнениях',
  },
  {
    value: 'on',
    short: 'вкл',
    label: 'включено',
    description: 'глубокий анализ каждого вопроса',
  },
  {
    value: 'off',
    short: 'выкл',
    label: 'выключено',
    description: 'быстрый ответ без рассуждений',
  },
] as const satisfies readonly ThinkingOption[]

export type ThinkingToggleProps = {
  value?: ThinkingMode
  onChange?: (mode: ThinkingMode) => void
  open?: boolean
  onOpenChange?: (open: boolean) => void
  disabled?: boolean
}

/**
 * Switcher for the model's thinking (reasoning) mode: auto, on or off.
 *
 * Placed in the composer's left toolbar block. The sign names the control; the value
 * stays visible at every width, and the accessible name keeps both (ADR-0107).
 */
export function ThinkingToggle({
  value = 'auto',
  onChange,
  open: controlledOpen,
  onOpenChange,
  disabled = false,
}: ThinkingToggleProps) {
  const [uncontrolledOpen, setUncontrolledOpen] = useState(false)
  const isControlled = controlledOpen !== undefined
  const isOpen = isControlled ? controlledOpen : uncontrolledOpen

  function setOpen(next: boolean) {
    if (!isControlled) {
      setUncontrolledOpen(next)
    }
    onOpenChange?.(next)
  }

  const [room, setRoom] = useState<{ side: 'up' | 'down'; size: number }>({ side: 'up', size: 0 })
  const triggerRef = useRef<HTMLButtonElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  const [formNode, setFormNode] = useState<HTMLFormElement | null>(null)

  useEffect(() => {
    if (triggerRef.current) {
      setFormNode(triggerRef.current.closest('form'))
    }
  }, [])

  useDismiss(isOpen, () => setOpen(false), [menuRef, triggerRef])

  useEffect(() => {
    if (!isOpen) return
    const currentItem = menuRef.current?.querySelector<HTMLButtonElement>('[aria-checked="true"]')
    if (currentItem) {
      currentItem.focus()
    } else {
      const firstItem = menuRef.current?.querySelector<HTMLButtonElement>('[role="menuitemradio"]')
      firstItem?.focus()
    }
  }, [isOpen])

  const currentOption =
    THINKING_OPTIONS.find((option) => option.value === value) ?? THINKING_OPTIONS[0]!

  const [leftOffset, setLeftOffset] = useState(0)

  function openMenu() {
    const trigger = triggerRef.current
    const form = trigger?.closest('form') ?? null
    setFormNode(form)
    const box = form?.getBoundingClientRect() ?? trigger?.getBoundingClientRect()
    const r = roomAround(box, 200, stickyTopInset())
    setRoom({ side: r.side === 'down' ? 'down' : 'up', size: r.size })
    if (form && trigger) {
      const formRect = form.getBoundingClientRect()
      const triggerRect = trigger.getBoundingClientRect()
      const rawLeft = Math.max(0, Math.round(triggerRect.left - formRect.left))
      const viewportOverflow = Math.round(triggerRect.left + 288 - (window.innerWidth - 8))
      const shift = viewportOverflow > 0 ? viewportOverflow : 0
      setLeftOffset(Math.max(0, rawLeft - shift))
    }
    setOpen(true)
  }

  function handleKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      setOpen(false)
      triggerRef.current?.focus()
      return
    }
    if (event.key === 'Tab') {
      setOpen(false)
      return
    }
    const items = Array.from(
      event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="menuitemradio"]'),
    )
    if (items.length === 0) return
    const active = items.indexOf(document.activeElement as HTMLButtonElement)
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      const next = active === -1 ? 0 : (active + 1) % items.length
      items[next]?.focus()
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      const prev = active === -1 ? items.length - 1 : (active - 1 + items.length) % items.length
      items[prev]?.focus()
    } else if (event.key === 'Home') {
      event.preventDefault()
      items[0]?.focus()
    } else if (event.key === 'End') {
      event.preventDefault()
      items[items.length - 1]?.focus()
    }
  }

  const placeClass = room.side === 'down' ? 'top-full mt-2' : 'bottom-full mb-2'

  const menu = isOpen ? (
    <div
      ref={menuRef}
      id="thinking-mode-menu"
      role="menu"
      aria-label="Режим мышления"
      onKeyDown={handleKeyDown}
      style={{ left: formNode ? leftOffset : 0, maxHeight: room.size || undefined }}
      className={`absolute z-30 w-72 max-w-[calc(100vw-2rem)] rounded-panel border border-rule-strong bg-sheet p-1.5 shadow-pop ${placeClass}`}
    >
      {THINKING_OPTIONS.map((option) => {
        const isSelected = option.value === value
        return (
          <button
            key={option.value}
            type="button"
            role="menuitemradio"
            aria-checked={isSelected}
            tabIndex={isSelected ? 0 : -1}
            onClick={() => {
              onChange?.(option.value)
              setOpen(false)
              triggerRef.current?.focus()
            }}
            className={`flex min-h-11 w-full items-start gap-2.5 rounded-control px-2.5 py-2 text-left transition-colors can-hover:bg-rule/60 focus-visible:bg-rule/60 focus-visible:outline-none md:min-h-0 ${
              isSelected ? 'bg-rule/30' : ''
            }`}
          >
            <span
              className="mt-0.5 flex size-4 shrink-0 items-center justify-center text-ink"
              aria-hidden="true"
            >
              {isSelected ? (
                <svg
                  viewBox="0 0 12 12"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  className="size-3"
                >
                  <path d="M2 6.2 4.7 9 10 3.4" />
                </svg>
              ) : null}
            </span>
            <span className="flex min-w-0 flex-1 flex-col">
              <span className="text-small font-medium text-ink">{option.label}</span>
              <span className="text-caption text-ink-soft">{option.description}</span>
            </span>
          </button>
        )
      })}
    </div>
  ) : null

  return (
    <div className="relative">
      <Button
        ref={triggerRef}
        variant="ghost"
        size="md"
        aria-haspopup="menu"
        aria-expanded={isOpen}
        aria-controls="thinking-mode-menu"
        aria-label={`Мышление: ${currentOption.short}`}
        title={`Режим мышления: ${currentOption.label}`}
        disabled={disabled}
        className="px-2.5 sm:px-3.5"
        onClick={() => {
          if (isOpen) {
            setOpen(false)
          } else {
            openMenu()
          }
        }}
      >
        <svg
          viewBox="0 0 16 16"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.6"
          strokeLinecap="round"
          strokeLinejoin="round"
          className="size-4 shrink-0"
          aria-hidden="true"
        >
          <path d="M8 1.5 C8 5 11 8 14.5 8 C11 8 8 11 8 14.5 C8 11 5 8 1.5 8 C5 8 8 5 8 1.5 Z" />
        </svg>
        {/* The sign names the control; the value still distinguishes all three answers.
            A reserved box keeps the send target still when the reader changes mode. */}
        <span className="min-w-9 text-center">{currentOption.short}</span>
        <svg
          viewBox="0 0 12 8"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.6"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
          className={`size-3 transition-transform duration-150 ease-out-quick ${
            isOpen ? 'rotate-180' : ''
          }`}
        >
          <path d="M1 1.5 6 6.5l5-5" />
        </svg>
      </Button>

      {formNode && menu ? createPortal(menu, formNode) : menu}
    </div>
  )
}
