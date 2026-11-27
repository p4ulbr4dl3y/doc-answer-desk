import { useEffect, useMemo, useRef, useState } from 'react'

import { useMoreBelow } from '@/hooks/useMoreBelow'
import { sourceAddresses } from '@/lib/sources'
import { PanelHead, SearchField } from './panel'
import { Sheet } from './Sheet'
import { Badge, Button, Checkbox } from './ui'

export type RowState = 'new' | 'changed' | 'indexed' | 'same'

export type SourceRow = {
  uri: string
  /** The document's own title when the index has one, else the file name. */
  label: string
  documentId: string
  state: RowState
}

const STATE_LABEL: Record<RowState, string> = {
  new: 'новый',
  changed: 'изменился',
  indexed: 'добавлен',
  same: 'без изменений',
}

/**
 * The list, when the choice is unusual.
 *
 * It is a surface with its own scroller and its own search rather than a page-length
 * column: the reader who opened it is looking for a specific file in ninety-seven, and the
 * reader who did not open it is not looking at it at all.
 *
 * It chooses and starts nothing: the ticked files go to the page's own "to be added" list,
 * beside files from the computer, where each can be named or taken back before one button
 * sends them all (ADR-0090). So its button says where the files go, not that they went.
 */
export function SourcePicker({
  rows,
  selected,
  onToggle,
  onAll,
  onDismiss,
  onAccept,
}: {
  rows: readonly SourceRow[]
  selected: readonly string[]
  onToggle: (uri: string) => void
  onAll: (all: boolean) => void
  onDismiss: () => void
  onAccept: () => void
}) {
  const [query, setQuery] = useState('')
  const searchRef = useRef<HTMLInputElement | null>(null)
  const listRef = useRef<HTMLUListElement | null>(null)

  useEffect(() => {
    searchRef.current?.focus()
  }, [])

  const needle = query.trim().toLowerCase()
  const shown = useMemo(
    () =>
      needle
        ? rows.filter(
            (row) =>
              row.label.toLowerCase().includes(needle) || row.uri.toLowerCase().includes(needle),
          )
        : rows,
    [rows, needle],
  )
  // The address goes under a name only when the name is not enough: two rows called
  // `note.txt` are one choice until the folder each came from is printed.
  const addressOf = useMemo(() => sourceAddresses(rows, shown), [rows, shown])
  const allShownChosen = shown.every((row) => selected.includes(row.uri))
  const more = useMoreBelow(listRef, `${shown.length}:${query}`)

  return (
    <Sheet label="Файлы в папке" place="over" onDismiss={onDismiss}>
      <PanelHead
        title="Файлы в папке"
        hint={`выбрано ${selected.length} из ${rows.length}`}
        closeLabel="Закрыть список файлов"
        onClose={onDismiss}
      />
      <SearchField
        inputRef={searchRef}
        type="search"
        label="Поиск по файлам в папке"
        placeholder="Имя файла"
        value={query}
        onChange={setQuery}
      />

      <div className="flex min-h-0 flex-1 flex-col gap-3 px-4 pb-4 pt-3">
        {/* A cut edge says it was cut: the last row of a ninety-seven-file list is not a
            boundary, and a scroll box that hides a row without saying so hides a choice. */}
        <ul
          ref={listRef}
          // No top or bottom rule on the scroller itself: the search band drew the top edge
          // and the footer row below draws the bottom edge, so `.scroll-shade` never fades
          // out a hairline.
          className={`min-h-0 flex-1 divide-y divide-rule overflow-y-auto py-1 ${
            more ? 'scroll-shade' : ''
          }`}
        >
          {shown.map((row) => {
            const chosen = selected.includes(row.uri)
            const address = addressOf.get(row.uri)
            return (
              <li key={row.uri}>
                <label className="flex min-h-11 cursor-pointer items-start gap-3 rounded-control px-2.5 py-1.5 transition-colors can-hover:bg-marker-soft/60 can-hover:text-ink has-[:focus-visible]:bg-marker-soft/60 md:min-h-9">
                  <Checkbox
                    checked={chosen}
                    onChange={() => onToggle(row.uri)}
                    aria-label={[row.label, address, STATE_LABEL[row.state]]
                      .filter(Boolean)
                      .join(', ')}
                  />
                  <span className="min-w-0 flex-1">
                    <span
                      className="block break-words font-mono text-small text-ink"
                      title={row.uri}
                    >
                      {row.label}
                    </span>
                    {address ? (
                      <span className="numeric mt-0.5 block break-all font-mono text-caption text-ink-faint">
                        {address}
                      </span>
                    ) : null}
                    {row.state === 'changed' ? <Badge tone="blue">изменился</Badge> : null}
                  </span>
                </label>
              </li>
            )
          })}
          {shown.length === 0 ? (
            <li className="px-1 py-3 text-small text-ink-faint">Ничего не нашлось.</li>
          ) : null}
        </ul>

        <div className="flex shrink-0 flex-wrap items-center gap-2 border-t border-rule pt-3">
          <Button onClick={onAccept} disabled={selected.length === 0}>
            {`К загрузке (${selected.length})`}
          </Button>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => onAll(!allShownChosen)}
            disabled={shown.length === 0}
          >
            {allShownChosen ? 'Снять выбор' : 'Выбрать все'}
          </Button>
        </div>
      </div>
    </Sheet>
  )
}
