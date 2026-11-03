import { useNavigate } from '@tanstack/react-router'
import { useDeferredValue, useEffect, useMemo, useRef, useState } from 'react'

import { useDocumentSearch, useDocuments, useSessions } from '@/api/queries'
import type { DocumentInfo, SessionInfo } from '@/api/types'
import { chord } from '@/lib/keys'
import { OPTION_BASE, optionTone, revealOption } from '@/lib/listbox'
import { elideUnderNames } from '@/lib/format'
import { PALETTE_EVENT, groupItems, paletteItems, rankItems } from '@/lib/palette'
import type { PaletteItem } from '@/lib/palette'
import { CORPUS_PAGE_SIZE } from '@/lib/search'
import { setTheme } from '@/lib/theme'

import { CloseButton, Kbd, Spinner } from '@/components/ui'

function optionId(item: PaletteItem): string {
  return `palette-option-${item.id}`
}

const GROUP_ID = (kind: string) => `palette-group-${kind}`

/**
 * The whole palette: a shortcut, a dialog and the navigation it performs.
 *
 * It reads documents and dialogues through the same queries the screens use, so the
 * content is usually already cached and the palette never adds an endpoint of its own.
 * Focus goes back to whatever had it, which is normally the composer: `Esc` must not
 * leave a reader without a cursor.
 */
