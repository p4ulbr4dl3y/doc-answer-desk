import { useMemo, useState } from 'react'
import type { KeyboardEvent } from 'react'

export type DocumentOption = {
  id: string
  name: string
}

/**
 * The `@` picker filters the corpus the chat already loaded. It is a list of names, not
 * ids: a person chooses a document they recognise, and the id stays in the link.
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
  const [needle, setNeedle] = useState('')
  const visible = useMemo(() => {
    const text = needle.trim().toLowerCase()
    const matches = text
      ? options.filter((option) => option.name.toLowerCase().includes(text))
      : options
    return matches.slice(0, 8)
  }, [needle, options])

  function keyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'Escape') {
      event.preventDefault()
      onClose()
    }
  }

  return (
    <div
      role="dialog"
      aria-label="Выбрать документ"
      className="mb-2 rounded-control border border-rule bg-paper p-2"
    >
      <input
        type="search"
        autoFocus
        value={needle}
        onChange={(event) => setNeedle(event.target.value)}
        onKeyDown={keyDown}
        placeholder="Название документа"
        aria-label="Название документа"
        className="min-h-11 w-full rounded-control border border-rule-strong bg-sheet px-2 text-[16px] text-ink outline-none focus:border-ink md:min-h-9 md:text-[14px]"
      />
      {visible.length === 0 ? (
        <p className="px-1 py-2 text-[12px] text-ink-faint">Такого документа нет.</p>
      ) : (
        <ul role="listbox" aria-label="Документы" className="mt-1 max-h-56 overflow-y-auto">
          {visible.map((option) => (
            <li key={option.id}>
              <button
                type="button"
                role="option"
                aria-selected={false}
                onClick={() => onPick(option.id)}
                className="flex min-h-11 w-full items-center rounded-[3px] px-2 text-left text-[13.5px] text-ink transition-colors hover:bg-marker-soft md:min-h-9"
              >
                {option.name}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
