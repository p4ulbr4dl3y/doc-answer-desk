import { useEffect, useState } from 'react'
import type { KeyboardEvent } from 'react'

import { Button } from './ui'

type ComposerProps = {
  value: string
  onChange: (value: string) => void
  onSubmit: () => void
  pending: boolean
  onCancel?: () => void
  disabled?: boolean
  placeholder?: string
  autoFocus?: boolean
}

/** The wait is long enough to need a clock, so the screen is not dead. */
function Elapsed() {
  const [seconds, setSeconds] = useState(0)

  useEffect(() => {
    const timer = window.setInterval(() => setSeconds((value) => value + 1), 1000)
    return () => window.clearInterval(timer)
  }, [])

  return (
    <span role="status" className="text-xs text-neutral-600">
      Ищу ответ… {seconds} с
    </span>
  )
}

/**
 * Enter sends, Shift+Enter breaks the line: a question is usually one paragraph, and a
 * textarea that only sends on click makes a keyboard-only dialogue tedious.
 */
export function Composer({
  value,
  onChange,
  onSubmit,
  pending,
  onCancel,
  disabled = false,
  placeholder = 'Что найти в документах?',
  autoFocus = false,
}: ComposerProps) {
  const blocked = pending || disabled || value.trim().length === 0
  // A phone that opens the keyboard before the reader has chosen a question hides the
  // corpus behind it; a device without a touch screen can take the focus immediately.
  const [focus] = useState(() => autoFocus && navigator.maxTouchPoints === 0)

  function keyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      if (!blocked) onSubmit()
    }
  }

  return (
    <form
      className="rounded-2xl border border-neutral-300 bg-white p-2 shadow-sm focus-within:border-neutral-900"
      onSubmit={(event) => {
        event.preventDefault()
        if (!blocked) onSubmit()
      }}
    >
      <textarea
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={keyDown}
        placeholder={placeholder}
        autoFocus={focus}
        rows={2}
        disabled={disabled}
        aria-label="Вопрос"
        className="block w-full resize-y bg-transparent px-2 py-1.5 text-sm outline-none disabled:text-neutral-400"
      />
      <div className="flex flex-wrap items-center justify-end gap-2 px-1 pb-0.5">
        {pending ? (
          <div className="flex flex-wrap items-center gap-3">
            <Elapsed />
            {onCancel ? (
              <Button variant="ghost" size="sm" onClick={onCancel}>
                Прекратить ожидание
              </Button>
            ) : null}
          </div>
        ) : (
          <span className="mr-auto hidden text-xs text-neutral-500 sm:inline">
            Enter - отправить, Shift+Enter - строка
          </span>
        )}
        <Button type="submit" disabled={blocked}>
          {pending ? 'Отвечаю…' : 'Спросить'}
        </Button>
      </div>
    </form>
  )
}
