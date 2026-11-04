import { useEffect, useMemo, useRef, useState } from 'react'

import { useDeleteDocument, useIngest, useScanSources, useSources } from '@/api/queries'
import type { ScanReport, SourceChange, SourceInfo } from '@/api/types'
import { formatWhen, plural, sourceLabel } from '@/lib/format'

import { useMoreBelow } from '@/hooks/useMoreBelow'
import { Kbd, PanelHead, SearchField } from './panel'
import { Sheet } from './Sheet'
import { ConfirmInline } from './ConfirmInline'
import { Badge, Button, Checkbox, ErrorNotice } from './ui'

type RowState = 'new' | 'changed' | 'indexed' | 'same'

type SourceRow = {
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
 * One row per address, refined by a scan when there is one.
 *
 * Without a scan the row knows only what the list knows: whether the index answers for
 * that uri. A scan adds byte-level truth - "changed" needs a hash of the file, so it can
 * only come from one. The two never contradict each other: they answer the same question
 * with different evidence, and the state is always one value per row.
 */
function rowState(change: SourceChange | undefined, indexed: boolean): RowState {
  if (change === undefined) return indexed ? 'indexed' : 'new'
  switch (change.state) {
    case 'added':
      // A scan describes a moment: if the address has a document now, a job indexed it
      // after that moment, and offering the same file again would only repeat the OCR.
      return indexed ? 'indexed' : 'new'
    case 'changed':
      return 'changed'
    case 'unchanged':
      return 'same'
    case 'missing':
      return 'indexed'
  }
}

function rowsOf(sources: readonly SourceInfo[], scan: ScanReport | undefined): SourceRow[] {
  const changes = new Map<string, SourceChange>()
  for (const change of [
    ...(scan?.added ?? []),
    ...(scan?.changed ?? []),
    ...(scan?.unchanged ?? []),
  ]) {
    changes.set(change.uri, change)
  }
  return sources.map((source) => {
    const change = changes.get(source.uri)
    return {
      uri: source.uri,
      label: sourceLabel(source),
      documentId: source.document_id || change?.document_id || '',
      state: rowState(change, source.document_id !== ''),
    }
  })
}

/** "97 файлов" — the folder's whole offer in the words the reader counts in. */
function filesLabel(count: number): string {
  return `${count} ${plural(count, 'файл', 'файла', 'файлов')}`
}

/**
 * The folder is a line, not a wall.
 *
 * Ninety-seven identical checkboxes, all of them already ticked, were a decision the
 * reader was not making: the default is the whole folder, and the wall only restated that
 * default while pushing the queue off the screen. The line says how much is waiting and
 * offers the one move that follows; the list itself opens when the choice is unusual, and
 * then it is a surface with a scroller instead of four thousand pixels of the page.
 */
export function SourceLine({
  onAccepted,
  emphasis = true,
}: {
  onAccepted: (jobId: string) => void
  /**
   * Whether adding the folder is the screen's one filled control. It is not while the
   * reader is holding files of their own: two filled buttons ask which of them is the
   * action, and the answer is always the one they just chose.
   */
  emphasis?: boolean
}) {
  const sources = useSources()
  const scan = useScanSources()
  const ingest = useIngest()
  const remove = useDeleteDocument()

  const [picking, setPicking] = useState(false)
  const [skipped, setSkipped] = useState<string[]>([])
  const [confirmRemove, setConfirmRemove] = useState(false)

  const rows = useMemo(
    () => rowsOf(sources.data?.sources ?? [], scan.data),
    [sources.data, scan.data],
  )
  const working = rows.filter((row) => row.state === 'new' || row.state === 'changed')
  const changed = working.filter((row) => row.state === 'changed').length
  const indexed = rows.some((row) => row.state === 'indexed')
  const missing = scan.data?.missing ?? []

  const defaults = working.map((row) => row.uri)
  // Everything that needs work is selected until the operator unticks it: the choice is
  // stored as an exception, so files a later scan finds are not silently left out.
  const selected = defaults.filter((uri) => !skipped.includes(uri))

  function toggle(uri: string) {
    setSkipped((current) =>
      current.includes(uri) ? current.filter((value) => value !== uri) : [...current, uri],
    )
  }

  async function runScan() {
    try {
      await scan.mutateAsync()
      setSkipped([])
    } catch {
      // Rendered below; the previous report stays so nothing is silently cleared.
    }
  }

  async function index(uris: readonly string[]) {
    if (uris.length === 0 || ingest.isPending) return
    try {
      const accepted = await ingest.mutateAsync([...uris])
      setSkipped([])
      setPicking(false)
      onAccepted(accepted.job_id)
    } catch {
      // Rendered below; the selection stays so it can be retried.
    }
  }

  async function removeMissing() {
    try {
      for (const change of missing) {
        await remove.mutateAsync(change.document_id)
      }
      setConfirmRemove(false)
      // A deleted document is no longer part of the list either: the scan drops it from
      // "missing", and the line must drop the count it used to stand for.
      await Promise.all([runScan(), sources.refetch()])
    } catch {
      // Rendered below; the list stays so the rest can be retried.
    }
  }

  // A deployment without a connector has no folder to offer, and a folder with nothing new
  // has nothing to say: the line appears when there is either work or a divergence.
  if (!sources.data && !sources.isError) return null
  const empty =
    sources.data !== undefined && rows.length === 0 && missing.length === 0 && !scan.isPending
  if (empty && !scan.isError) return null

  const scope =
    working.length > 0
      ? `В папке ${filesLabel(working.length)} к добавлению`
      : missing.length > 0
        ? `В папке ${filesLabel(missing.length)} нет`
        : scan.data
          ? 'В папке нет изменений'
          : 'Все файлы из папки уже добавлены'

  return (
    // One rule, at the bottom: the page header already drew one twenty pixels above, and
    // two rules around a single line of text read as an empty table.
    <div className="border-b border-rule">
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 py-3">
        <p className="min-w-0 text-small text-ink-soft">
          {scope}
          {changed > 0 ? (
            <>
              {' · '}
              <Badge tone="blue">изменилось: {changed}</Badge>
            </>
          ) : null}
          {/* When the count came from a comparison, when it was made. When it did not, the
              absence of a scan is not a fact worth a sentence: "сверка не запускалась" only
              said that a button beside it had not been pressed. */}
          {scan.data ? (
            <span className="numeric text-caption text-ink-faint">
              {' · сверено '}
              {formatWhen(scan.data.scanned_at)}
            </span>
          ) : null}
        </p>

        <div className="flex flex-wrap items-center gap-2">
          {/* The scan is the expensive, explicit step: it re-reads and re-hashes the folder
              and changes nothing. It is a link, not a button, so it cannot be mistaken for
              the action that does the work — and it is absent while it cannot change the
              answer: with nothing in the index there is nothing to compare against. */}
          {indexed ? (
            <button
              type="button"
              onClick={() => void runScan()}
              disabled={scan.isPending || !sources.data}
              title="Сравнивает папку с добавленными документами. Ничего не добавляет и не меняет."
              className="min-h-11 rounded-control px-2 text-caption text-ink-faint underline-offset-4 transition-colors enabled:can-hover:text-ink enabled:can-hover:underline enabled:can-hover:decoration-marker disabled:opacity-50 md:min-h-8"
            >
              {scan.isPending ? 'Ищу изменения…' : 'Найти изменения'}
            </button>
          ) : null}
          {working.length > 0 ? (
            <>
              {working.length > 1 ? (
                <Button variant="secondary" size="sm" onClick={() => setPicking(true)}>
                  {skipped.length > 0 ? 'Выбрать заново…' : 'Выбрать…'}
                </Button>
              ) : null}
              <Button
                variant={emphasis ? 'primary' : 'secondary'}
                onClick={() => void index(working.length > 1 ? selected : defaults)}
                disabled={ingest.isPending || (working.length > 1 && selected.length === 0)}
              >
                {ingest.isPending
                  ? 'Отправляю…'
                  : working.length > 1
                    ? `Добавить ${selected.length === defaults.length ? 'все' : `(${selected.length})`}`
                    : 'Добавить файл'}
              </Button>
            </>
          ) : null}
        </div>
      </div>

      {sources.isError ? (
        <div className="pb-3">
          <ErrorNotice
            error={sources.error}
            title="Список не загрузился"
            onRetry={() => void sources.refetch()}
          />
        </div>
      ) : null}

      {scan.isError ? (
        <div className="pb-3">
          <ErrorNotice error={scan.error} title="Сверка не удалась" />
        </div>
      ) : null}

      {ingest.isError ? (
        <div className="pb-3">
          <ErrorNotice error={ingest.error} title="Не удалось начать обработку" />
        </div>
      ) : null}

      {missing.length > 0 ? (
        <div className="mb-3 space-y-2 border border-rust/25 bg-rust-soft px-3 py-2">
          <p className="text-caption text-rust">
            Эти документы уже добавлены, но в папке их больше нет:{' '}
            {missing.map((change) => change.uri.split('/').pop() ?? change.uri).join(', ')}.
            Удаление без возврата.
          </p>
          {confirmRemove ? (
            <ConfirmInline
              actionLabel={`Удалить отсутствующие (${missing.length})`}
              busyLabel="Удаляю…"
              busy={remove.isPending}
              onCancel={() => setConfirmRemove(false)}
              onConfirm={() => void removeMissing()}
            />
          ) : (
            <Button variant="secondary" size="sm" onClick={() => setConfirmRemove(true)}>
              Удалить отсутствующие ({missing.length})
            </Button>
          )}
          {remove.isError ? (
            <ErrorNotice error={remove.error} title="Документ не удалился" />
          ) : null}
        </div>
      ) : null}

      {picking ? (
        <SourcePicker
          rows={working}
          selected={selected}
          onToggle={toggle}
          onAll={(all) => setSkipped(all ? [] : defaults)}
          onDismiss={() => setPicking(false)}
          onAccept={() => void index(selected)}
          pending={ingest.isPending}
        />
      ) : null}
    </div>
  )
}

/**
 * The list, when the choice is unusual.
 *
 * It is a surface with its own scroller and its own search rather than a page-length
 * column: the reader who opened it is looking for a specific file in ninety-seven, and
 * the reader who did not open it is not looking at it at all.
 */
function SourcePicker({
  rows,
  selected,
  onToggle,
  onAll,
  onDismiss,
  onAccept,
  pending,
}: {
  rows: readonly SourceRow[]
  selected: readonly string[]
  onToggle: (uri: string) => void
  onAll: (all: boolean) => void
  onDismiss: () => void
  onAccept: () => void
  pending: boolean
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

      <div className="flex flex-col gap-3 px-4 pb-4 pt-3">
        {/* A cut edge says it was cut: the last row of a ninety-seven-file list is not a
            boundary, and a scroll box that hides a row without saying so hides a choice. */}
        <ul
          ref={listRef}
          // No top rule of its own: the search band above already drew the edge the list
          // begins at, and two lines a pixel apart read as a seam.
          className={`max-h-[min(45dvh,24rem)] divide-y divide-rule overflow-y-auto border-b border-rule py-1 ${
            more ? 'scroll-shade' : ''
          }`}
        >
          {shown.map((row) => {
            const chosen = selected.includes(row.uri)
            return (
              <li key={row.uri}>
                <label className="flex min-h-11 cursor-pointer items-start gap-3 px-1 py-2.5 md:min-h-9">
                  <Checkbox
                    checked={chosen}
                    onChange={() => onToggle(row.uri)}
                    aria-label={`${row.label}, ${STATE_LABEL[row.state]}`}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="block break-words text-small text-ink" title={row.uri}>
                      {row.label}
                    </span>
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

        <div className="flex flex-wrap items-center gap-2">
          <Button onClick={onAccept} disabled={pending || selected.length === 0}>
            {pending ? 'Отправляю…' : `Добавить (${selected.length})`}
          </Button>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => onAll(!allShownChosen)}
            disabled={shown.length === 0}
          >
            {allShownChosen ? 'Снять выбор' : 'Выбрать все'}
          </Button>
          {/* The same voice as the quick switcher's foot: what the keys do, quietly. */}
          <span className="ml-auto hidden items-center gap-1 text-caption text-ink-faint sm:flex">
            <Kbd>Esc</Kbd> закрыть
          </span>
        </div>
      </div>
    </Sheet>
  )
}
