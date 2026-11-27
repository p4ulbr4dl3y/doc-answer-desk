import { useDeferredValue, useEffect, useId, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'

import { useDocumentSearch } from '@/api/queries'
import { useMoreBelow } from '@/hooks/useMoreBelow'
import { collidingNames, documentOption, elideUnderNames } from '@/lib/format'
import type { DocumentOption } from '@/lib/format'
import { OPTION_BASE, nextIndex, optionTone, revealOption } from '@/lib/listbox'
import { matchesQuery, rankBy } from '@/lib/rank'

export type { DocumentOption }

/**
 * How many rows are worth painting. This is a rendering guard, not a search policy: the
 * screens that open the picker hand it one corpus page (`CORPUS_PAGE_SIZE`), so a normal
 * corpus never reaches it and nothing is hidden. Above it the query, not the scroll, is the
 * way through, and the row count says so out loud.
 */
const LIMIT = 200

/**
 * The picker answers from two places: the corpus page the chat already loaded, which is
 * instant, and the index, which knows the documents that page never held. Typing shows the
 * loaded rows on the same keystroke and lets the index answer behind them — so a large
 * corpus is reachable without a network round trip standing between a letter and a row.
 *
 * It is a list of names, not ids: a person chooses a document they recognise, and the id
 * stays in the link.
 *
 * Nothing is active when the panel opens, and Enter takes the first match only once a
 * query has narrowed the list — so typing three letters and pressing Enter stays one
 * gesture, while opening the picker to look around cannot attach a document.
 */
export function DocumentPicker({
  options,
  attached = [],
  searchable = false,
  onPick,
  onClose,
  className = '',
}: {
  /** The documents still on offer: the ones already in the question are not here. */
  options: readonly DocumentOption[]
  /** What is already in the question, so an absent name can say why it is absent. */
  attached?: readonly DocumentOption[]
  /**
   * Whether a query may ask the index for documents this page does not hold. Off by
   * default: a picker over a list that is already complete owes nobody a request.
   */
  searchable?: boolean
  onPick: (id: string) => void
  onClose: () => void
  /** The frame: the caller decides whether this is a sheet, a popover or part of a card. */
  className?: string
}) {
  const id = useId()
  const [needle, setNeedle] = useState('')
  const [active, setActive] = useState(-1)

  const query = needle.trim().toLocaleLowerCase('ru')
  // The index is asked for what the reader has typed so far, not for every keystroke: the
  // deferred value is the query itself, delayed, so the request follows the typing instead
  // of racing it.
  const asked = useDeferredValue(query)
  const index = useDocumentSearch(asked, undefined, searchable && query.length > 0)
  const answered = useMemo(() => (index.data?.documents ?? []).map(documentOption), [index.data])

  // One pool, one ranking: a row the index returns and a row already loaded are the same
  // document, and printing it twice would offer the same document twice.
  const pool = useMemo(() => {
    if (!query) return options
    const known = new Set(options.map((option) => option.id))
    return [...options, ...answered.filter((option) => !known.has(option.id))]
  }, [answered, options, query])

  // The same ranking the command palette uses: a prefix beats a word prefix beats a
  // substring, so the row Enter would take is the row the eye expects.
  const matches = useMemo(
    () => rankBy(query, pool, (option) => [option.name, option.meta ?? '']),
    [query, pool],
  )
  const visible = matches.slice(0, LIMIT)
  const listRef = useRef<HTMLUListElement>(null)
  // The list is a window on a corpus of hundreds: a cut with no edge on it reads as the
  // whole corpus.
  const listMore = useMoreBelow(listRef, `${visible.length}:${query}`)
  // What the whole corpus holds, not what this page holds. The index counts; the page the
  // screen loaded is only an answer to the same question over part of it.
  const total = Math.max(matches.length, asked === query ? (index.data?.total ?? 0) : 0)
  const current = active >= 0 && visible.length > 0 ? Math.min(active, visible.length - 1) : -1

  // Names, not the filtered rows: a query that leaves one of six twins on screen still
  // has to say which of the six it is.
  const colliding = useMemo(() => collidingNames(pool.map((option) => option.name)), [pool])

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

  // What goes under each name: the file when it is the difference, and — when twins sit side
  // by side — only the part of it that differs. `…` claims the shared part is elsewhere on
  // screen, so it is only printed for rows that share the screen.
  const sourceOf = useMemo(
    () =>
      elideUnderNames(
        visible
          .filter((option) => colliding.has(option.name) || explainedByFile.has(option.id))
          .map((option) => ({
            id: option.id,
            name: option.name,
            label: option.meta && option.meta !== option.name ? option.meta : '',
          }))
          .filter((row) => row.label.length > 0),
      ),
    [colliding, explainedByFile, visible],
  )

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
    if (query && index.isError) {
      return 'Индекс не ответил. Видны только загруженные документы.'
    }
    // Nothing loaded matches yet, and the index is still being asked: saying "нет" now
    // would deny a document that is on its way.
    if (query && (asked !== query || index.isPending || index.isFetching)) {
      return 'Ищем по всему корпусу…'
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
            ref={listRef}
            // The list is a window on a corpus of hundreds: a cut with no edge on it reads as
            // the whole corpus. Inside the composer the window is a fixed height, so the
            // card does not grow with the corpus; a floating panel has the room of its own
            // and takes it (ADR-0111).
            className={`mt-1 min-h-0 max-h-56 flex-1 overflow-y-auto lg:max-h-none ${
              listMore ? 'scroll-shade' : ''
            }`}
          >
            {visible.map((option, index) => {
              // A title reaches the eye twice: two lines in the row, and the whole of it
              // on hover where the row cuts it. A cut name that cannot be read anywhere is
              // a row a reader cannot choose.
              const source = sourceOf.get(option.id) ?? null
              return (
                <li key={option.id}>
                  <button
                    type="button"
                    id={optionId(index)}
                    role="option"
                    tabIndex={-1}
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
                    className={`${OPTION_BASE} ${optionTone(index === current)} min-h-11 px-2.5 py-1.5 md:min-h-9`}
                  >
                    <span className="min-w-0 flex-1">
                      <span className="block line-clamp-2 text-small text-ink" title={option.name}>
                        {option.name}
                      </span>
                      {source ? (
                        <span
                          className="numeric mt-0.5 block truncate font-mono text-caption text-ink-faint"
                          title={source}
                        >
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
              line exists only when something is really missing from the list. */}
          {total > visible.length ? (
            <p className="mt-1 shrink-0 px-1 text-caption text-ink-faint">
              Первые {visible.length} из {total} — уточните название.
            </p>
          ) : null}
        </>
      )}
    </div>
  )
}
