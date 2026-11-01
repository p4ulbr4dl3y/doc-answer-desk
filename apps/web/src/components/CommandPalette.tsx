import { useNavigate } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState } from 'react'

import { useDocuments, useSessions } from '@/api/queries'
import type { DocumentInfo, SessionInfo } from '@/api/types'
import { Spinner } from '@/components/ui'
import { PALETTE_EVENT, groupItems, paletteItems, rankItems } from '@/lib/palette'
import type { PaletteItem } from '@/lib/palette'
import { CORPUS_PAGE_SIZE } from '@/lib/search'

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
    const previous = restoreRef.current
    restoreRef.current = null
    if (previous?.isConnected) previous.focus()
  }

  function pick(item: PaletteItem) {
    close()
    const target = item.target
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
  const sessions = useSessions(20, open)

  if (!open) return null
  return (
    <PaletteDialog
      documents={documents.data?.documents ?? []}
      sessions={sessions.data?.pages.flatMap((page) => page.sessions) ?? []}
      loading={documents.isPending || sessions.isPending}
      onPick={pick}
      onClose={close}
    />
  )
}

type DialogProps = {
  documents: readonly DocumentInfo[]
  sessions: readonly SessionInfo[]
  loading: boolean
  onPick: (item: PaletteItem) => void
  onClose: () => void
}

/**
 * Presentational half: a filter over the data it is handed, and the keyboard that picks
 * from it. No router and no fetching, which is what makes the order and the keys testable.
 */
export function PaletteDialog({ documents, sessions, loading, onPick, onClose }: DialogProps) {
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)

  const ranked = useMemo(
    () => rankItems(query, paletteItems({ documents, sessions })),
    [query, documents, sessions],
  )
  const groups = useMemo(() => groupItems(ranked), [ranked])
  // The keyboard walks the list in the order the eye sees it, which is grouped: a document
  // never sits between two actions just because it ranked higher.
  const matches = useMemo(() => groups.flatMap((group) => group.items), [groups])
  const activeItem = matches[Math.min(active, Math.max(matches.length - 1, 0))]

  useEffect(() => {
    if (!activeItem) return
    document.getElementById(optionId(activeItem))?.scrollIntoView({ block: 'nearest' })
  }, [activeItem])

  function onKeyDown(event: React.KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'Escape') {
      event.preventDefault()
      onClose()
      return
    }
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
        role="dialog"
        aria-modal="true"
        aria-label="Быстрый переход"
        className="w-full max-w-lg overflow-hidden rounded-panel border border-rule-strong bg-sheet shadow-pop"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <label className="block border-b border-rule">
          <span className="sr-only">Найти документ, диалог или действие</span>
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
            }}
            onKeyDown={onKeyDown}
            placeholder="Документ, диалог или действие"
            className="min-h-12 w-full border-0 bg-transparent px-4 font-serif text-[16px] text-ink outline-none placeholder:text-ink-faint"
          />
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
            <p className="px-4 py-6 text-[13px] text-ink-faint">Ничего не нашлось.</p>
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
                    className={`flex min-h-11 cursor-pointer items-center gap-3 border-l border-transparent px-4 py-2 text-[13.5px] transition-colors ${
                      selected
                        ? 'border-ink bg-marker-soft/60 text-ink'
                        : 'text-ink-soft hover:text-ink'
                    }`}
                    onMouseEnter={() => setActive(matches.indexOf(item))}
                    onMouseDown={(event) => {
                      // Keep the caret in the input until the route changes.
                      event.preventDefault()
                      onPick(item)
                    }}
                  >
                    <span className="min-w-0 flex-1 truncate">{item.title}</span>
                    {item.subtitle ? (
                      <span className="numeric max-w-40 shrink-0 truncate font-mono text-[11px] text-ink-faint">
                        {item.subtitle}
                      </span>
                    ) : null}
                  </div>
                )
              })}
            </div>
          ))}
        </div>

        <p className="flex flex-wrap items-center gap-1 border-t border-rule px-4 py-2 text-[11px] text-ink-faint">
          <kbd className="rounded-[2px] border border-rule px-1 font-mono">↑</kbd>{' '}
          <kbd className="rounded-[2px] border border-rule px-1 font-mono">↓</kbd> выбрать ·{' '}
          <kbd className="rounded-[2px] border border-rule px-1 font-mono">Enter</kbd> открыть ·{' '}
          <kbd className="rounded-[2px] border border-rule px-1 font-mono">Esc</kbd> закрыть ·{' '}
          <kbd className="rounded-[2px] border border-rule px-1 font-mono">Ctrl</kbd>+
          <kbd className="rounded-[2px] border border-rule px-1 font-mono">K</kbd> в любом месте
        </p>
      </div>
    </div>
  )
}
