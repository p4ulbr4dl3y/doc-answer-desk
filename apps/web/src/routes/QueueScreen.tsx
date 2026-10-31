import { useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { FormEvent } from 'react'

import {
  can,
  queryKeys,
  useCancelJob,
  useDeleteDocument,
  useIngest,
  useJob,
  useJobs,
  useMe,
  useScanSources,
  useSources,
  useUpload,
} from '@/api/queries'
import type { JobState, JobStatus, ScanReport, SourceChange, SourceInfo } from '@/api/types'
import { Badge, Button, Card, EmptyState, ErrorNotice, Progress, Spinner } from '@/components/ui'
import {
  chunksLabel,
  documentName,
  fileName,
  formatBytes,
  formatDate,
  formatTime,
  jobGoalLabel,
  jobStateLabel,
  plural,
  sourceLabel,
} from '@/lib/format'

function jobTone(state: JobState): 'neutral' | 'amber' | 'green' | 'red' {
  switch (state) {
    case 'queued':
      return 'neutral'
    case 'running':
      return 'amber'
    case 'done':
      return 'green'
    case 'failed':
      return 'red'
    case 'cancelled':
      // Cancelled is a decision, not a failure: it gets no alarm colour.
      return 'neutral'
  }
}

/** A terminal state: the corpus may have changed, and the job will not move again. */
function isSettled(state: JobState | undefined): boolean {
  return state === 'done' || state === 'failed' || state === 'cancelled'
}

/** "ещё около 2 минут" beats a spinner: the reader knows whether to wait. */
function etaLabel(job: JobStatus): string | null {
  if (job.state !== 'running' || !job.started_at || !job.total || job.processed < 2) return null
  const start = new Date(job.started_at).getTime()
  if (Number.isNaN(start)) return null
  const elapsed = (Date.now() - start) / 1000
  if (elapsed <= 0) return null
  const remaining = Math.round((elapsed / job.processed) * (job.total - job.processed))
  if (remaining <= 0) return null
  if (remaining < 60) return `ещё около ${remaining} с`
  return `ещё около ${Math.ceil(remaining / 60)} мин`
}

/**
 * One job: what it is doing, how far it got, and the one way to stop it.
 *
 * The goal comes from `kind` and `targets`, so the title names the work rather than the
 * moment it was created; the timestamp stays in the facts below. Cancelling is offered
 * only while the job can still be cancelled - a finished job has nothing to stop.
 */
function JobCard({
  job,
  onCancel,
  cancelling,
}: {
  job: JobStatus
  onCancel: () => void
  cancelling: boolean
}) {
  const eta = etaLabel(job)
  const running = job.state === 'queued' || job.state === 'running'
  return (
    <Card
      title={jobGoalLabel(job)}
      actions={
        <div className="flex items-center gap-2">
          <Badge tone={jobTone(job.state)}>{jobStateLabel(job.state)}</Badge>
          {running ? (
            <Button variant="secondary" size="sm" onClick={onCancel} disabled={cancelling}>
              {cancelling ? 'Останавливаю…' : 'Остановить'}
            </Button>
          ) : null}
        </div>
      }
    >
      <div className="space-y-3 px-4 py-3">
        <Progress done={job.processed} total={job.total} />
        {job.current ? (
          <p className="truncate font-mono text-xs text-neutral-500" title={job.current}>
            сейчас: {fileName(job.current)}
          </p>
        ) : null}
        {eta ? <p className="text-xs text-neutral-500">{eta}</p> : null}

        <dl className="grid gap-1 text-xs text-neutral-600 sm:grid-cols-2">
          <div>
            <dt className="text-neutral-500">начато</dt>
            <dd>{formatDate(job.started_at) || '—'}</dd>
          </div>
          <div>
            <dt className="text-neutral-500">закончено</dt>
            <dd>{formatDate(job.finished_at) || '—'}</dd>
          </div>
        </dl>

        {job.error ? (
          <p className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
            {job.error}
          </p>
        ) : null}

        {job.documents.length > 0 ? (
          <ul className="divide-y divide-neutral-100 rounded-md border border-neutral-200">
            {job.documents.map((report) => {
              const name = documentName(report)
              return (
                <li
                  key={report.document_id}
                  className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-sm"
                >
                  <Link
                    to="/corpus/$documentId"
                    params={{ documentId: report.document_id }}
                    className="min-w-0 truncate font-medium text-sky-900 underline-offset-2 hover:underline"
                    title={fileName(report.source)}
                  >
                    {name}
                  </Link>
                  <span className="text-xs text-neutral-500">
                    {report.pages} {plural(report.pages, 'страница', 'страницы', 'страниц')} ·{' '}
                    {chunksLabel(report.chunks)}
                  </span>
                </li>
              )
            })}
          </ul>
        ) : null}
      </div>
    </Card>
  )
}

type RowState = 'new' | 'changed' | 'indexed' | 'same'

type SourceRow = {
  uri: string
  /** The document's own title when the index has one, else the file name. */
  label: string
  documentId: string
  state: RowState
  pages: number
  chunks: number
  size: number
}

const STATE_LABEL: Record<RowState, string> = {
  new: 'новый',
  changed: 'изменился',
  indexed: 'в индексе',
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
      pages: source.pages,
      chunks: source.chunks,
      size: source.size,
    }
  })
}

