import { useId, useMemo, useState } from 'react'
import type { KeyboardEvent } from 'react'

export type DocumentOption = {
  id: string
  name: string
}

/**
 * The picker filters the corpus the chat already loaded. It is a list of names, not
 * ids: a person chooses a document they recognise, and the id stays in the link.
 *
 * Enter takes the first match, so the common case (type three letters, press Enter) is
 * one gesture; arrows move through the list for anyone who prefers to look.
 */
export function DocumentPicker({
  options,
  onPick,
  onClose,
}: {
  options: readonly DocumentOption[]
  onPick: (id: string) => void
  onClose: () => void
}) {
  const id = useId()
  const [needle, setNeedle] = useState('')
  const [active, setActive] = useState(0)
  const visible = useMemo(() => {
    const text = needle.trim().toLowerCase()
    const matches = text
      ? options.filter((option) => option.name.toLowerCase().includes(text))
      : options
    return matches.slice(0, 20)
  }, [needle, options])

  const current = Math.min(active, Math.max(visible.length - 1, 0))
  const optionId = (index: number) => `${id}-option-${index}`

  function keyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'Escape') {
      event.preventDefault()
      onClose()
      return
    }
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      if (visible.length === 0) return
      event.preventDefault()
      const step = event.key === 'ArrowDown' ? 1 : -1
      setActive(
        (index) => (Math.min(index, visible.length - 1) + step + visible.length) % visible.length,
      )
      return
    }
    if (event.key === 'Enter') {
      // Enter belongs to the picker while it is open, not to the question form.
      event.preventDefault()
      const option = visible[current]
      if (option) onPick(option.id)
    }
  }

  return (
    <div
      role="dialog"
      aria-label="Прикрепить документ"
      className="rounded-panel border border-rule-strong bg-sheet p-2 shadow-pop"
    >
      <div className="mb-2 flex items-center justify-between gap-2 px-0.5">
        <p className="text-small font-medium text-ink">Прикрепить документ</p>
        <button
          type="button"
          onClick={onClose}
          aria-label="Закрыть"
          className="flex size-11 shrink-0 items-center justify-center rounded-control text-base leading-none text-ink-faint transition-colors hover:bg-rule/60 hover:text-ink md:size-8"
        >
          ×
        </button>
      </div>
      <input
        type="search"
        autoFocus
        autoComplete="off"
        spellCheck={false}
        role="combobox"
        aria-expanded="true"
        aria-controls={`${id}-list`}
        aria-activedescendant={visible.length > 0 ? optionId(current) : undefined}
        aria-autocomplete="list"
        value={needle}
        onChange={(event) => {
          setNeedle(event.target.value)
          setActive(0)
        }}
        onKeyDown={keyDown}
        placeholder="Название документа"
        aria-label="Название документа"
        className="field min-h-11 bg-sheet px-2 md:min-h-9"
      />
      {visible.length === 0 ? (
        <p className="px-1 py-2 text-caption text-ink-faint">Такого документа нет.</p>
      ) : (
        <ul
          id={`${id}-list`}
          role="listbox"
          aria-label="Документы"
          className="mt-1 max-h-56 overflow-y-auto"
        >
          {visible.map((option, index) => (
            <li key={option.id}>
              <button
                type="button"
                id={optionId(index)}
                role="option"
                aria-selected={index === current}
                onMouseEnter={() => setActive(index)}
                onClick={() => onPick(option.id)}
                className={`flex min-h-11 w-full items-center rounded-control px-2 text-left text-small text-ink transition-colors md:min-h-9 ${
                  index === current ? 'bg-marker-soft' : 'hover:bg-marker-soft/60'
                }`}
              >
                <span className="truncate">{option.name}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
