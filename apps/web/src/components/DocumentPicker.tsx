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
      className="mx-1 mb-2 rounded-lg border border-neutral-200 bg-white p-2 shadow-sm"
    >
      <input
        type="search"
        autoFocus
        value={needle}
        onChange={(event) => setNeedle(event.target.value)}
        onKeyDown={keyDown}
        placeholder="Название документа"
        aria-label="Название документа"
        className="min-h-9 w-full rounded-md border border-neutral-300 px-2 text-sm outline-none focus:border-neutral-900"
      />
      {visible.length === 0 ? (
        <p className="px-1 py-2 text-xs text-neutral-500">Такого документа нет.</p>
      ) : (
        <ul role="listbox" aria-label="Документы" className="mt-1 max-h-56 overflow-y-auto">
          {visible.map((option) => (
            <li key={option.id}>
              <button
                type="button"
                role="option"
                aria-selected={false}
                onClick={() => onPick(option.id)}
                className="flex min-h-9 w-full items-center rounded-md px-2 text-left text-sm hover:bg-neutral-100"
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