/**
 * The facts under a row: bytes when the connector reported them, pages and chunks when
 * the index holds the document. A waiting row shows only its size - the page count of an
 * older version is not the page count of the file about to be recognized.
 */
function rowMeta(row: SourceRow): string {
  const bytes = formatBytes(row.size)
  if (row.state === 'new' || row.state === 'changed') return bytes
  return [
    row.pages > 0 ? `${row.pages} ${plural(row.pages, 'страница', 'страницы', 'страниц')}` : '',
    row.chunks > 0 ? chunksLabel(row.chunks) : '',
    bytes,
  ]
    .filter(Boolean)
    .join(' · ')
}

function SourceRowItem({
  row,
  checked,
  onToggle,
}: {
  row: SourceRow
  checked?: boolean
  onToggle?: () => void
}) {
  const label = row.documentId ? (
    <Link
      to="/corpus/$documentId"
      params={{ documentId: row.documentId }}
      className="min-w-0 break-words font-medium text-sky-900 underline-offset-2 hover:underline"
      title={row.uri}
    >
      {row.label}
    </Link>
  ) : (
    <span className="min-w-0 break-words font-medium text-neutral-900" title={row.uri}>
      {row.label}
    </span>
  )
  const meta = rowMeta(row)

  return (
    <li className="flex items-start gap-3 px-3 py-2.5 text-sm">
      {onToggle ? (
        <input
          type="checkbox"
          checked={checked}
          onChange={onToggle}
          aria-label={`${row.label}, ${STATE_LABEL[row.state]}`}
          className="mt-0.5 size-5 shrink-0 rounded border-neutral-300"
        />
      ) : null}
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          {label}
          {row.state === 'changed' ? <Badge tone="amber">изменился</Badge> : null}
        </div>
        {row.uri === row.label ? null : (
          <p className="truncate font-mono text-[11px] text-neutral-400" title={row.uri}>
            {row.uri}
          </p>
        )}
        {meta ? <p className="mt-0.5 text-xs text-neutral-500">{meta}</p> : null}
      </div>
    </li>
  )
}

/**
 * What the connector offers, what the index already holds, and the one action that follows.
 *
 * The list is built from addresses, so opening the screen is cheap even for a remote
 * connector. "Проверить изменения" is the expensive, explicit step: it fetches and hashes
 * every file to find changed and vanished ones, and still changes nothing. Deletion is
 * offered only for documents the connector no longer discovers, because only those are
 * known to be gone rather than merely not looked at (ADR-0033).
 */
