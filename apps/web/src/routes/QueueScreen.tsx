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
  useRetryJob,
  useScanSources,
  useSources,
} from '@/api/queries'
import type { JobState, JobStatus, ScanReport, SourceChange, SourceInfo } from '@/api/types'
import { ApiError } from '@/lib/errors'
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorNotice,
  PageHeader,
  Progress,
  Skeleton,
  Spinner,
} from '@/components/ui'
import { UploadCard } from '@/components/UploadCard'
import {
  JOB_FAILURE,
  documentName,
  fileName,
  formatDate,
  formatTime,
  jobGoalLabel,
  jobStageLabel,
  jobStateLabel,
  plural,
  sourceLabel,
} from '@/lib/format'
import { usePageTitle } from '@/lib/title'

function jobTone(state: JobState): 'neutral' | 'amber' | 'green' | 'red' {
  switch (state) {
    case 'queued':
      return 'neutral'
    case 'running':
      return 'amber'
    case 'done':
      return 'green'
    case 'partial':
      // Some files are searchable, some are not: a warning, not an alarm.
      return 'amber'
    case 'failed':
      return 'red'
    case 'cancelled':
      // Cancelled is a decision, not a failure: it gets no alarm colour.
      return 'neutral'
  }
}

/** A terminal state: the corpus may have changed, and the job will not move again. */
function isSettled(state: JobState | undefined): boolean {
  return state === 'done' || state === 'partial' || state === 'failed' || state === 'cancelled'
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
  onRetry,
  retrying,
}: {
  job: JobStatus
  onCancel: () => void
  cancelling: boolean
  onRetry: () => void
  retrying: boolean
}) {
  const eta = etaLabel(job)
  const running = job.state === 'queued' || job.state === 'running'
  const retryable = job.state === 'failed' || job.state === 'partial'
  const retryLabel = job.failures.length > 0 ? 'Повторить неудавшиеся' : 'Повторить'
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
          {retryable ? (
            <Button variant="secondary" size="sm" onClick={onRetry} disabled={retrying}>
              {retrying ? 'Запускаю…' : retryLabel}
            </Button>
          ) : null}
        </div>
      }
    >
      <div className="space-y-3 px-4 py-3">
        <Progress done={job.processed} total={job.total} />
        {running ? (
          <p role="status" className="text-small font-medium text-ink">
            Обрабатываю…
          </p>
        ) : null}
        {eta ? <p className="text-caption text-ink-faint">{eta}</p> : null}

        {job.error ? (
          <p className="border border-rust/30 bg-rust-soft px-3 py-2 text-small text-rust">
            {JOB_FAILURE}
          </p>
        ) : null}

        {job.failures.length > 0 ? (
          <div className="border border-rust/25 bg-rust-soft px-3 py-2">
            <p className="text-caption font-medium text-rust">
              Не обработано: {job.failures.length}
            </p>
            <ul className="mt-1 divide-y divide-rust/15">
              {job.failures.map((failure) => (
                <li key={failure.target} className="py-1.5 text-small">
                  <p className="truncate text-ink-soft" title={failure.target}>
                    {fileName(failure.target) || failure.target}
                  </p>
                </li>
              ))}
            </ul>
          </div>
        ) : null}

        {job.documents.length > 0 ? (
          <ul className="divide-y divide-rule border border-rule">
            {job.documents.map((report) => {
              const name = documentName(report)
              return (
                <li
                  key={report.document_id}
                  className="flex flex-wrap items-center justify-between gap-2 px-3 py-1"
                >
                  <Link
                    to="/corpus/$documentId"
                    params={{ documentId: report.document_id }}
                    className="inline-flex min-h-11 min-w-0 items-center truncate text-small font-medium text-ink underline-offset-4 hover:underline hover:decoration-marker hover:decoration-2 md:min-h-8"
                    title={fileName(report.source)}
                  >
                    {name}
                  </Link>
                  {report.pages > 1 ? (
                    <span className="numeric font-mono text-caption text-ink-faint">
                      {report.pages} {plural(report.pages, 'страница', 'страницы', 'страниц')}
                    </span>
                  ) : null}
                </li>
              )
            })}
          </ul>
        ) : null}

        <details className="border-t border-rule pt-2">
          <summary className="flex min-h-11 cursor-pointer select-none items-center text-caption text-ink-faint transition-colors hover:text-ink-soft md:min-h-6">
            Подробности обработки
          </summary>
          <dl className="mt-2 grid gap-1 text-caption sm:grid-cols-2">
            {jobStageLabel(job.stage) ? (
              <div>
                <dt className="text-ink-faint">этап</dt>
                <dd className="text-ink-soft">{jobStageLabel(job.stage)}</dd>
              </div>
            ) : null}
            {job.current ? (
              <div className="min-w-0 sm:col-span-2">
                <dt className="text-ink-faint">файл</dt>
                <dd className="break-all text-ink-soft" title={job.current}>
                  {fileName(job.current)}
                </dd>
              </div>
            ) : null}
            <div>
              <dt className="text-ink-faint">начато</dt>
              <dd className="numeric text-ink-soft">{formatDate(job.started_at) || '—'}</dd>
            </div>
            <div>
              <dt className="text-ink-faint">закончено</dt>
              <dd className="numeric text-ink-soft">{formatDate(job.finished_at) || '—'}</dd>
            </div>
          </dl>
        </details>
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

