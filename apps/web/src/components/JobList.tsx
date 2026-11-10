import { Link } from '@tanstack/react-router'
import { useId } from 'react'
import type { ReactNode } from 'react'

import type { JobStatus } from '@/api/types'
import { etaLabel, isRetryable, isRunning, jobTone } from '@/lib/jobs'
import {
  JOB_FAILURE,
  documentName,
  fileLabel,
  formatDate,
  formatDuration,
  formatMoment,
  formatWhen,
  jobFailure,
  jobNameLabel,
  jobResultLabel,
  jobStageLabel,
  jobStateLabel,
  pageLabel,
} from '@/lib/format'

import { Badge, Button, Card, ErrorNotice, Progress, Skeleton } from './ui'

/**
 * One job, closed: a name, when it arrived, and how far it has come.
 *
 * The row is the log entry and the toggle at once. Its right end carries the one action
 * that cannot wait — stopping a job that is running, retrying one that failed — because
 * looking for it means opening the entry, and an entry that has to be opened to be
 * stopped is an entry that runs a minute longer.
 */
export function JobRow({
  job,
  open,
  onToggle,
  onCancel,
  onRetry,
  cancelling,
  retrying,
}: {
  job: JobStatus
  open: boolean
  onToggle: () => void
  onCancel: () => void
  onRetry: () => void
  cancelling: boolean
  retrying: boolean
}) {
  const panel = useId()
  const running = isRunning(job)
  const percent =
    job.total && job.total > 0 ? Math.min(100, Math.round((job.processed / job.total) * 100)) : 0
  const count =
    job.total === null
      ? job.processed > 0
        ? // A bare number next to a running job reads as a total it does not have.
          `${job.processed} обработано`
        : ''
      : `${job.processed} из ${job.total}`

  return (
    <li className="group relative">
      <div className="row-lift relative flex items-start gap-3 px-4 py-3">
        <button
          type="button"
          onClick={onToggle}
          aria-expanded={open}
          aria-controls={panel}
          className="flex min-w-0 flex-1 items-start gap-2 text-left"
        >
          {/* The row is a log entry and a disclosure at once: the chevron is what says so,
              in the place a `details` element would put it. */}
          <svg
            viewBox="0 0 24 24"
            aria-hidden="true"
            className={`mt-1 size-3 shrink-0 text-ink-faint transition-transform duration-150 ease-out-quick ${
              open ? 'rotate-90' : ''
            }`}
            fill="none"
            stroke="currentColor"
            strokeWidth="2.2"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <path d="m9 5 7 7-7 7" />
          </svg>
          <span className="min-w-0 flex-1">
            {/* A file name is a key, and its tail is the part that tells two scans apart:
                cutting it to one line kept the folder and dropped the number. */}
            <span
              className="line-clamp-2 block break-words font-mono text-small text-ink"
              title={job.targets.join('\n') || undefined}
            >
              {jobNameLabel(job)}
            </span>
            {job.targets.length > 1 ? (
              <span
                className="mt-0.5 block truncate font-sans text-caption text-ink-soft"
                title={job.targets.map(fileLabel).join(', ')}
              >
                {job.targets.map(fileLabel).slice(0, 3).join(', ')}
                {job.targets.length > 3 ? ` и ещё ${job.targets.length - 3}` : ''}
              </span>
            ) : null}
            <span
              className="numeric block truncate font-mono text-caption text-ink-faint"
              title={formatWhen(job.created_at)}
            >
              {formatWhen(job.created_at)}
              {running && jobStageLabel(job.stage) ? ` · ${jobStageLabel(job.stage)}` : null}
              {!running && job.state === 'done' && jobResultLabel(job)
                ? ` · ${jobResultLabel(job)}`
                : null}
            </span>
          </span>
        </button>

        <div className="flex shrink-0 items-center gap-2 pt-0.5">
          {running ? (
            <>
              {count ? (
                <span className="numeric font-mono text-caption text-ink-faint">{count}</span>
              ) : null}
              <Button variant="ghost" size="sm" onClick={onCancel} disabled={cancelling}>
                {cancelling ? 'Останавливаю…' : 'Стоп'}
              </Button>
            </>
          ) : (
            <Badge tone={jobTone(job.state)}>{jobStateLabel(job.state)}</Badge>
          )}
          {isRetryable(job) ? (
            <Button variant="ghost" size="sm" onClick={onRetry} disabled={retrying}>
              {retrying ? 'Запускаю…' : 'Повторить'}
            </Button>
          ) : null}
        </div>
      </div>

      {/* A job in flight draws its progress on the row's own edge: the log reads as a log
          without every entry having to be opened to see whether it moved. */}
      {running ? (
        <div
          className="pointer-events-none absolute inset-x-0 bottom-0 h-0.5 bg-rule"
          aria-hidden="true"
        >
          <div
            className="h-full bg-ink transition-[width] duration-500 ease-out-quick"
            style={{ width: `${percent}%` }}
          />
        </div>
      ) : null}

      {open ? (
        <div id={panel} className="space-y-3 border-t border-rule/70 px-4 py-3">
          <JobDetail job={job} />
        </div>
      ) : null}
    </li>
  )
}