function SourceCard({
  onAccepted,
  settledJobId,
}: {
  onAccepted: (jobId: string) => void
  settledJobId: string | null
}) {
  const sources = useSources()
  const scan = useScanSources()
  const ingest = useIngest()
  const remove = useDeleteDocument()

  const [skipped, setSkipped] = useState<string[]>([])
  const [confirmRemove, setConfirmRemove] = useState(false)
  const [showIndexed, setShowIndexed] = useState(false)

  const rows = useMemo(
    () => rowsOf(sources.data?.sources ?? [], scan.data),
    [sources.data, scan.data],
  )
  const working = rows.filter((row) => row.state === 'new' || row.state === 'changed')
  const settled = rows.filter((row) => row.state === 'indexed' || row.state === 'same')
  const missing = scan.data?.missing ?? []

  const defaults = working.map((row) => row.uri)
  // Everything that needs work is selected until the operator unticks it: the choice is
  // stored as an exception, so files a later scan finds are not silently left out.
  const selected = defaults.filter((uri) => !skipped.includes(uri))
  const chosen = working.filter((row) => selected.includes(row.uri))
  const count = (state: RowState) => rows.filter((row) => row.state === state).length

  // What the action costs, as far as the data can say it: the connector may not report a
  // size at all, and only the OCR can count pages, so an unknown total is left out.
  const knownBytes = chosen.every((row) => row.size > 0)
    ? chosen.reduce((sum, row) => sum + row.size, 0)
    : 0
  const price = [
    `${chosen.length} ${plural(chosen.length, 'файл', 'файла', 'файлов')}`,
    formatBytes(knownBytes),
  ]
    .filter(Boolean)
    .join(' · ')

  // A finished job moved files from "new" to "indexed"; the old diff is about the old state.
  const resetScan = scan.reset
  const scanResetFor = useRef<string | null>(null)
  useEffect(() => {
    if (!settledJobId || scanResetFor.current === settledJobId) return
    scanResetFor.current = settledJobId
    resetScan()
  }, [settledJobId, resetScan])

  async function runScan() {
    try {
      await scan.mutateAsync()
      setSkipped([])
    } catch {
      // Rendered above; the previous report stays so nothing is silently cleared.
    }
  }

  function toggle(uri: string) {
    setSkipped((current) =>
      current.includes(uri) ? current.filter((value) => value !== uri) : [...current, uri],
    )
  }

  async function indexSelected() {
    if (selected.length === 0 || ingest.isPending) return
    try {
      const accepted = await ingest.mutateAsync(selected)
      setSkipped([])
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
      // "missing", and the list must drop the row it used to stand for.
      await Promise.all([runScan(), sources.refetch()])
    } catch {
      // Rendered below; the list stays so the rest can be retried.
    }
  }

  return (
    <Card
      title="Источник"
      actions={
        <Button
          variant="secondary"
          size="sm"
          onClick={() => void runScan()}
          disabled={scan.isPending || !sources.data}
          title="Скачивает файлы и сравнивает их с индексом. Индекс не меняется."
        >
          {scan.isPending ? 'Проверяю…' : 'Проверить изменения'}
        </Button>
      }
    >
      {sources.isPending ? (
        <div className="px-4 py-6">
          <Spinner label="Загружаю список…" />
        </div>
      ) : null}

      {sources.isError ? (
        <div className="px-4 py-4">
          <ErrorNotice
            error={sources.error}
            title="Список не загрузился"
            onRetry={() => void sources.refetch()}
          />
        </div>
      ) : null}

      {scan.isError ? (
        <div className="px-4 py-4">
          <ErrorNotice error={scan.error} title="Сверка не удалась" />
        </div>
      ) : null}

      {sources.data ? (
        sources.data.sources.length === 0 ? (
          <EmptyState title="Файлов нет">Источник пуст - индексировать нечего.</EmptyState>
        ) : (
          <div className="space-y-3 px-4 py-3 text-sm">
            {count('changed') > 0 || scan.data ? (
              <div className="flex flex-wrap items-center gap-2">
                {count('changed') > 0 ? (
                  <Badge tone="amber">изменилось: {count('changed')}</Badge>
                ) : null}
                {scan.data ? (
                  <span className="text-xs text-neutral-500">
                    сверено {formatDate(scan.data.scanned_at)}
                  </span>
                ) : null}
              </div>
            ) : null}

            {working.length > 0 ? (
              <ul className="divide-y divide-neutral-100 rounded-md border border-neutral-200">
                {working.map((row) => (
                  <SourceRowItem
                    key={row.uri}
                    row={row}
                    checked={selected.includes(row.uri)}
                    onToggle={() => toggle(row.uri)}
                  />
                ))}
              </ul>
            ) : null}

            {ingest.isError ? (
              <ErrorNotice error={ingest.error} title="Задание не создано" />
            ) : null}

            {settled.length > 0 ? (
              <div className="space-y-2">
                <Button variant="ghost" size="sm" onClick={() => setShowIndexed((value) => !value)}>
                  {showIndexed
                    ? 'Скрыть проиндексированные'
                    : `Показать проиндексированные (${settled.length})`}
                </Button>
                {showIndexed ? (
                  <ul className="divide-y divide-neutral-100 rounded-md border border-neutral-200">
                    {settled.map((row) => (
                      <SourceRowItem key={row.uri} row={row} />
                    ))}
                  </ul>
                ) : null}
              </div>
            ) : null}
          </div>
        )
      ) : null}

      {missing.length > 0 ? (
        <div className="space-y-2 border-t border-red-200 bg-red-50 px-4 py-3">
          <p className="text-xs text-red-800">
            Эти документы ещё в индексе, но в источнике их больше нет.
          </p>
          <ul className="divide-y divide-red-100">
            {missing.map((change) => (
              <li key={change.uri} className="flex items-center justify-between gap-2 py-1.5">
                <Link
                  to="/corpus/$documentId"
                  params={{ documentId: change.document_id }}
                  className="min-w-0 truncate text-sm font-medium text-sky-900 underline-offset-2 hover:underline"
                  title={change.uri}
                >
                  {fileName(change.uri) || change.uri}
                </Link>
                <span className="shrink-0 text-xs text-red-700">нет в источнике</span>
              </li>
            ))}
          </ul>
          {confirmRemove ? (
            <Button
              variant="danger"
              size="sm"
              onClick={() => void removeMissing()}
              disabled={remove.isPending}
              onBlur={() => setConfirmRemove(false)}
            >
              {remove.isPending ? 'Удаляю…' : 'Точно удалить? Нажмите ещё раз'}
            </Button>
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

      {working.length > 0 ? (
        <footer className="flex flex-wrap items-center gap-2 border-t border-neutral-200 px-4 py-3">
          <Button
            onClick={() => void indexSelected()}
            disabled={selected.length === 0 || ingest.isPending}
          >
            {ingest.isPending ? 'Ставлю в очередь…' : `Распознать (${selected.length})`}
          </Button>
          <span className="text-xs text-neutral-500">{price}</span>
          {working.length > 1 ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setSkipped(selected.length === defaults.length ? defaults : [])}
            >
              {selected.length === defaults.length ? 'Снять выбор' : 'Выбрать все'}
            </Button>
          ) : null}
        </footer>
      ) : null}
    </Card>
  )
}

const ACCEPTED = '.pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg'

/**
 * Upload one file: the server reads its type from the signature, not from the name.
 *
 * `title` is optional and is data, not a guess: an empty field means the OCR heading
 * names the document. A successful upload queues a job, which the caller opens.
 */
function UploadCard({ onAccepted }: { onAccepted: (jobId: string) => void }) {
  const upload = useUpload()
  const form = useRef<HTMLFormElement | null>(null)
  const [file, setFile] = useState<File | null>(null)
  const [title, setTitle] = useState('')

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!file || upload.isPending) return
    try {
      const accepted = await upload.mutateAsync({ file, title })
      setFile(null)
      setTitle('')
      form.current?.reset()
      onAccepted(accepted.job_id)
    } catch {
      // Rendered below; the chosen file stays so it can be retried.
    }
  }

  return (
    <Card title="Загрузить документ">
      <form ref={form} onSubmit={(event) => void submit(event)} className="space-y-3 px-4 py-3">
        <div className="block text-sm">
          <span className="mb-1 block font-medium text-neutral-800">Файл</span>
          <label className="flex min-h-11 cursor-pointer items-center gap-3 rounded-lg border border-neutral-300 bg-white px-3 text-sm transition-colors hover:bg-neutral-50 focus-within:border-neutral-900">
            <input
              type="file"
              accept={ACCEPTED}
              onChange={(event) => setFile(event.target.files?.[0] ?? null)}
              className="sr-only"
            />
            <span className="shrink-0 rounded-md bg-neutral-900 px-3 py-1.5 text-xs font-medium text-white">
              Выбрать файл
            </span>
            <span className="min-w-0 flex-1 truncate text-neutral-600">
              {file ? `${file.name} · ${formatBytes(file.size)}` : 'Файл не выбран'}
            </span>
          </label>
          <span className="mt-1 block text-xs text-neutral-500">PDF, PNG или JPEG, до 64 МБ.</span>
        </div>

        <label className="block text-sm">
          <span className="mb-1 block font-medium text-neutral-800">
            Название <span className="font-normal text-neutral-500">(необязательно)</span>
          </span>
          <input
            type="text"
            value={title}
            maxLength={300}
            onChange={(event) => setTitle(event.target.value)}
            placeholder="Например, договор аренды"
            className="min-h-11 w-full rounded-lg border border-neutral-300 bg-white px-3 text-sm outline-none focus:border-neutral-900"
          />
          <span className="mt-1 block text-xs text-neutral-500">
            Если оставить пустым, название возьмём из документа.
          </span>
        </label>

        <Button type="submit" disabled={!file || upload.isPending}>
          {upload.isPending ? 'Загружаю…' : 'Загрузить и распознать'}
        </Button>

        {upload.isError ? <ErrorNotice error={upload.error} title="Файл не загрузился" /> : null}
      </form>
    </Card>
  )
}

