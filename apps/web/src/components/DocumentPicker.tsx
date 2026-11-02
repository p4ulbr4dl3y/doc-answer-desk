import { useEffect, useId, useMemo, useState } from 'react'
import type { KeyboardEvent } from 'react'

import { collidingNames } from '@/lib/format'
import { OPTION_BASE, nextIndex, optionTone, revealOption } from '@/lib/listbox'
import { matchesQuery, rankBy } from '@/lib/rank'

export type DocumentOption = {
  id: string
  name: string
  /**
   * The file the document came from. Printed when two documents share a name — the corpus
   * can hold six rows called "ПРИКАЗЫВАЮ:", and there the file is the only thing that tells
   * one from another — and when the file is the line the query found, because a row that
   * matches a name it does not show reads as a mistake.
   */
  meta?: string
}

/**
 * How many rows are worth painting. This is a rendering guard, not a search policy: the
 * screens that open the picker hand it one corpus page (`CORPUS_PAGE_SIZE`), so a normal
 * corpus never reaches it and nothing is hidden. Above it the query, not the scroll, is the
 * way through, and the row count says so out loud.
 */
const LIMIT = 200

/**
 * The picker filters the corpus the chat already loaded. It is a list of names, not
 * ids: a person chooses a document they recognise, and the id stays in the link.
 *
 * Nothing is active when the panel opens, and Enter takes the first match only once a
 * query has narrowed the list — so typing three letters and pressing Enter stays one
 * gesture, while opening the picker to look around cannot attach a document.
 */
