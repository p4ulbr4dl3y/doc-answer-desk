import { useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState } from 'react'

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
} from '@/api/queries'
import type { JobState, JobStatus, ScanReport, SourceChange, SourceInfo } from '@/api/types'
import { Badge, Button, Card, EmptyState, ErrorNotice, Progress, Spinner } from '@/components/ui'
import { UploadCard } from '@/components/UploadCard'
import {
  chunksLabel,
  documentName,
  fileName,
  formatBytes,
  formatDate,
  formatTime,
  jobGoalLabel,
  jobStageLabel,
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
        {running && jobStageLabel(job.stage) ? (
          <p role="status" className="text-[13.5px] font-medium text-ink">
            {jobStageLabel(job.stage)}
          </p>
        ) : null}
        {job.current ? (
          <p className="truncate font-mono text-[11px] text-ink-faint" title={job.current}>
            сейчас: {fileName(job.current)}
          </p>
        ) : null}
        {eta ? <p className="font-mono text-[11px] text-ink-faint">{eta}</p> : null}

        <dl className="grid gap-1 font-mono text-[11px] sm:grid-cols-2">
          <div>
            <dt className="text-ink-faint">начато</dt>
            <dd className="numeric text-ink-soft">{formatDate(job.started_at) || '—'}</dd>
          </div>
          <div>
            <dt className="text-ink-faint">закончено</dt>
            <dd className="numeric text-ink-soft">{formatDate(job.finished_at) || '—'}</dd>
          </div>
        </dl>

        {job.error ? (
          <p className="border border-rust/30 bg-rust-soft px-3 py-2 text-[13px] text-rust">
            {job.error}
          </p>
        ) : null}

        {job.documents.length > 0 ? (
          <ul className="divide-y divide-rule border border-rule">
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
                    className="min-w-0 truncate text-[13.5px] font-medium text-ink underline-offset-4 hover:underline hover:decoration-marker hover:decoration-2"
                    title={fileName(report.source)}
                  >
                    {name}
                  </Link>
                  <span className="numeric font-mono text-[11px] text-ink-faint">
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
      className="min-w-0 break-words text-[13.5px] font-medium text-ink underline-offset-4 hover:underline hover:decoration-marker hover:decoration-2"
      title={row.uri}
    >
      {row.label}
    </Link>
  ) : (
    <span className="min-w-0 break-words text-[13.5px] font-medium text-ink" title={row.uri}>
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
          className="mt-0.5 size-5 shrink-0 rounded-[2px] accent-ink"
        />
      ) : null}
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          {label}
          {row.state === 'changed' ? <Badge tone="amber">изменился</Badge> : null}
        </div>
        {row.uri === row.label ? null : (
          <p className="truncate font-mono text-[11px] text-ink-faint" title={row.uri}>
            {row.uri}
          </p>
        )}
        {meta ? (
          <p className="numeric mt-0.5 font-mono text-[11px] text-ink-faint">{meta}</p>
        ) : null}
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
          title="Сверяет файлы с уже добавленными. Ничего не меняет."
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
          <EmptyState title="Файлов нет">Здесь пока нет файлов для загрузки.</EmptyState>
        ) : (
          <div className="space-y-3 px-4 py-3 text-[13px]">
            {count('changed') > 0 || scan.data ? (
              <div className="flex flex-wrap items-center gap-2">
                {count('changed') > 0 ? (
                  <Badge tone="amber">изменилось: {count('changed')}</Badge>
                ) : null}
                {scan.data ? (
                  <span className="numeric font-mono text-[11px] text-ink-faint">
                    сверено {formatDate(scan.data.scanned_at)}
                  </span>
                ) : null}
              </div>
            ) : null}

            {working.length > 0 ? (
              <ul className="divide-y divide-rule border border-rule">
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
              <ErrorNotice error={ingest.error} title="Не удалось начать обработку" />
            ) : null}

            {settled.length > 0 ? (
              <div className="space-y-2">
                <Button variant="ghost" size="sm" onClick={() => setShowIndexed((value) => !value)}>
                  {showIndexed
                    ? 'Скрыть уже добавленные'
                    : `Показать уже добавленные (${settled.length})`}
                </Button>
                {showIndexed ? (
                  <ul className="divide-y divide-rule border border-rule">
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
        <div className="space-y-2 border-t border-rust/25 bg-rust-soft px-4 py-3">
          <p className="text-[12px] text-rust">
            Эти документы уже добавлены, но в источнике их больше нет.
          </p>
          <ul className="divide-y divide-rust/15">
            {missing.map((change) => (
              <li key={change.uri} className="flex items-center justify-between gap-2 py-1.5">
                <Link
                  to="/corpus/$documentId"
                  params={{ documentId: change.document_id }}
                  className="min-w-0 truncate text-[13px] font-medium text-ink underline-offset-4 hover:underline hover:decoration-marker hover:decoration-2"
                  title={change.uri}
                >
                  {fileName(change.uri) || change.uri}
                </Link>
                <span className="shrink-0 font-mono text-[11px] text-rust">нет в источнике</span>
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
        <footer className="flex flex-wrap items-center gap-2 border-t border-rule px-4 py-3">
          <Button
            onClick={() => void indexSelected()}
            disabled={selected.length === 0 || ingest.isPending}
          >
            {ingest.isPending ? 'Отправляю…' : `Добавить (${selected.length})`}
          </Button>
          <span className="numeric font-mono text-[11px] text-ink-faint">{price}</span>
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
        <h1 className="font-serif text-[26px] leading-8 tracking-[-0.01em] text-ink sm:text-[30px]">
          Загрузка
        </h1>
        <Card>
          <EmptyState title="Загрузка недоступна">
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
      <header className="border-b border-rule pb-5">
        <h1 className="font-serif text-[26px] leading-8 tracking-[-0.01em] text-ink sm:text-[30px]">
          Загрузка
        </h1>
        <p className="mt-1.5 max-w-lg text-[13.5px] leading-6 text-ink-soft">
          Добавьте документы - после распознавания ассистент ответит по ним.
        </p>
      </header>

      {search.job ? (
        selectedJob.isPending ? (
          <Spinner label="Загружаю сведения…" />
        ) : selectedJob.isError ? (
          <ErrorNotice
            error={selectedJob.error}
            title="Не удалось загрузить сведения"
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
                title="Не удалось остановить"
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
            <Card title="Обработка">
              {jobs.isPending ? (
                <div className="px-4 py-6">
                  <Spinner label="Загружаю список…" />
                </div>
              ) : null}
              {jobs.isError ? (
                <div className="px-4 py-4">
                  <ErrorNotice error={jobs.error} title="Список не загрузился" />
                </div>
              ) : null}
              {jobs.data ? (
                <>
                  <ul className="divide-y divide-rule">
                    {shownJobs.map((job) => {
                      const active = job.job_id === search.job
                      const running = job.state === 'queued' || job.state === 'running'
                      return (
                        <li key={job.job_id}>
                          <Link
                            to="/queue"
                            search={{ job: job.job_id }}
                            className={`flex min-h-12 items-center justify-between gap-3 px-4 py-2.5 text-[13.5px] transition-colors ${
                              active ? 'bg-marker-soft' : 'hover:bg-paper'
                            }`}
                          >
                            <span className="min-w-0 flex-1">
                              <span className="block truncate font-medium">
                                {jobGoalLabel(job)}
                              </span>
                              <span className="numeric block font-mono text-[11px] text-ink-faint">
                                {formatTime(job.created_at) || formatDate(job.created_at)}
                                {running && jobStageLabel(job.stage)
                                  ? ` · ${jobStageLabel(job.stage)}`
                                  : ''}
                              </span>
                            </span>
                            {job.state === 'done' ? null : (
                              <span className="flex shrink-0 items-center gap-2">
                                {running ? (
                                  <span className="numeric font-mono text-[11px] text-ink-faint">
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
                    <footer className="border-t border-rule px-4 py-3">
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