export function QueueScreen() {
  const me = useMe()
  const search = useSearch({ from: '/queue' })
  const navigate = useNavigate()
  const client = useQueryClient()
  const allowed = can(me.data, 'ingest')

  const jobs = useJobs(allowed)
  const selectedJob = useJob(search.job, allowed)
  const cancelJob = useCancelJob()
  const [visibleJobs, setVisibleJobs] = useState(8)

  // A settled job changed what the index holds - even a cancelled one may have written
  // the documents it finished - so the list and the corpus are stale, and a previous scan
  // described the state before the job and is dropped rather than shown.
  const settled = isSettled(selectedJob.data?.state)
  useEffect(() => {
    if (!settled) return
    void client.invalidateQueries({ queryKey: queryKeys.sources })
    void client.invalidateQueries({ queryKey: ['documents'] })
  }, [client, settled])

  // A conflict from the previous job must not follow the reader to the next one.
  const resetCancel = cancelJob.reset
  useEffect(() => {
    resetCancel()
  }, [search.job, resetCancel])

  function openJob(jobId: string) {
    void navigate({ to: '/queue', search: { job: jobId } })
  }

  async function stopJob() {
    if (!selectedJob.data) return
    try {
      await cancelJob.mutateAsync(selectedJob.data.job_id)
    } catch {
      // Rendered under the card: the job may have finished a moment ago.
    }
  }

  if (!allowed) {
    return (
      <div className="space-y-4">
        <h1 className="text-2xl font-semibold tracking-tight">Индексация</h1>
        <Card>
          <EmptyState title="Индексация недоступна">
            У вашего ключа доступа нет этого права. Задать вопросы по уже загруженным документам
            можно в чате.
          </EmptyState>
        </Card>
      </div>
    )
  }

  // An empty history is not a section: it would take space to say that nothing happened.
  const jobRows = jobs.data?.jobs ?? []
  const showJobs = jobs.isPending || jobs.isError || jobRows.length > 0
  const shownJobs = jobRows.slice(0, visibleJobs)

  return (
    <div className="space-y-4">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Индексация</h1>
        <p className="mt-1 text-sm text-neutral-600">
          Добавьте документы - после распознавания ассистент ответит по ним.
        </p>
      </header>

      {search.job ? (
        selectedJob.isPending ? (
          <Spinner label="Загружаю задание…" />
        ) : selectedJob.isError ? (
          <ErrorNotice
            error={selectedJob.error}
            title="Задание не загрузилось"
            onRetry={() => void selectedJob.refetch()}
          />
        ) : selectedJob.data ? (
          <>
            <JobCard
              job={selectedJob.data}
              onCancel={() => void stopJob()}
              cancelling={cancelJob.isPending}
            />
            {cancelJob.isError ? (
              <ErrorNotice
                error={cancelJob.error}
                title="Задание не остановилось"
                onRetry={() => void stopJob()}
              />
            ) : null}
          </>
        ) : null
      ) : null}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2 lg:items-start">
        <div className="lg:col-start-1 lg:row-start-1">
          <UploadCard onAccepted={openJob} />
        </div>

        {showJobs ? (
          <div className="order-3 lg:order-none lg:col-start-1 lg:row-start-2">
            <Card title="Задания">
              {jobs.isPending ? (
                <div className="px-4 py-6">
                  <Spinner label="Загружаю задания…" />
                </div>
              ) : null}
              {jobs.isError ? (
                <div className="px-4 py-4">
                  <ErrorNotice error={jobs.error} title="Задания не загрузились" />
                </div>
              ) : null}
              {jobs.data ? (
                <>
                  <ul className="divide-y divide-neutral-100">
                    {shownJobs.map((job) => {
                      const active = job.job_id === search.job
                      const running = job.state === 'queued' || job.state === 'running'
                      return (
                        <li key={job.job_id}>
                          <Link
                            to="/queue"
                            search={{ job: job.job_id }}
                            className={`flex min-h-12 items-center justify-between gap-3 px-4 py-2.5 text-sm ${
                              active ? 'bg-amber-50' : 'hover:bg-neutral-50'
                            }`}
                          >
                            <span className="min-w-0 flex-1">
                              <span className="block truncate font-medium">
                                {jobGoalLabel(job)}
                              </span>
                              <span className="block text-xs text-neutral-500">
                                {formatTime(job.created_at) || formatDate(job.created_at)}
                              </span>
                            </span>
                            {job.state === 'done' ? null : (
                              <span className="flex shrink-0 items-center gap-2">
                                {running ? (
                                  <span className="text-xs text-neutral-500">
                                    {job.total === null
                                      ? `${job.processed}`
                                      : `${job.processed}/${job.total}`}
                                  </span>
                                ) : null}
                                <Badge tone={jobTone(job.state)}>{jobStateLabel(job.state)}</Badge>
                              </span>
                            )}
                          </Link>
                        </li>
                      )
                    })}
                  </ul>
                  {shownJobs.length < jobRows.length ? (
                    <footer className="border-t border-neutral-200 px-4 py-3">
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => setVisibleJobs((value) => value + 8)}
                      >
                        Показать ещё ({jobRows.length - shownJobs.length})
                      </Button>
                    </footer>
                  ) : null}
                </>
              ) : null}
            </Card>
          </div>
        ) : null}

        <div className="order-2 lg:order-none lg:col-start-2 lg:row-start-1 lg:row-span-2">
          <SourceCard
            onAccepted={openJob}
            settledJobId={settled ? (selectedJob.data?.job_id ?? null) : null}
          />
        </div>
      </div>
    </div>
  )
}