export function DocumentPicker({
  options,
  attached = [],
  onPick,
  onClose,
  className = '',
}: {
  /** The documents still on offer: the ones already in the question are not here. */
  options: readonly DocumentOption[]
  /** What is already in the question, so an absent name can say why it is absent. */
  attached?: readonly DocumentOption[]
  onPick: (id: string) => void
  onClose: () => void
  /** The frame: the caller decides whether this is a sheet, a popover or part of a card. */
  className?: string
}) {
  const id = useId()
  const [needle, setNeedle] = useState('')
  const [active, setActive] = useState(-1)

  const query = needle.trim().toLocaleLowerCase('ru')
  // The same ranking the command palette uses: a prefix beats a word prefix beats a
  // substring, so the row Enter would take is the row the eye expects.
  const matches = useMemo(
    () => rankBy(query, options, (option) => [option.name, option.meta ?? '']),
    [query, options],
  )
  const visible = matches.slice(0, LIMIT)
  const current = active >= 0 && visible.length > 0 ? Math.min(active, visible.length - 1) : -1

  // Names, not the filtered rows: a query that leaves one of six twins on screen still
  // has to say which of the six it is.
  const colliding = useMemo(() => collidingNames(options.map((option) => option.name)), [options])

  // A row answered by its file name has to show that file name: the query is nowhere in
  // the title, and an unexplained match looks like a bug in the search.
  const explainedByFile = useMemo(() => {
    const ids = new Set<string>()
    if (!query) return ids
    for (const option of matches) {
      if (!option.meta) continue
      if (!matchesQuery(option.name, query) && matchesQuery(option.meta, query)) ids.add(option.id)
    }
    return ids
  }, [matches, query])

  // An attached document is not in the list, so a reader searching for it would read
  // "Такого документа нет" about a document that is in the question right above.
  const alreadyAttached = query
    ? attached.filter(
        (option) => matchesQuery(option.name, query) || matchesQuery(option.meta ?? '', query),
      )
    : attached

  const optionId = (index: number) => `${id}-option-${index}`

  useEffect(() => {
    revealOption(current >= 0 ? optionId(current) : undefined)
    // `optionId` is derived from `id`, which does not change for the life of the panel.
  }, [current, id]) // eslint-disable-line react-hooks/exhaustive-deps

  function keyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      setActive(nextIndex(current, event.key === 'ArrowDown' ? 1 : -1, visible.length))
      return
    }
    if (event.key === 'Enter') {
      // Enter belongs to the picker while it is open, not to the question form.
      event.preventDefault()
      // A query that matched one thing is a choice already made; an untouched list is not.
      const index = current >= 0 ? current : query ? 0 : -1
      const option = index >= 0 ? visible[index] : undefined
      if (option) onPick(option.id)
    }
  }

  function emptyState() {
    // Naming the document beats counting the corpus: "already in the question" is an answer,
    // "everything is attached" is a wall.
    if (alreadyAttached.length > 0) {
      const [first] = alreadyAttached
      return alreadyAttached.length === 1
        ? `«${first?.name}» уже в вопросе.`
        : `Уже в вопросе: ${alreadyAttached.length}.`
    }
    if (options.length === 0 && attached.length > 0) {
      return 'Все документы уже в вопросе.'
    }
    return 'Такого документа нет. Ищите по фрагменту названия или файла.'
  }

  return (
    <div
      role="dialog"
      aria-label="Прикрепить документ"
      // A column, so the field stays where it is while the list below it scrolls. Without
      // this the whole panel grows with the corpus and its top leaves the screen.
      className={`flex min-h-0 flex-col ${className}`}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.preventDefault()
          onClose()
        }
      }}
    >
      <input
        type="search"
        autoFocus
        autoComplete="off"
        spellCheck={false}
        role="combobox"
        aria-expanded="true"
        aria-controls={`${id}-list`}
        aria-activedescendant={current >= 0 ? optionId(current) : undefined}
        aria-autocomplete="list"
        value={needle}
        onChange={(event) => {
          setNeedle(event.target.value)
          setActive(0)
        }}
        onKeyDown={keyDown}
        placeholder="Название или файл"
        aria-label="Название документа или имя файла"
        className="field min-h-11 shrink-0 bg-sheet px-2 md:min-h-9"
      />
      {visible.length === 0 ? (
        <p className="px-1 py-2 text-caption text-ink-faint">{emptyState()}</p>
      ) : (
        <>
          <ul
            id={`${id}-list`}
            role="listbox"
            aria-label="Документы"
            className="mt-1 min-h-0 max-h-56 flex-1 overflow-y-auto md:max-h-none"
          >
            {visible.map((option, index) => {
              // A title reaches the eye twice: two lines in the row, and the whole of it
              // on hover where the row cuts it. A cut name that cannot be read anywhere is
              // a row a reader cannot choose.
              const shown =
                Boolean(option.meta) &&
                option.meta !== option.name &&
                (colliding.has(option.name) || explainedByFile.has(option.id))
              const source = shown ? option.meta : null
              return (
                <li key={option.id}>
                  <button
                    type="button"
                    id={optionId(index)}
                    role="option"
                    aria-selected={index === current}
                    // `mouseenter` also fires when the panel opens under a still pointer
                    // (the composer grows and the row lands where the trigger was), which
                    // put a cursor on a row nobody pointed at and let Enter take it. Only
                    // real movement moves the cursor.
                    onMouseMove={() => {
                      if (index !== current) setActive(index)
                    }}
                    onClick={() => onPick(option.id)}
                    title={option.name}
                    className={`${OPTION_BASE} ${optionTone(index === current)} min-h-11 px-2 py-1 md:min-h-9`}
                  >
                    <span className="min-w-0 flex-1">
                      <span className="block line-clamp-2 text-small text-ink">{option.name}</span>
                      {source ? (
                        <span className="numeric mt-0.5 block truncate font-mono text-caption text-ink-faint">
                          {source}
                        </span>
                      ) : null}
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
          {/* A silent cut says the corpus is smaller than it is. The count is the point of
              the line — it turns "narrow it down" from advice into a requirement — and the
              line exists only when the cut is real. */}
          {matches.length > visible.length ? (
            <p className="mt-1 shrink-0 px-1 text-caption text-ink-faint">
              Первые {visible.length} из {matches.length} — уточните название.
            </p>
          ) : null}
        </>
      )}
    </div>
  )
}