export function CommandPalette() {
  const [open, setOpen] = useState(false)
  // What the reader has typed into the palette, mirrored out of the dialog so the corpus can
  // be asked for documents the loaded page never held.
  const [query, setQuery] = useState('')
  const restoreRef = useRef<HTMLElement | null>(null)
  const navigate = useNavigate()

  useEffect(() => {
    function remember() {
      restoreRef.current =
        document.activeElement instanceof HTMLElement ? document.activeElement : null
    }
    function onKeyDown(event: KeyboardEvent) {
      if (!(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== 'k') return
      // A browser may bind `Ctrl+K` to a search bar; a link-building shortcut belongs to
      // the page, and the hint under the list documents the choice.
      event.preventDefault()
      remember()
      setOpen((prev) => !prev)
    }
    function onRequest() {
      remember()
      setOpen(true)
    }
    window.addEventListener('keydown', onKeyDown)
    window.addEventListener(PALETTE_EVENT, onRequest)
    return () => {
      window.removeEventListener('keydown', onKeyDown)
      window.removeEventListener(PALETTE_EVENT, onRequest)
    }
  }, [])

  function close() {
    setOpen(false)
    // A palette remembers nothing: the next opening starts on the whole corpus, not on the
    // query that was left in it.
    setQuery('')
    const previous = restoreRef.current
    restoreRef.current = null
    if (previous?.isConnected) previous.focus()
  }

  function pick(item: PaletteItem) {
    close()
    const target = item.target
    if ('run' in target) {
      // A command, not a destination: it changes the room and leaves the reader where they
      // were, which is the whole reason it can sit in a palette about navigation.
      setTheme(target.value)
      return
    }
    switch (target.to) {
      case '/':
        void navigate({ to: '/' })
        break
      case '/search':
        void navigate({ to: '/search' })
        break
      case '/corpus':
        void navigate({ to: '/corpus', search: { limit: CORPUS_PAGE_SIZE } })
        break
      case '/queue':
        void navigate({ to: '/queue' })
        break
      case '/corpus/$documentId':
        void navigate({
          to: '/corpus/$documentId',
          params: { documentId: target.documentId },
        })
        break
      case '/chat/$sessionId':
        void navigate({
          to: '/chat/$sessionId',
          params: { sessionId: target.sessionId },
        })
        break
    }
  }

  const documents = useDocuments(undefined, 200, open)
  // The palette is a way into the corpus, and the corpus is bigger than one page: a typed
  // query asks the index, exactly as the picker does. The page stays in the list so the
  // common case answers before the network does.
  const needle = useDeferredValue(query.trim())
  const search = useDocumentSearch(needle, undefined, open)
  // Dialogues are searched by the server too, for the same reason: the palette holds one
  // page, the history does not.
  const sessions = useSessions(20, { enabled: open, q: needle })
  const found = useMemo(() => {
    const page = documents.data?.documents ?? []
    if (!needle) return page
    const known = new Set(page.map((doc) => doc.document_id))
    return [...page, ...(search.data?.documents ?? []).filter((doc) => !known.has(doc.document_id))]
  }, [documents.data, needle, search.data])

  if (!open) return null
  return (
    <PaletteDialog
      documents={found}
      sessions={sessions.data?.pages.flatMap((page) => page.sessions) ?? []}
      loading={documents.isPending || sessions.isPending}
      onQuery={setQuery}
      onPick={pick}
      onClose={close}
    />
  )
}

type DialogProps = {
  documents: readonly DocumentInfo[]
  sessions: readonly SessionInfo[]
  loading: boolean
  /** What was typed, so the caller can ask the index for documents this page never held. */
  onQuery?: (query: string) => void
  onPick: (item: PaletteItem) => void
  onClose: () => void
}

/**
 * Presentational half: a filter over the data it is handed, and the keyboard that picks
 * from it. No router and no fetching, which is what makes the order and the keys testable.
 */
export function PaletteDialog({
  documents,
  sessions,
  loading,
  onQuery,
  onPick,
  onClose,
}: DialogProps) {
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)
  const dialogRef = useRef<HTMLDivElement>(null)

  const ranked = useMemo(
    () => rankItems(query, paletteItems({ documents, sessions })),
    [query, documents, sessions],
  )
  // Two documents can share a name and be told apart only by their file. The part those
  // files share answers nothing, and the palette has one line for it (`elideUnderNames`).
  const subtitles = useMemo(
    () =>
      elideUnderNames(
        ranked
          .filter((item) => item.kind === 'document' && item.subtitle)
          .map((item) => ({ id: item.id, name: item.title, label: item.subtitle ?? '' })),
      ),
    [ranked],
  )
  const groups = useMemo(() => groupItems(ranked), [ranked])
  // The keyboard walks the list in the order the eye sees it, which is grouped: a document
  // never sits between two actions just because it ranked higher.
  const matches = useMemo(() => groups.flatMap((group) => group.items), [groups])
  const activeItem = matches[Math.min(active, Math.max(matches.length - 1, 0))]

  useEffect(() => {
    if (!activeItem) return
    revealOption(optionId(activeItem))
  }, [activeItem])

  /** Tab stays inside the dialog: a modal that lets focus wander behind it is a trap. */
  function trapTab(event: React.KeyboardEvent<HTMLDivElement>) {
    if (event.key !== 'Tab') return
    const nodes = dialogRef.current?.querySelectorAll<HTMLElement>(
      'button:not([disabled]), input:not([disabled]), [href], [tabindex]:not([tabindex="-1"])',
    )
    if (!nodes || nodes.length === 0) return
    const first = nodes[0]
    const last = nodes[nodes.length - 1]
    if (!first || !last) return
    if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault()
      first.focus()
    } else if (event.shiftKey && document.activeElement === first) {
      event.preventDefault()
      last.focus()
    }
  }

  function onKeyDown(event: React.KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      setActive((index) => Math.min(index + 1, matches.length - 1))
      return
    }
    if (event.key === 'ArrowUp') {
      event.preventDefault()
      setActive((index) => Math.max(index - 1, 0))
      return
    }
    if (event.key === 'Enter') {
      event.preventDefault()
      if (activeItem) onPick(activeItem)
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-ink/25 px-4 pt-[10vh]"
      onMouseDown={onClose}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label="Быстрый переход"
        className="w-full max-w-lg overflow-hidden rounded-panel border border-rule-strong bg-sheet shadow-pop"
        onMouseDown={(event) => event.stopPropagation()}
        onKeyDown={(event) => {
          if (event.key === 'Escape') {
            event.preventDefault()
            onClose()
            return
          }
          trapTab(event)
        }}
      >
        <div className="flex items-center justify-between gap-2 px-4 pt-2.5">
          <p className="flex items-center gap-2 text-small font-medium text-ink">
            Быстрый переход
            <span className="hidden items-center gap-1 text-caption font-normal text-ink-faint sm:flex">
              <Kbd>{chord('K')}</Kbd>
            </span>
          </p>
          <CloseButton label="Закрыть быстрый переход" onClick={onClose} />
        </div>
        {/* A field, not a headline: the border and the icon say "type here". */}
        <label className="block border-b border-rule px-4 py-2.5">
          <span className="sr-only">Найти документ, диалог или действие</span>
          <span className="flex items-center gap-2 rounded-control border border-rule-strong bg-paper px-3 transition-colors focus-within:border-ink">
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              aria-hidden="true"
              className="size-4 shrink-0 text-ink-faint"
            >
              <circle cx="10.5" cy="10.5" r="6" />
              <path d="m15 15 4.5 4.5" strokeLinecap="round" />
            </svg>
            <input
              autoFocus
              role="combobox"
              aria-expanded="true"
              aria-controls="palette-list"
              aria-activedescendant={activeItem ? optionId(activeItem) : undefined}
              aria-autocomplete="list"
              value={query}
              onChange={(event) => {
                setQuery(event.target.value)
                setActive(0)
                onQuery?.(event.target.value)
              }}
              onKeyDown={onKeyDown}
              placeholder="Документ, диалог или действие"
              className="min-h-10 w-full border-0 bg-transparent text-body text-ink outline-none placeholder:text-ink-faint"
            />
          </span>
        </label>

        {loading ? (
          <div className="px-4 py-6">
            <Spinner label="Загружаю…" />
          </div>
        ) : null}

        <div
          id="palette-list"
          role="listbox"
          aria-label="Результаты"
          className="max-h-[60vh] overflow-y-auto py-1"
        >
          {!loading && groups.length === 0 ? (
            <p className="px-4 py-6 text-small text-ink-faint">Ничего не нашлось.</p>
          ) : null}
          {groups.map((group) => (
            <div key={group.kind} role="group" aria-labelledby={GROUP_ID(group.kind)}>
              <p id={GROUP_ID(group.kind)} className="rule-label px-4 pb-1 pt-2.5">
                {group.label}
              </p>
              {group.items.map((item) => {
                const selected = item.id === activeItem?.id
                return (
                  <div
                    key={item.id}
                    id={optionId(item)}
                    role="option"
                    aria-selected={selected}
                    className={`${OPTION_BASE} ${optionTone(selected)} min-h-11 cursor-pointer px-4 py-2 text-small`}
                    // `mouseenter` also fires when the palette opens under a still pointer,
                    // which hands the cursor to a row nobody pointed at and lets Enter take
                    // it. Only real movement moves the cursor, as in the document picker.
                    onMouseMove={() => {
                      const index = matches.indexOf(item)
                      if (index !== active) setActive(index)
                    }}
                    onMouseDown={(event) => {
                      // Keep the caret in the input until the route changes.
                      event.preventDefault()
                      onPick(item)
                    }}
                  >
                    <span className="min-w-0 flex-1 truncate">{item.title}</span>
                    {item.subtitle ? (
                      <span className="numeric max-w-40 shrink-0 truncate font-mono text-caption text-ink-faint">
                        {subtitles.get(item.id) ?? item.subtitle}
                      </span>
                    ) : null}
                  </div>
                )
              })}
            </div>
          ))}
        </div>

        <p className="flex flex-wrap items-center gap-1 border-t border-rule px-4 py-2 text-caption text-ink-faint">
          <Kbd>↑</Kbd>
          <Kbd>↓</Kbd> выбрать · <Kbd>Enter</Kbd> открыть · <Kbd>Esc</Kbd> закрыть
        </p>
      </div>
    </div>
  )
}
