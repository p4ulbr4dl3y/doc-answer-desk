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
    <span role="status" className="numeric font-mono text-[11px] text-ink-soft">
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
    // The composer is the one surface that lifts off the paper: it is where the reader
    // acts, and it stays legible while the keyboard is open.
    <form
      className="rounded-panel border border-rule-strong bg-sheet shadow-sheet transition-colors duration-150 ease-out-quick focus-within:border-ink"
      onSubmit={(event) => {
        event.preventDefault()
        if (!blocked) onSubmit()
      }}
    >
      {selected.length > 0 ? (
        <ul aria-label="Вопрос по документам" className="flex flex-wrap gap-1 px-2 pt-2">
          {selected.map((doc) => (
            <li key={doc.id}>
              <span className="inline-flex max-w-full items-center gap-1 rounded-[3px] border border-rule bg-paper py-0.5 pl-2 pr-0.5 text-[12px] text-ink-soft">
                <span className="truncate">{doc.name}</span>
                <button
                  type="button"
                  onClick={() => onRemoveDocument?.(doc.id)}
                  aria-label={`Убрать ${doc.name}`}
                  className="rounded-[2px] px-1.5 leading-none text-ink-faint transition-colors hover:bg-rule hover:text-ink"
                >
                  ×
                </button>
              </span>
            </li>
          ))}
        </ul>
      ) : null}

      {picker ? (
        <div className="px-2 pt-2">
          <DocumentPicker options={offered} onPick={pick} onClose={() => setPicker(false)} />
        </div>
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
        className="block w-full resize-y bg-transparent px-3.5 pb-1 pt-3 font-serif text-[16.5px] leading-[1.55] text-ink outline-none placeholder:text-ink-faint disabled:text-ink-faint"
      />

      <div className="flex flex-wrap items-center gap-2 px-2 pb-1.5">
        {pending ? (
          <div className="flex flex-wrap items-center gap-2">
            <Elapsed />
            {onCancel ? (
              <Button variant="ghost" size="sm" onClick={onCancel} aria-label="Остановить ответ">
                Стоп
              </Button>
            ) : null}
          </div>
        ) : (
          <span className="mr-auto hidden pl-1 text-[12px] text-ink-faint sm:inline">
            Enter - отправить, Shift+Enter - новая строка, @ - документ
          </span>
        )}

        {offered.length > 0 && !pending ? (
          <Button variant="ghost" size="sm" onClick={() => setPicker((open) => !open)}>
            @ Документ
          </Button>
        ) : null}

        {settings ? (
          <details className="relative">
            <summary className="inline-flex min-h-11 cursor-pointer select-none items-center rounded-control px-2 text-[13px] font-medium text-ink-soft transition-colors hover:bg-rule/50 hover:text-ink md:min-h-8">
              Настройки
            </summary>
            <div className="absolute bottom-full right-0 z-20 mb-2 w-64 space-y-2.5 rounded-panel border border-rule-strong bg-sheet p-3 text-sm shadow-pop">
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
