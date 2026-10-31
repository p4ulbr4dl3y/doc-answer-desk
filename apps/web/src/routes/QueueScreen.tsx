import { useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { FormEvent } from 'react'

import {
  can,
  queryKeys,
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
  formatDate,
  formatTime,
  jobStateLabel,
  plural,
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

function JobCard({ job }: { job: JobStatus }) {
  const eta = etaLabel(job)
  return (
    <Card
      title={`Задание от ${formatTime(job.created_at) || formatDate(job.created_at)}`}
      actions={<Badge tone={jobTone(job.state)}>{jobStateLabel(job.state)}</Badge>}
    >
      <div className="space-y-3 px-4 py-3">
        <Progress done={job.processed} total={job.total} />
        {eta ? <p className="text-xs text-neutral-500">{eta}</p> : null}

        <dl className="grid gap-1 text-xs text-neutral-600 sm:grid-cols-3">
          <div>
            <dt className="text-neutral-500">начато</dt>
            <dd>{formatDate(job.started_at) || '—'}</dd>
          </div>
          <div>
            <dt className="text-neutral-500">закончено</dt>
            <dd>{formatDate(job.finished_at) || '—'}</dd>
          </div>
          <div>
            <dt className="text-neutral-500">документов</dt>
            <dd>{job.documents.length}</dd>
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
  name: string
  documentId: string
  state: RowState
}

const STATE_LABEL: Record<RowState, string> = {
  new: 'новый',
  changed: 'изменился',
  indexed: 'в индексе',
  same: 'без изменений',
}

const STATE_TONE: Record<RowState, 'neutral' | 'amber' | 'green' | 'blue'> = {
  new: 'blue',
  changed: 'amber',
  indexed: 'green',
  same: 'neutral',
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
      name: fileName(source.uri) || source.uri,
      documentId: source.document_id || change?.document_id || '',
      state: rowState(change, source.document_id !== ''),
    }
  })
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
  const name = row.documentId ? (
    <Link
      to="/corpus/$documentId"
      params={{ documentId: row.documentId }}
      className="min-w-0 truncate font-medium text-sky-900 underline-offset-2 hover:underline"
      title={row.uri}
    >
      {row.name}
    </Link>
  ) : (
    <span className="min-w-0 truncate font-medium text-neutral-900" title={row.uri}>
      {row.name}
    </span>
  )

  return (
    <li className="flex min-h-12 items-center gap-3 px-3 py-2 text-sm">
      {onToggle ? (
        <input
          type="checkbox"
          checked={checked}
          onChange={onToggle}
          aria-label={`${row.name}, ${STATE_LABEL[row.state]}`}
          className="size-5 shrink-0 rounded border-neutral-300"
        />
      ) : null}
      <span className="min-w-0 flex-1">
        <span className="flex flex-wrap items-center gap-2">
          {name}
          <Badge tone={STATE_TONE[row.state]}>{STATE_LABEL[row.state]}</Badge>
        </span>
        {row.uri === row.name ? null : (
          <span className="block truncate font-mono text-[11px] text-neutral-400">{row.uri}</span>
        )}
      </span>
    </li>
  )
}

/**
 * What the connector offers, what the index already holds, and the one action that follows.
 *
 * The list is built from addresses, so opening the screen is cheap even for a remote
 * connector. "Проверить содержимое" is the expensive, explicit step: it fetches and hashes
 * every file to find changed and vanished ones, and still changes nothing. Deletion is
 * offered only for documents the connector no longer discovers, because only those are
 * known to be gone rather than merely not looked at (ADR-0033).
 */