/**
 * What the entry holds when it is opened: the verdict, the files that failed, what came
 * out, and the machinery — in that order, because that is the order the questions come in.
 */
function JobDetail({ job }: { job: JobStatus }) {
  const duration = formatDuration(job.started_at, job.finished_at)
  const eta = etaLabel(job)
  return (
    <>
      {isRunning(job) ? (
        <>
          <Progress done={job.processed} total={job.total} />
          {/* The badge already says «идёт», the bar already counts: the word stays for a
              screen reader, which hears a change, not a colour. */}
          <p role="status" className="sr-only">
            Обрабатываю…
          </p>
          {eta ? <p className="text-caption text-ink-faint">{eta}</p> : null}
        </>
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
                  className="inline-flex min-h-11 min-w-0 items-center truncate text-small font-medium text-ink underline-offset-4 can-hover:underline can-hover:decoration-marker can-hover:decoration-2 md:min-h-8"
                  // The name is what the row cuts, so the name is what the tooltip restores.
                  title={name}
                >
                  {name}
                </Link>
                <span className="numeric font-mono text-caption text-ink-faint">
                  {pageLabel(0, Math.max(0, report.pages - 1))}
                </span>
              </li>
            )
          })}
        </ul>
      ) : job.targets.length > 0 && job.failures.length === 0 ? (
        <div className="space-y-1.5 border border-rule p-3">
          <p className="rule-label">Документы ({job.targets.length})</p>
          <ul className="space-y-1">
            {job.targets.map((target) => (
              <li key={target} className="truncate font-mono text-small text-ink" title={target}>
                {fileLabel(target)}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {/* No second disclosure here: the row already opened, and a chevron inside an
          opened panel asks the reader to unfold the same job twice. What was hidden behind
          it — the machinery, and the plugin's own words for a failure — is one quiet list,
          always there, under the sentence that matters. */}
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 border-t border-rule pt-2 text-caption">
        {job.error ? (
          <>
            <dt className="text-ink-faint">причина</dt>
            <dd className="min-w-0 space-y-0.5">
              {/* One cause, one place: the sentence is the account, and the plugin's own
                  line appears under it only when the sentence could not say more than
                  "it failed". */}
              <p className="text-rust">{jobFailure(job.error)}</p>
              {jobFailure(job.error) === JOB_FAILURE ? (
                <p className="break-all font-mono text-caption text-ink-faint">{job.error}</p>
              ) : null}
            </dd>
          </>
        ) : null}
        {/* One file's name is the row's own name: a list of one is the same string twice. */}
        {job.failures.length > 0 && job.targets.length > 1 ? (
          <>
            <dt className="text-ink-faint">не обработано</dt>
            <dd className="min-w-0 space-y-0.5">
              <p className="text-rust">
                {job.failures.length} из {job.targets.length}
              </p>
              <ul className="space-y-0.5">
                {job.failures.map((failure) => (
                  <li
                    key={failure.target}
                    className="truncate text-ink-soft"
                    title={failure.target}
                  >
                    {jobNameLabel({ kind: job.kind, targets: [failure.target] })}
                  </li>
                ))}
              </ul>
            </dd>
          </>
        ) : null}
        {jobStageLabel(job.stage) ? (
          <>
            <dt className="text-ink-faint">этап</dt>
            <dd className="min-w-0 break-words text-ink-soft">{jobStageLabel(job.stage)}</dd>
          </>
        ) : null}
        {/* With one file the row's own name is its name: a third copy is a line that reads
            like information. */}
        {job.current && job.targets.length > 1 ? (
          <>
            <dt className="text-ink-faint">файл</dt>
            <dd className="min-w-0 break-all text-ink-soft" title={job.current}>
              {jobNameLabel({ kind: job.kind, targets: [job.current] })}
            </dd>
          </>
        ) : null}
        {/* One line, not two: "начато" and "закончено" printed the same date twice and left
            the reader to subtract the clock times by hand. */}
        <dt className="text-ink-faint">время</dt>
        <dd className="numeric text-ink-soft">
          {formatDate(job.started_at) || '—'}
          {job.finished_at ? ` → ${formatMoment(job.started_at, job.finished_at)}` : null}
          {duration ? ` · заняло ${duration}` : null}
        </dd>
      </dl>
    </>
  )
}

/**
 * The queue: one entry per job, newest first, opening in place.
 *
 * A job used to open as a card above the page, which meant the log and the thing the log
 * was about lived in two places, and choosing a second job moved the reader's page. An
 * entry that opens where it stands costs neither: the address still says which job is
 * open (`?job=`), and the list keeps its height only for as long as it is read.
 */
export function JobList({
  jobs,
  isPending,
  isError,
  error,
  onRetryList,
  openId,
  onToggle,
  onCancel,
  onRetry,
  onRetryAllFailed,
  onClearFinished,
  hasDismissed,
  onResetDismissed,
  cancelling,
  retrying,
  notice,
}: {
  jobs: readonly JobStatus[]
  isPending: boolean
  isError: boolean
  error: unknown
  onRetryList: () => void
  openId: string | null
  onToggle: (jobId: string) => void
  onCancel: (job: JobStatus) => void
  onRetry: (job: JobStatus) => void
  onRetryAllFailed?: () => void
  onClearFinished?: () => void
  hasDismissed?: boolean
  onResetDismissed?: () => void
  cancelling: boolean
  retrying: boolean
  /** A failure of the list's own actions — stopping, retrying — belongs under the list. */
  notice?: ReactNode
}) {
  const running = jobs.filter(isRunning).length
  const failedJobs = jobs.filter((job) => job.state === 'failed')
  const finishedJobs = jobs.filter((job) => job.state === 'done' || job.state === 'cancelled')
  // One entry needs no census, and a finished one needs no running count: «завершено: N»
  // counted a list the reader can count, and it is not the question the screen answers.
  const scope = jobs.length < 2 || running === 0 ? null : `в работе: ${running}`

  return (
    <Card
      title="Очередь"
      subtitle={scope ? <span className="numeric">{scope}</span> : null}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          {failedJobs.length > 0 && onRetryAllFailed ? (
            <Button variant="secondary" size="sm" onClick={onRetryAllFailed} disabled={retrying}>
              Повторить ошибки ({failedJobs.length})
            </Button>
          ) : null}
          {finishedJobs.length > 0 && onClearFinished ? (
            <Button variant="ghost" size="sm" onClick={onClearFinished} title="Скрыть завершённые задания">
              Очистить завершённые
            </Button>
          ) : null}
          {hasDismissed && onResetDismissed ? (
            <Button variant="ghost" size="sm" onClick={onResetDismissed}>
              Показать все
            </Button>
          ) : null}
        </div>
      }
    >
      {isPending ? (
        <div className="px-4 py-4">
          <Skeleton rows={3} />
        </div>
      ) : null}
      {isError ? (
        <div className="px-4 py-4">
          <ErrorNotice error={error} title="Список не загрузился" onRetry={onRetryList} />
        </div>
      ) : null}
      {jobs.length > 0 ? (
        <ul className="divide-y divide-rule">
          {jobs.map((job) => (
            <JobRow
              key={job.job_id}
              job={job}
              open={job.job_id === openId}
              onToggle={() => onToggle(job.job_id)}
              onCancel={() => onCancel(job)}
              onRetry={() => onRetry(job)}
              cancelling={cancelling}
              retrying={retrying}
            />
          ))}
        </ul>
      ) : null}
      {notice ? <div className="space-y-3 border-t border-rule px-4 py-3">{notice}</div> : null}
    </Card>
  )
}
