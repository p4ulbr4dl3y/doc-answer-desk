import { useMemo, useState } from 'react'

import { useDeleteDocument, useIngest, useScanSources, useSources } from '@/api/queries'
import type { ScanReport, SourceChange, SourceInfo } from '@/api/types'
import { formatWhen, plural, sourceLabel } from '@/lib/format'
import { sourceNames } from '@/lib/sources'

import { ConfirmInline } from './ConfirmInline'
import { SourcePicker } from './SourcePicker'
import type { RowState, SourceRow } from './SourcePicker'
import { Badge, Button, ErrorNotice } from './ui'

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
/**
 * One row per address, refined by a scan when there is one.
 *
 * Without a scan the row knows only what the list knows: whether the index answers for that
 * uri. A scan adds byte-level truth - "changed" needs a hash of the file, so it can only
 * come from one. The two never contradict each other: they answer the same question with
 * different evidence, and the state is always one value per row.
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

const NOTHING_HELD: readonly string[] = []

export function SourceLine({
  onAccepted,
  onPick,
  held = NOTHING_HELD,
  emphasis = true,
}: {
  onAccepted: (jobId: string) => void
  /**
   * Hands chosen files to the page's "to be added" list. Choosing is not starting: there
   * they can be named or taken back, and they leave with the files from the computer on
   * one button (ADR-0090). "Add all" stays the one-click way for a folder that needs no
   * names.
   */
  onPick: (rows: readonly SourceRow[]) => void
  /**
   * Addresses already waiting in that list. The line stops offering them: a file counted
   * in two places would be read twice by whichever button was pressed second.
   */
  held?: readonly string[]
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
  const working = rows.filter(
    (row) => (row.state === 'new' || row.state === 'changed') && !held.includes(row.uri),
  )
  const waiting = rows.filter((row) => held.includes(row.uri)).length
  const changed = working.filter((row) => row.state === 'changed').length
  const indexed = rows.some((row) => row.state === 'indexed')
  const missing = scan.data?.missing ?? []

  const defaults = working.map((row) => row.uri)
  // In the list everything that needs work is ticked until the operator unticks it: the
  // choice is stored as an exception, so files a later scan finds are not silently left out.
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
      const accepted = await ingest.mutateAsync({ sources: [...uris] })
      onAccepted(accepted.job_id)
    } catch {
      // Rendered below; the offer stays so it can be retried.
    }
  }

  function pick(uris: readonly string[]) {
    onPick(working.filter((row) => uris.includes(row.uri)))
    setSkipped([])
    setPicking(false)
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
  // The line reports only what is still its own to offer; with every file handed to the
  // list above it has nothing to say that the list does not already show.
  const handedOver =
    waiting > 0 && working.length === 0 && missing.length === 0 && !scan.data && !indexed
  if (handedOver && !sources.isError && !scan.isError && !ingest.isError) return null

  const scope =
    working.length > 0
      ? `В папке ${filesLabel(working.length)} к добавлению`
      : missing.length > 0
        ? `В папке ${filesLabel(missing.length)} нет`
        : waiting > 0
          ? 'Остальные файлы из папки уже добавлены'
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
            <span className="numeric font-mono text-caption text-ink-faint">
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
              className="min-h-11 rounded-control px-2 text-caption text-ink-faint underline-offset-4 transition-colors enabled:can-hover:text-ink enabled:can-hover:underline enabled:can-hover:decoration-marker focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink disabled:opacity-50 md:min-h-8"
            >
              {scan.isPending ? 'Ищу изменения…' : 'Найти изменения'}
            </button>
          ) : null}
          {working.length > 0 ? (
            <>
              {/* The way to a name: many files open the list to choose from, one file has
                  nothing to choose and goes straight to the rows above. */}
              {working.length > 1 ? (
                <Button variant="secondary" size="sm" onClick={() => setPicking(true)}>
                  Выбрать…
                </Button>
              ) : (
                <Button variant="secondary" size="sm" onClick={() => pick(defaults)}>
                  Назвать…
                </Button>
              )}
              <Button
                variant={emphasis ? 'primary' : 'secondary'}
                onClick={() => void index(defaults)}
                disabled={ingest.isPending}
              >
                {ingest.isPending
                  ? 'Отправляю…'
                  : working.length > 1
                    ? 'Добавить все'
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
        <div className="mb-3 space-y-2 rounded-control border border-rust/30 bg-rust-soft px-4 py-3">
          <p className="text-caption text-rust">
            Эти документы уже добавлены, но в папке их больше нет:{' '}
            {sourceNames(missing.map((change) => change.uri)).join(', ')}. Удаление без возврата.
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
            <Button variant="quietDanger" size="sm" onClick={() => setConfirmRemove(true)}>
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
          onAccept={() => pick(selected)}
        />
      ) : null}
    </div>
  )
}