function SourceCard({
  onAccepted,
  completedJobId,
}: {
  onAccepted: (jobId: string) => void
  completedJobId: string | null
}) {
  const sources = useSources()
  const scan = useScanSources()
  const ingest = useIngest()
  const remove = useDeleteDocument()

  const [skipped, setSkipped] = useState<string[]>([])
  const [confirmRemove, setConfirmRemove] = useState(false)
  const [showIndexed, setShowIndexed] = useState(false)
  const [scannedAt, setScannedAt] = useState(0)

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
  const count = (state: RowState) => rows.filter((row) => row.state === state).length

  // A finished job moved files from "new" to "indexed"; the old diff is about the old state.
  const resetScan = scan.reset
  const scanResetFor = useRef<string | null>(null)
  useEffect(() => {
    if (!completedJobId || scanResetFor.current === completedJobId) return
    scanResetFor.current = completedJobId
    resetScan()
  }, [completedJobId, resetScan])

  async function runScan() {
    try {
      await scan.mutateAsync()
      setScannedAt(Date.now())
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
        >
          {scan.isPending ? 'Проверяю…' : 'Проверить содержимое'}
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
          <EmptyState title="Коннектор не нашёл файлов">
            Индексировать нечего: источник пуст.
          </EmptyState>
        ) : (
          <div className="space-y-3 px-4 py-3 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone="blue">новых: {count('new')}</Badge>
              <Badge tone="amber">изменилось: {count('changed')}</Badge>
              <Badge tone="green">в индексе: {count('indexed') + count('same')}</Badge>
              {missing.length > 0 ? <Badge tone="red">пропало: {missing.length}</Badge> : null}
              {scannedAt > 0 ? (
                <span className="text-xs text-neutral-500">
                  проверено в {formatTime(new Date(scannedAt).toISOString())}
                </span>
              ) : null}
            </div>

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
            ) : (
              <p className="text-neutral-600">
                Индексировать нечего: всё, что нашёл коннектор, уже в индексе.
              </p>
            )}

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

            <p className="text-xs text-neutral-500">
              Список строится по адресам источника и ничего не читает. «Проверить содержимое»
              скачивает и хеширует файлы, чтобы найти изменённые и пропавшие; на индексе это не
              отражается.
            </p>
          </div>
        )
      ) : null}

      {missing.length > 0 ? (
        <div className="space-y-2 border-t border-red-200 bg-red-50 px-4 py-3">
          <p className="text-xs text-red-800">
            Эти документы ещё в индексе, но коннектор их больше не находит.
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
            {ingest.isPending ? 'Ставлю в очередь…' : `Индексировать (${selected.length})`}
          </Button>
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
        <label className="block text-sm">
          <span className="mb-1 block font-medium text-neutral-800">Файл</span>
          <input
            type="file"
            accept={ACCEPTED}
            onChange={(event) => setFile(event.target.files?.[0] ?? null)}
            className="block w-full text-sm file:mr-3 file:min-h-11 file:rounded-md file:border-0 file:bg-neutral-900 file:px-3 file:text-sm file:font-medium file:text-white hover:file:bg-neutral-700"
          />
          <span className="mt-1 block text-xs text-neutral-500">
            PDF, PNG или JPEG, до 64 МБ. Тип проверяется по содержимому файла, поэтому
            переименованный архив не будет принят.
          </span>
        </label>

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
            Если оставить пустым, документ назовёт заголовок, который найдёт OCR.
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

  // A finished job changed what the index holds: the list and the corpus are stale, and a
  // previous scan described the state before the job, so it is dropped rather than shown.
  const finished = selectedJob.data?.state === 'done'
  useEffect(() => {
    if (!finished) return
    void client.invalidateQueries({ queryKey: queryKeys.sources })
    void client.invalidateQueries({ queryKey: ['documents'] })
  }, [client, finished])

  function openJob(jobId: string) {
    void navigate({ to: '/queue', search: { job: jobId } })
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

  return (
    <div className="space-y-4">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Индексация</h1>
        <p className="mt-1 text-sm text-neutral-600">
          Добавьте документы в корпус: ассистент начнёт отвечать по ним, когда задание завершится.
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
          <JobCard job={selectedJob.data} />
        ) : null
      ) : null}

      <UploadCard onAccepted={openJob} />

      <SourceCard
        onAccepted={openJob}
        completedJobId={finished ? (selectedJob.data?.job_id ?? null) : null}
      />

      <Card
        title="Задания"
        actions={jobs.isFetching && !jobs.isPending ? <Spinner label="Обновляю…" /> : null}
      >
        {jobs.isPending ? (
          <div className="px-4 py-6">
            <Spinner label="Загружаю задания…" />
          </div>
        ) : null}
        {jobs.isError ? (
          <div className="px-4 py-4">
            <ErrorNotice
              error={jobs.error}
              title="Задания не загрузились"
              onRetry={() => void jobs.refetch()}
            />
          </div>
        ) : null}
        {jobs.data ? (
          jobs.data.jobs.length === 0 ? (
            <EmptyState title="Заданий пока нет">Запустите индексацию выше.</EmptyState>
          ) : (
            <ul className="divide-y divide-neutral-100">
              {jobs.data.jobs.map((job) => {
                const active = job.job_id === search.job
                return (
                  <li key={job.job_id}>
                    <Link
                      to="/queue"
                      search={{ job: job.job_id }}
                      className={`flex min-h-12 flex-wrap items-center justify-between gap-2 px-4 py-2.5 text-sm ${
                        active ? 'bg-amber-50' : 'hover:bg-neutral-50'
                      }`}
                    >
                      <span className="flex items-center gap-2">
                        <span className="font-medium">
                          {formatTime(job.created_at) || formatDate(job.created_at)}
                        </span>
                        <Badge tone={jobTone(job.state)}>{jobStateLabel(job.state)}</Badge>
                      </span>
                      <span className="text-xs text-neutral-500">
                        {job.total === null
                          ? `${job.processed} обработано`
                          : `${job.processed} из ${job.total}`}
                      </span>
                    </Link>
                  </li>
                )
              })}
            </ul>
          )
        ) : null}
      </Card>
    </div>
  )
}