function SourceRowItem({
  row,
  checked,
  onToggle,
}: {
  row: SourceRow
  checked: boolean
  onToggle: () => void
}) {
  const label = row.documentId ? (
    <Link
      to="/corpus/$documentId"
      params={{ documentId: row.documentId }}
      className="min-w-0 break-words text-small font-medium text-ink underline-offset-4 hover:underline hover:decoration-marker hover:decoration-2"
      title={row.uri}
    >
      {row.label}
    </Link>
  ) : (
    <span className="min-w-0 break-words text-small font-medium text-ink" title={row.uri}>
      {row.label}
    </span>
  )
  return (
    <li>
      {/* The whole row toggles: aiming at a 20px box while walking a folder is a chore. */}
      <label className="flex min-h-12 cursor-pointer items-start gap-3 px-3 py-2.5">
        <input
          type="checkbox"
          checked={checked}
          onChange={onToggle}
          aria-label={`${row.label}, ${STATE_LABEL[row.state]}`}
          className="mt-0.5 size-5 shrink-0 rounded-control accent-ink"
        />
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
            {label}
            {row.state === 'changed' ? <Badge tone="amber">изменился</Badge> : null}
          </span>
        </span>
      </label>
    </li>
  )
}

/**
 * What the connector offers and the one action that follows.
 *
 * The list is built from addresses, so opening the screen is cheap even for a remote
 * connector. "Проверить папку" is the expensive, explicit step: it fetches and hashes
 * every file to find changed and vanished ones, and still changes nothing. Settled files
 * are summed up in a sentence rather than listed: browsing the corpus belongs to its own
 * screen. Deletion is offered only for documents the connector no longer discovers,
 * because only those are known to be gone rather than merely not looked at (ADR-0033).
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

  const rows = useMemo(
    () => rowsOf(sources.data?.sources ?? [], scan.data),
    [sources.data, scan.data],
  )
  const working = rows.filter((row) => row.state === 'new' || row.state === 'changed')
  const missing = scan.data?.missing ?? []

  const defaults = working.map((row) => row.uri)
  // Everything that needs work is selected until the operator unticks it: the choice is
  // stored as an exception, so files a later scan finds are not silently left out.
  const selected = defaults.filter((uri) => !skipped.includes(uri))
  const chosen = working.filter((row) => selected.includes(row.uri))
  const count = (state: RowState) => rows.filter((row) => row.state === state).length

  const price = `${chosen.length} ${plural(chosen.length, 'файл', 'файла', 'файлов')}`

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

  // The folder is a secondary entrance: do not flash an empty card while it loads, and do
  // not keep a section that has nothing to offer on a deployment without a connector.
  if (!sources.data && !sources.isError) return null
  if (
    sources.data &&
    sources.data.sources.length === 0 &&
    !scan.isPending &&
    !scan.isError &&
    missing.length === 0
  ) {
    return null
  }

  return (
    <Card
      title="Папка с документами"
      actions={
        <Button
          variant="secondary"
          size="sm"
          onClick={() => void runScan()}
          disabled={scan.isPending || !sources.data}
          title="Сверяет файлы с уже добавленными. Ничего не меняет."
        >
          {scan.isPending ? 'Проверяю…' : 'Проверить папку'}
        </Button>
      }
    >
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
          <div className="space-y-3 px-4 py-3 text-small">
            {count('changed') > 0 || scan.data ? (
              <div className="flex flex-wrap items-center gap-2">
                {count('changed') > 0 ? (
                  <Badge tone="amber">изменилось: {count('changed')}</Badge>
                ) : null}
                {scan.data ? (
                  <span className="numeric font-mono text-caption text-ink-faint">
                    проверено {formatDate(scan.data.scanned_at)}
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

            {working.length === 0 && missing.length === 0 ? (
              <p className="text-small text-ink-soft">
                {scan.data ? 'В папке нет изменений.' : 'Все файлы из папки уже добавлены.'}
              </p>
            ) : null}

            {ingest.isError ? (
              <ErrorNotice error={ingest.error} title="Не удалось начать обработку" />
            ) : null}
          </div>
        )
      ) : null}

      {missing.length > 0 ? (
        <div className="space-y-2 border-t border-rust/25 bg-rust-soft px-4 py-3">
          <p className="text-caption text-rust">
            Эти документы уже добавлены, но в папке их больше нет.
          </p>
          <ul className="divide-y divide-rust/15">
            {missing.map((change) => (
              <li key={change.uri} className="flex items-center justify-between gap-2 py-1.5">
                <Link
                  to="/corpus/$documentId"
                  params={{ documentId: change.document_id }}
                  className="min-w-0 truncate text-small font-medium text-ink underline-offset-4 hover:underline hover:decoration-marker hover:decoration-2"
                  title={change.uri}
                >
                  {fileName(change.uri) || change.uri}
                </Link>
                <span className="shrink-0 font-mono text-caption text-rust">нет в папке</span>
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
          <span className="numeric font-mono text-caption text-ink-faint">{price}</span>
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
  usePageTitle('Загрузка документов')
  const me = useMe()
  const search = useSearch({ from: '/queue' })
  const navigate = useNavigate()
  const client = useQueryClient()
  const allowed = can(me.data, 'ingest')

  const jobs = useJobs(allowed)
  // The folder card is optional: a deployment without a connector renders nothing, and a
  // grid must not reserve a column for a card that is not there. The same query is shared
  // with the card itself, so this costs no extra request.
  const sources = useSources()
  const hasFolder =
    sources.isError || (sources.data !== undefined && sources.data.sources.length > 0)
  const selectedJob = useJob(search.job, allowed)
  const cancelJob = useCancelJob()
  const retryJob = useRetryJob()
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
  const resetRetry = retryJob.reset
  useEffect(() => {
    resetCancel()
    resetRetry()
  }, [search.job, resetCancel, resetRetry])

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

  async function retryFailed() {
    if (!selectedJob.data) return
    try {
      const child = await retryJob.mutateAsync(selectedJob.data.job_id)
      openJob(child.job_id)
    } catch {
      // Rendered under the card. A 409 means another retry won the race.
    }
  }

  const retryError =
    retryJob.error instanceof ApiError && retryJob.error.status === 409
      ? 'Повтор уже запущен. Обновите очередь.'
      : retryJob.error

  if (!allowed) {
    return (
      <div className="space-y-4">
        <PageHeader title="Загрузка документов" />
        <Card>
          <EmptyState title="Загрузка недоступна">
            Ваш доступ не включает загрузку документов. Задать вопросы по уже загруженным можно в
            чате.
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
    // Without a folder card the page is one column: a full-width dashed drop zone reads as
    // an empty room, so the column keeps the width of its content.
    <div className={hasFolder ? 'space-y-5' : 'mx-auto w-full max-w-3xl space-y-5'}>
      <PageHeader
        title="Загрузка документов"
        description="Добавьте файлы. После обработки ассистент сможет отвечать по ним."
      />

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
              onRetry={() => void retryFailed()}
              retrying={retryJob.isPending}
            />
            {cancelJob.isError ? (
              <ErrorNotice
                error={cancelJob.error}
                title="Не удалось остановить"
                onRetry={() => void stopJob()}
              />
            ) : null}
            {retryJob.isError ? (
              <ErrorNotice
                error={retryError}
                title="Не удалось повторить"
                onRetry={() => void retryFailed()}
              />
            ) : null}
          </>
        ) : null
      ) : null}

      <div className={`grid grid-cols-1 gap-4 lg:items-start ${hasFolder ? 'lg:grid-cols-2' : ''}`}>
        <div className="lg:col-start-1 lg:row-start-1">
          <UploadCard onAccepted={openJob} />
        </div>

        {showJobs ? (
          <div className="lg:col-start-1 lg:row-start-2">
            <Card title="История загрузок">
              {jobs.isPending ? (
                <div className="px-4 py-4">
                  <Skeleton rows={3} />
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
                            className={`flex min-h-12 items-center justify-between gap-3 px-4 py-2.5 text-small transition-colors ${
                              active ? 'bg-marker-soft' : 'hover:bg-paper'
                            }`}
                          >
                            <span className="min-w-0 flex-1">
                              <span className="block truncate font-medium">
                                {jobGoalLabel(job)}
                              </span>
                              <span className="numeric block font-mono text-caption text-ink-faint">
                                {formatTime(job.created_at) || formatDate(job.created_at)}
                              </span>
                            </span>
                            {job.state === 'done' ? (
                              <span className="shrink-0 text-caption text-ink-faint">готово</span>
                            ) : (
                              <span className="flex shrink-0 items-center gap-2">
                                {running ? (
                                  <span className="numeric font-mono text-caption text-ink-faint">
                                    {job.total === null
                                      ? `${job.processed}`
                                      : `${job.processed} из ${job.total}`}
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

        {hasFolder ? (
          <div className="lg:col-start-2 lg:row-start-1 lg:row-span-2">
            <SourceCard
              onAccepted={openJob}
              settledJobId={settled ? (selectedJob.data?.job_id ?? null) : null}
            />
          </div>
        ) : null}
      </div>
    </div>
  )
}
