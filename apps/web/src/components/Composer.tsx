import { useEffect, useState } from 'react'
import type { KeyboardEvent, ReactNode } from 'react'

import { DocumentPicker } from './DocumentPicker'
import type { DocumentOption } from './DocumentPicker'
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
  /** The corpus the `@` picker offers; empty hides the picker. */
  documents?: readonly DocumentOption[]
  /** Documents the question is narrowed to; each one becomes a removable chip. */
  selected?: readonly DocumentOption[]
  onAddDocument?: (id: string) => void
  onRemoveDocument?: (id: string) => void
  /** Extra request controls, rendered inside the settings popover. */
  settings?: ReactNode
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
 *
 * A trailing `@` opens the document picker, the way a person starts naming a document
 * mid-sentence. The marker is removed when a document is chosen, so the question keeps
 * only the words that were meant for the answerer.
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
  documents = [],
  selected = [],
  onAddDocument,
  onRemoveDocument,
  settings,
}: ComposerProps) {
  const blocked = pending || disabled || value.trim().length === 0
  // A phone that opens the keyboard before the reader has chosen a question hides the
  // corpus behind it; a device without a touch screen can take the focus immediately.
  const [focus] = useState(() => autoFocus && navigator.maxTouchPoints === 0)
  const [picker, setPicker] = useState(false)

  const offered = documents.filter((option) => !selected.some((doc) => doc.id === option.id))

  function change(next: string) {
    onChange(next)
    setPicker(offered.length > 0 && next.endsWith('@'))
  }

  function pick(id: string) {
    onAddDocument?.(id)
    setPicker(false)
    onChange(value.replace(/@\s*$/, ''))
  }

  function keyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Escape' && picker) {
      event.preventDefault()
      setPicker(false)
      return
    }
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
      {selected.length > 0 ? (
        <ul aria-label="Вопрос по документам" className="mb-1 flex flex-wrap gap-1 px-1">
          {selected.map((doc) => (
            <li key={doc.id}>
              <span className="inline-flex max-w-full items-center gap-1 rounded-full bg-neutral-100 py-0.5 pl-2 pr-1 text-xs text-neutral-800">
                <span className="truncate">{doc.name}</span>
                <button
                  type="button"
                  onClick={() => onRemoveDocument?.(doc.id)}
                  aria-label={`Убрать ${doc.name}`}
                  className="rounded-full px-1 leading-none text-neutral-500 hover:bg-neutral-200 hover:text-neutral-900"
                >
                  ×
                </button>
              </span>
            </li>
          ))}
        </ul>
      ) : null}

      {picker ? (
        <DocumentPicker options={offered} onPick={pick} onClose={() => setPicker(false)} />
      ) : null}

      <textarea
        value={value}
        onChange={(event) => change(event.target.value)}
        onKeyDown={keyDown}
        placeholder={placeholder}
        autoFocus={focus}
        rows={2}
        disabled={disabled}
        aria-label="Вопрос"
        className="block w-full resize-y bg-transparent px-2 py-1.5 text-sm outline-none disabled:text-neutral-400"
      />

      <div className="flex flex-wrap items-center gap-2 px-1 pb-0.5">
        {pending ? (
          <div className="flex flex-wrap items-center gap-3">
            <Elapsed />
            {onCancel ? (
              <Button variant="ghost" size="sm" onClick={onCancel} aria-label="Остановить ответ">
                Стоп
              </Button>
            ) : null}
          </div>
        ) : (
          <span className="mr-auto hidden text-xs text-neutral-500 sm:inline">
            Enter - отправить, @ - выбрать документ
          </span>
        )}

        {offered.length > 0 && !pending ? (
          <Button variant="ghost" size="sm" onClick={() => setPicker((open) => !open)}>
            @ Документ
          </Button>
        ) : null}

        {settings ? (
          <details className="relative">
            <summary className="inline-flex min-h-8 cursor-pointer select-none items-center rounded-md px-2 text-xs font-medium text-neutral-600 hover:bg-neutral-100">
              Настройки
            </summary>
            <div className="absolute bottom-full right-0 z-20 mb-1 w-64 space-y-2 rounded-lg border border-neutral-200 bg-white p-3 text-sm shadow-lg">
              {settings}
            </div>
          </details>
        ) : null}

        <Button type="submit" disabled={blocked}>
          {pending ? 'Отвечаю…' : 'Спросить'}
        </Button>
      </div>
    </form>
  )
}
