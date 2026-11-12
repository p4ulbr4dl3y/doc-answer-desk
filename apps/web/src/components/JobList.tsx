import type { ReactNode } from 'react'

import type { JobStatus } from '@/api/types'
import { isRunning } from '@/lib/jobs'

import { JobRow } from './JobRow'
import type { JobRowProps } from './JobRow'
import type { JobFileActions } from './JobFiles'
import { Button, Card, ErrorNotice, Skeleton } from './ui'

export { JobRow }
export type { JobRowProps }

export type JobListProps = {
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
  files?: JobFileActions
  notice?: ReactNode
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
  files,
  notice,
}: JobListProps) {
  const running = jobs.filter(isRunning).length
  const failedJobs = jobs.filter((job) => job.state === 'failed')
  const finishedJobs = jobs.filter((job) => job.state === 'done' || job.state === 'cancelled')
  const scope = jobs.length < 2 || running === 0 ? null : `в работе: ${running}`

  return (
    <Card
      title="Очередь"
      subtitle={scope ? <span className="numeric font-mono">{scope}</span> : null}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          {failedJobs.length > 0 && onRetryAllFailed ? (
            <Button variant="secondary" size="sm" onClick={onRetryAllFailed} disabled={retrying}>
              {retrying ? 'Запускаю…' : `Повторить ошибки (${failedJobs.length})`}
            </Button>
          ) : null}
          {finishedJobs.length > 0 && onClearFinished ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={onClearFinished}
              title="Скрыть завершённые задания"
            >
              Очистить завершённые
            </Button>
          ) : null}
          {hasDismissed && onResetDismissed ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={onResetDismissed}
              title="Показать скрытые задания"
            >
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
      ) : isError ? (
        <div className="px-4 py-4">
          <ErrorNotice error={error} title="Список не загрузился" onRetry={onRetryList} />
        </div>
      ) : jobs.length === 0 ? (
        <div className="px-4 py-8 text-center text-caption text-ink-faint">
          {hasDismissed
            ? 'Завершённые задания скрыты.'
            : 'Очередь пуста: ничего не обрабатывается.'}
        </div>
      ) : (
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
              files={files}
            />
          ))}
        </ul>
      )}
      {notice ? <div className="space-y-3 border-t border-rule px-4 py-3">{notice}</div> : null}
    </Card>
  )
}
