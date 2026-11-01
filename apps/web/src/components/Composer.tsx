import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { KeyboardEvent, ReactNode } from 'react'

import { DocumentPicker } from './DocumentPicker'
import type { DocumentOption } from './DocumentPicker'
import { Button, CloseButton } from './ui'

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
    <span role="status" className="numeric font-mono text-caption text-ink-soft">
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
  const [settingsOpen, setSettingsOpen] = useState(false)
  const pickerRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const settingsRef = useRef<HTMLDivElement>(null)
  const settingsTriggerRef = useRef<HTMLButtonElement>(null)

  // The field grows with the question instead of offering a drag handle: on a phone the
  // handle is unusable, and on a desktop it is the only piece of native chrome on screen.
  useLayoutEffect(() => {
    const node = inputRef.current
    if (!node) return
    node.style.height = 'auto'
    node.style.height = `${Math.min(node.scrollHeight, 240)}px`
  }, [value])

  // A popover over the question, not a panel that pushes it down: attaching a document
  // is a detour, and the words already typed must stay where the reader left them.
  useEffect(() => {
    if (!picker) return
    function onPointerDown(event: PointerEvent) {
      const target = event.target as Node
      if (pickerRef.current?.contains(target) || triggerRef.current?.contains(target)) return
      setPicker(false)
    }
    document.addEventListener('pointerdown', onPointerDown)
    return () => document.removeEventListener('pointerdown', onPointerDown)
  }, [picker])

  useEffect(() => {
    if (!settingsOpen) return
    function onPointerDown(event: PointerEvent) {
      const target = event.target as Node
      if (settingsRef.current?.contains(target) || settingsTriggerRef.current?.contains(target)) {
        return
      }
      setSettingsOpen(false)
    }
    function onKeyDown(event: globalThis.KeyboardEvent) {
      // An open Select owns Escape first; only then does the panel close.
      if (event.key !== 'Escape' || event.defaultPrevented) return
      setSettingsOpen(false)
      settingsTriggerRef.current?.focus()
    }
    document.addEventListener('pointerdown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('pointerdown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [settingsOpen])

  const offered = documents.filter((option) => !selected.some((doc) => doc.id === option.id))

  function change(next: string) {
    onChange(next)
    setPicker(offered.length > 0 && next.endsWith('@'))
  }

  function pick(id: string) {
    onAddDocument?.(id)
    setPicker(false)
    onChange(value.replace(/@\s*$/, ''))
    inputRef.current?.focus()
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
      className="relative rounded-panel border border-rule-strong bg-sheet shadow-sheet transition-colors duration-150 ease-out-quick focus-within:border-ink"
      onSubmit={(event) => {
        event.preventDefault()
        if (!blocked) onSubmit()
      }}
    >
      {selected.length > 0 ? (
        <ul aria-label="Вопрос по документам" className="flex flex-wrap gap-1 px-2 pt-2">
          {selected.map((doc) => (
            <li key={doc.id}>
              <span className="inline-flex min-h-10 max-w-full items-center gap-1 rounded-control border border-rule bg-paper pl-2 pr-0.5 text-caption text-ink-soft">
                <span className="truncate">{doc.name}</span>
                <button
                  type="button"
                  onClick={() => onRemoveDocument?.(doc.id)}
                  aria-label={`Убрать ${doc.name}`}
                  className="flex size-8 shrink-0 items-center justify-center rounded-control text-base leading-none text-ink-faint transition-colors hover:bg-rule hover:text-ink"
                >
                  ×
                </button>
              </span>
            </li>
          ))}
        </ul>
      ) : null}

      {/* On a phone the picker opens inside the composer, where the keyboard leaves no
          room for a floating panel; on a wide screen it is a popover above the field. */}
      {picker ? (
        <div
          ref={pickerRef}
          className="border-b border-rule p-2 md:absolute md:bottom-full md:right-0 md:mb-2 md:w-80 md:border-0 md:p-0"
        >
          <DocumentPicker
            options={offered}
            onPick={pick}
            onClose={() => {
              setPicker(false)
              triggerRef.current?.focus()
            }}
            className="md:rounded-panel md:border md:border-rule-strong md:bg-sheet md:p-3 md:shadow-pop"
          />
        </div>
      ) : null}

      <textarea
        ref={inputRef}
        value={value}
        onChange={(event) => change(event.target.value)}
        onKeyDown={keyDown}
        placeholder={placeholder}
        autoFocus={focus}
        rows={2}
        disabled={disabled}
        aria-label="Вопрос"
        className="block w-full resize-none overflow-y-auto bg-transparent px-3.5 pb-1 pt-3 font-serif text-read leading-[1.5] text-ink outline-none placeholder:text-ink-faint disabled:text-ink-faint"
      />

      <div className="flex flex-wrap items-center gap-2 px-2 pb-1.5">
        {pending ? (
          <div className="flex flex-wrap items-center gap-2">
            <Elapsed />
            {onCancel ? (
              <Button variant="ghost" size="md" onClick={onCancel} aria-label="Остановить ответ">
                Стоп
              </Button>
            ) : null}
          </div>
        ) : (
          <span className="mr-auto" />
        )}

        {offered.length > 0 && !pending ? (
          <Button
            variant="ghost"
            size="md"
            ref={triggerRef}
            aria-expanded={picker}
            aria-label="Прикрепить документ"
            title="Прикрепить документ"
            onClick={() => {
              setSettingsOpen(false)
              setPicker((open) => !open)
            }}
          >
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              className="size-4"
              aria-hidden="true"
            >
              <path
                d="M8 12.5l6.2-6.2a2.5 2.5 0 0 1 3.5 3.5l-7.4 7.4a4 4 0 0 1-5.7-5.7l7.1-7.1"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
            Документ
          </Button>
        ) : null}

        {settings ? (
          <button
            type="button"
            ref={settingsTriggerRef}
            aria-expanded={settingsOpen}
            onClick={() => {
              setPicker(false)
              setSettingsOpen((open) => !open)
            }}
            className="inline-flex min-h-11 items-center gap-1.5 rounded-control px-2 text-small font-medium text-ink-soft transition-colors hover:bg-rule/50 hover:text-ink md:min-h-9"
          >
            Настройки
            <svg
              viewBox="0 0 12 8"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
              className={`size-3 transition-transform duration-150 ease-out-quick ${
                // The panel opens upwards on a desktop and downwards inside the phone
                // composer, so the closed arrow points at the edge the panel comes from.
                settingsOpen ? 'rotate-180 md:rotate-0' : 'md:rotate-180'
              }`}
            >
              <path d="M1 1.5 6 6.5l5-5" />
            </svg>
          </button>
        ) : null}

        <Button type="submit" disabled={blocked}>
          {pending ? 'Отвечаю…' : 'Спросить'}
        </Button>
      </div>

      {settings && settingsOpen ? (
        <div
          ref={settingsRef}
          className="max-h-[70dvh] overflow-y-auto border-t border-rule px-3 py-3 md:absolute md:bottom-full md:right-0 md:z-20 md:mb-2 md:w-72 md:rounded-panel md:border md:border-rule-strong md:bg-sheet md:p-3 md:shadow-pop"
        >
          <div className="mb-2 flex items-center justify-between gap-2 border-b border-rule pb-1.5">
            <p className="text-small font-medium text-ink">Настройки</p>
            <CloseButton
              label="Закрыть настройки"
              onClick={() => {
                setSettingsOpen(false)
                settingsTriggerRef.current?.focus()
              }}
            />
          </div>
          {settings}
        </div>
      ) : null}
    </form>
  )
}
