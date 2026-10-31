import type { KeyboardEvent } from 'react'

import { Button } from './ui'

type ComposerProps = {
  value: string
  onChange: (value: string) => void
  onSubmit: () => void
  pending: boolean
  disabled?: boolean
  placeholder?: string
  autoFocus?: boolean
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
  disabled = false,
  placeholder = 'Что найти в корпусе?',
  autoFocus = false,
}: ComposerProps) {
  const blocked = pending || disabled || value.trim().length === 0

  function keyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      if (!blocked) onSubmit()
    }
  }

  return (
    <form
      className="rounded-xl border border-neutral-300 bg-white p-2 shadow-sm focus-within:border-neutral-900"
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
        autoFocus={autoFocus}
        rows={3}
        disabled={disabled}
        className="block w-full resize-y bg-transparent px-2 py-1.5 text-sm outline-none disabled:text-neutral-400"
      />
      <div className="flex flex-wrap items-center justify-between gap-2 px-1 pb-0.5">
        <span className="text-xs text-neutral-500">
          Enter - отправить, Shift+Enter - новая строка
        </span>
        <Button type="submit" disabled={blocked}>
          {pending ? 'Думаю…' : 'Спросить'}
        </Button>
      </div>
    </form>
  )
}
