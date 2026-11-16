import { Link } from '@tanstack/react-router'
import { useId } from 'react'

import type { JobStatus } from '@/api/types'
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
  jobTargetLabels,
  pageLabel,
} from '@/lib/format'
import { etaLabel, isRetryable, isRunning, jobKindNote, jobTone } from '@/lib/jobs'
import { readingCountsLabel } from '@/lib/reading'
import { listsFiles } from '@/lib/jobUnits'

import { type JobFileActions, JobFiles } from './JobFiles'
import { Badge, Button, Progress } from './ui'

export type JobRowProps = {
  job: JobStatus
  open: boolean
  onToggle: () => void
  onCancel: () => void
  onRetry: () => void
  cancelling: boolean
  retrying: boolean
  /** What the card may do to one of its files; without it the files are read-only. */
  files?: JobFileActions
}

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
  files,
}: JobRowProps) {
  const panel = useId()
  const targetLabels = jobTargetLabels(job)
  const running = isRunning(job)
  const stageNote = running && job.stage ? jobStageLabel(job.stage) : ''
  const percent =
    job.total && job.total > 0 ? Math.min(100, Math.round((job.processed / job.total) * 100)) : 0
  const count =
    job.total === null
      ? job.processed > 0
        ? `${job.processed} обработано`
        : ''
      : `${job.processed} из ${job.total}`

  return (
    <li className="group relative">
      <div className="row-lift relative flex flex-wrap items-start gap-x-3 gap-y-2 px-4 py-3">
        <button
          type="button"
          onClick={onToggle}
          aria-expanded={open}
          aria-controls={panel}
          className="group/btn flex min-w-0 flex-1 basis-44 items-start gap-2 rounded-control text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink"
        >
          {/* The row is a log entry and a disclosure at once: the chevron is what says so,
              in the place a `details` element would put it. */}
          <svg
            viewBox="0 0 24 24"
            aria-hidden="true"
            className={`mt-1 size-3 shrink-0 text-ink-faint transition-transform duration-150 ease-out-quick group-hover/btn:text-ink ${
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
              title={job.targets.join('\n') || undefined}
              className={`line-clamp-2 block break-words text-small text-ink ${
                job.targets.length >= 2 ? 'font-sans font-medium' : 'font-mono'
              }`}
            >
              {jobNameLabel(job)}
            </span>
            {job.targets.length > 1 ? (
              <span
                className={`mt-0.5 flex min-w-0 items-baseline gap-1.5 text-caption text-ink-soft ${
                  job.kind === 'batch' ? 'font-sans' : 'font-mono'
                }`}
                title={targetLabels.join(', ')}
              >
                <span className="truncate" title={targetLabels.join(', ')}>
                  {targetLabels.slice(0, 3).join(', ')}
                </span>
                {job.targets.length > 3 ? (
                  <span className="shrink-0 font-mono text-ink-faint">
                    и ещё {job.targets.length - 3}
                  </span>
                ) : null}
              </span>
            ) : null}
            <span
              className="numeric block truncate font-mono text-caption text-ink-faint"
              title={formatDate(job.created_at) || undefined}
            >
              {[formatWhen(job.created_at), jobKindNote(job), stageNote]
                .filter(Boolean)
                .join(' · ')}
            </span>
          </span>
        </button>

        <div className="ml-auto flex shrink-0 items-center gap-2 pt-0.5">
          {running && count ? (
            <span className="numeric font-mono text-caption text-ink-faint">{count}</span>
          ) : null}
          {running ? (
            <Button variant="quietDanger" size="sm" onClick={onCancel} disabled={cancelling}>
              {cancelling ? 'Останавливаю…' : 'Стоп'}
            </Button>
          ) : job.state === 'queued' || job.state === 'cancelled' ? (
            <span className="rule-label">{jobStateLabel(job.state)}</span>
          ) : (
            <Badge tone={jobTone(job.state)}>{jobStateLabel(job.state)}</Badge>
          )}
          {isRetryable(job) ? (
            <Button variant="ghost" size="sm" onClick={onRetry} disabled={retrying}>
              {retrying ? 'Запускаю…' : job.state === 'cancelled' ? 'Продолжить' : 'Повторить'}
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
          <JobDetail job={job} files={files} />
        </div>
      ) : null}
    </li>
  )
}

/**
 * What the entry holds when it is opened: the verdict, the files that failed, what came
 * out, and the machinery — in that order, because that is the order the questions come in.
 */
function JobDetail({ job, files }: { job: JobStatus; files?: JobFileActions }) {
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

      {listsFiles(job) ? (
        <JobFiles job={job} actions={files} />
      ) : job.documents.length > 0 ? (
        <ul className="divide-y divide-rule">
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
                  className="flex min-h-11 min-w-0 flex-1 items-center text-small font-medium text-ink underline-offset-4 can-hover:underline can-hover:decoration-marker can-hover:decoration-2 focus-visible:underline focus-visible:decoration-marker focus-visible:decoration-2 md:min-h-8"
                  // The name is what the row cuts, so the name is what the tooltip restores.
                  title={name}
                >
                  <span className="truncate" title={name}>
                    {name}
                  </span>
                </Link>
                <span className="numeric font-mono text-caption text-ink-faint">
                  {[pageLabel(0, Math.max(0, report.pages - 1)), readingCountsLabel(report.read)]
                    .filter(Boolean)
                    .join(' · ')}
                </span>
              </li>
            )
          })}
        </ul>
      ) : (job.kind === 'batch' ? job.targets.length > 0 : job.targets.length > 1) ? (
        <div className="space-y-1.5 py-1">
          <p className="rule-label">
            {job.kind === 'batch'
              ? `Документы (${job.targets.length})`
              : `Файлы (${job.targets.length})`}
          </p>
          <ul className="space-y-1">
            {job.targets.map((target, idx) => {
              const docId =
                job.kind === 'batch' && job.batch_action !== 'delete'
                  ? job.batch_ids?.[idx] || target
                  : undefined
              const failed = job.failures.find(
                (f) =>
                  f.target === target ||
                  fileLabel(f.target) === fileLabel(target) ||
                  (docId && f.target === docId),
              )
              const label = job.target_labels?.[idx] || fileLabel(target)
              return (
                <li
                  key={target}
                  className={`flex flex-wrap items-baseline gap-2 text-small ${
                    job.kind === 'batch' ? 'font-sans' : 'font-mono'
                  } ${failed ? 'text-rust' : 'text-ink'}`}
                  title={target}
                >
                  {docId && !failed ? (
                    <Link
                      to="/corpus/$documentId"
                      params={{ documentId: docId }}
                      title={label}
                      className="truncate font-medium text-ink underline-offset-4 can-hover:underline can-hover:decoration-marker can-hover:decoration-2 focus-visible:underline focus-visible:decoration-marker focus-visible:decoration-2"
                    >
                      {label}
                    </Link>
                  ) : (
                    <span className="truncate" title={label}>
                      {label}
                    </span>
                  )}
                  {failed ? (
                    <span className="text-caption font-sans text-rust">
                      ·{' '}
                      {jobFailure(
                        failed.error || job.error || '',
                        failed.error_code || job.error_code,
                      )}
                    </span>
                  ) : null}
                </li>
              )
            })}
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
              <p className="text-rust">{jobFailure(job.error, job.error_code)}</p>
              {jobFailure(job.error, job.error_code) === JOB_FAILURE ? (
                <p className="break-all font-mono text-caption text-ink-faint">{job.error}</p>
              ) : null}
            </dd>
          </>
        ) : null}
        {/* If targets were already listed above, listing the failures again duplicates them.
            Only show "не обработано" when job.documents are shown (so failed files were omitted above). */}
        {!listsFiles(job) &&
        job.documents.length > 0 &&
        job.failures.length > 0 &&
        job.targets.length > 1 ? (
          <>
            <dt className="text-ink-faint">не обработано</dt>
            <dd className="min-w-0 space-y-0.5">
              <p className="numeric font-mono text-rust">
                {job.failures.length} из {job.targets.length}
              </p>
              <ul className="space-y-0.5">
                {job.failures.map((failure) => {
                  const specific =
                    (failure.error || failure.error_code) &&
                    jobFailure(failure.error, failure.error_code) !==
                      jobFailure(job.error || '', job.error_code)
                      ? jobFailure(failure.error, failure.error_code)
                      : null
                  return (
                    <li
                      key={failure.target}
                      className="truncate text-ink-soft"
                      title={failure.target}
                    >
                      <span className="font-mono text-rust">{fileLabel(failure.target)}</span>
                      {specific ? (
                        <span className="text-caption font-sans text-rust"> · {specific}</span>
                      ) : null}
                    </li>
                  )
                })}
              </ul>
            </dd>
          </>
        ) : null}
        {job.stage ? (
          <>
            <dt className="text-ink-faint">шаг</dt>
            <dd className="numeric font-mono text-ink-soft">{jobStageLabel(job.stage)}</dd>
          </>
        ) : null}
        {/* A result is printed when the row is not obvious from the documents alone:
            corpus indexation, deletion, a retry naming its parent. */}
        {jobResultLabel(job) ? (
          <>
            <dt className="text-ink-faint">итог</dt>
            <dd className="text-ink-soft">{jobResultLabel(job)}</dd>
          </>
        ) : null}
        {/* One line, not two: "начато" and "закончено" printed the same date twice and left
            the reader to subtract the clock times by hand. */}
        <dt className="text-ink-faint">время</dt>
        <dd className="numeric font-mono text-ink-soft">
          {formatDate(job.started_at) || '—'}
          {job.finished_at ? ` → ${formatMoment(job.started_at, job.finished_at)}` : null}
          {duration ? ` · заняло ${duration}` : null}
        </dd>
      </dl>
    </>
  )
}
