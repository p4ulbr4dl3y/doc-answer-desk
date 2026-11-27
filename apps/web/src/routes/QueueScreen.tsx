import { useQueryClient } from '@tanstack/react-query'
import { useNavigate, useSearch } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'

import {
  can,
  queryKeys,
  useCancelJob,
  useIngest,
  useJob,
  useJobs,
  useMe,
  useRetryJob,
  useSources,
} from '@/api/queries'
import type { JobStatus } from '@/api/types'
import { JobList } from '@/components/JobList'
import { SourceLine } from '@/components/SourceLine'
import { DraftList, UploadButton } from '@/components/Uploads'
import { Button, EmptyState, ErrorNotice, PageHeader, Spinner } from '@/components/ui'
import { ApiError, isConfigError } from '@/lib/errors'
import { formatBytes } from '@/lib/format'
import { MAX_UPLOAD_BYTES, sourceDrafts, uploadFormats } from '@/lib/upload'
import { usePageTitle } from '@/hooks/usePageTitle'
import { usePageDrop, useUploads } from '@/hooks/uploads'
import { useDismissedJobs } from './queue/useDismissedJobs'
import { useJobFiles } from './queue/useJobFiles'

function isSettled(state: JobStatus['state'] | undefined): boolean {
  return state === 'done' || state === 'partial' || state === 'failed' || state === 'cancelled'
}

/**
 * The queue, and the ways in.
 *
 * The screen used to be three screens stacked: a drop frame as tall as a card, ninety-seven
 * pre-ticked checkboxes for a folder nobody was choosing from, and the log at the bottom.
 * Now the log is the page, adding a file is a button (the whole page is the drop target),
 * and the folder is one line that opens its list only when the choice is unusual. The
 * question this screen answers is "what is happening with my documents", and it answers
 * it first.
 */
export function QueueScreen() {
  usePageTitle('Загрузка документов')
  const me = useMe()
  const search = useSearch({ from: '/queue' })
  const navigate = useNavigate()
  const client = useQueryClient()
  const allowed = can(me.data, 'ingest')

  const jobs = useJobs(allowed, true)
  const sources = useSources()
  // No connector stage in the pipeline is a way to deploy this, not a fault: nothing to
  // show, nothing to report. A connector that exists and fails still gets its line.
  const hasFolder =
    !isConfigError(sources.error) && (sources.isError || (sources.data?.sources.length ?? 0) > 0)

  const openId = search.job ?? null
  const rows = useMemo(() => jobs.data?.jobs ?? [], [jobs.data])
  const known = rows.some((job) => job.job_id === openId)
  // The list is the queue; a job it no longer holds (an old link, a restarted server) is
  // fetched by id rather than dropped.
  const deepLinked = useJob(openId && !known ? openId : undefined, allowed)
  const list = useMemo(() => {
    const extra = deepLinked.data
    const all = extra && !known ? [...rows, extra] : rows
    // Newest first, and two jobs started in the same second keep one order: a comparator
    // that answers `-1` for equal timestamps reshuffles the rows on every refetch, and a
    // queue that reorders itself while it runs reads as progress that moved.
    return [...all].sort(
      (a, b) => b.created_at.localeCompare(a.created_at) || a.job_id.localeCompare(b.job_id),
    )
  }, [rows, deepLinked.data, known])

  const cancelJob = useCancelJob()
  const retryJob = useRetryJob()
  const ingest = useIngest()

  const dismissed = useDismissedJobs(jobs.data?.jobs)
  const dismissedIds = dismissed.ids
  const openJob = (jobId: string) => {
    void navigate({ to: '/queue', search: { job: jobId } })
  }
  const uploads = useUploads({ onAccepted: openJob })
  const files = useJobFiles(openJob)
  const dragging = usePageDrop(uploads.add)
  const heldSources = useMemo(
    () => sourceDrafts(uploads.drafts).map((draft) => draft.uri),
    [uploads.drafts],
  )

  const visibleList = useMemo(
    () => list.filter((job) => !dismissedIds.includes(job.job_id)),
    [list, dismissedIds],
  )

  async function retryAllFailed() {
    const failed = list.filter((job) => job.state === 'failed')
    await Promise.allSettled(failed.map((job) => retryJob.mutateAsync(job.job_id)))
  }

  function clearFinished() {
    const finished = list.filter((job) => job.state === 'done' || job.state === 'cancelled')
    dismissed.hide(finished.map((job) => job.job_id))
  }

  const open = list.find((job) => job.job_id === openId)
  // An old `?job=` link that the server has forgotten is not a transient failure: retrying
  // the same address can only fail again. The way out is the queue without that id.
  const missingJob = deepLinked.error instanceof ApiError && deepLinked.error.status === 404
  const settled = isSettled(open?.state)
  useEffect(() => {
    if (!settled) return
    // A settled job changed what the index holds - even a cancelled one may have written
    // the documents it finished - so the corpus and the folder are stale.
    void client.invalidateQueries({ queryKey: queryKeys.sources })
    void client.invalidateQueries({ queryKey: ['documents'] })
  }, [client, settled])

  // A conflict from the previous job must not follow the reader to the next one.
  const resetCancel = cancelJob.reset
  const resetRetry = retryJob.reset
  useEffect(() => {
    resetCancel()
    resetRetry()
  }, [openId, resetCancel, resetRetry])

  async function stopJob(job: JobStatus) {
    try {
      await cancelJob.mutateAsync(job.job_id)
    } catch {
      // Rendered under the list: the job may have finished a moment ago.
    }
  }

  async function retryFailed(job: JobStatus) {
    try {
      const child = await retryJob.mutateAsync(job.job_id)
      openJob(child.job_id)
    } catch {
      // Rendered under the list. A 409 means another retry won the race.
    }
  }

  const retryError =
    retryJob.error instanceof ApiError &&
    retryJob.error.status === 409 &&
    retryJob.error.code !== 'JobConflict'
      ? 'Повтор уже запущен. Обновите очередь.'
      : retryJob.error

  if (!allowed) {
    return (
      <div className="mx-auto flex w-full max-w-3xl flex-col gap-5">
        <PageHeader title="Загрузка документов" />
        <EmptyState title="Загрузка недоступна" align="start">
          Ваш доступ не включает загрузку документов. Задать вопросы по уже загруженным можно в
          чате.
        </EmptyState>
      </div>
    )
  }

  // Nothing has happened here yet: no log, no folder, no chosen files. Then the screen is
  // one invitation, in the middle, rather than a bench with nothing on it.
  const firstRun = jobs.isSuccess && list.length === 0 && !hasFolder && uploads.drafts.length === 0
  const showQueue = list.length > 0 || jobs.isPending || jobs.isError

  return (
    <div
      className={`mx-auto flex w-full max-w-3xl flex-col gap-5 ${
        firstRun ? 'justify-center max-md:min-h-[calc(100dvh-12rem)] md:flex-1' : ''
      }`}
    >
      <PageHeader
        title="Загрузка документов"
        actions={
          <UploadButton
            uploads={uploads}
            variant={firstRun ? 'primary' : 'secondary'}
            className="max-md:w-full"
          />
        }
      />

      <DraftList uploads={uploads} />

      {uploads.rejected ? (
        <p role="status" className="text-caption text-rust">
          {uploads.rejected}
        </p>
      ) : null}

      {firstRun ? (
        <div className="flex flex-col items-center gap-3 py-8 text-center">
          <svg
            viewBox="0 0 24 24"
            aria-hidden="true"
            className="size-7 text-ink-faint"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.4"
          >
            <path d="M6 3.5h7l4 4v13H6z" strokeLinejoin="round" />
            <path d="M13 3.5V8h4" strokeLinejoin="round" />
            <path d="M12 17v-5m0 0-2 2m2-2 2 2" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <p className="text-body text-ink">Перетащите файлы в любое место страницы</p>
          <p className="text-caption text-ink-faint">
            Или вставьте скриншот. Подойдут {uploadFormats()} — до {formatBytes(MAX_UPLOAD_BYTES)}{' '}
            каждый
          </p>
        </div>
      ) : null}

      {hasFolder ? (
        <SourceLine
          onAccepted={openJob}
          onPick={uploads.addSources}
          held={heldSources}
          emphasis={uploads.drafts.length === 0}
        />
      ) : null}

      {showQueue ? (
        <JobList
          jobs={visibleList}
          isPending={jobs.isPending}
          isError={jobs.isError}
          error={jobs.error}
          onRetryList={() => void jobs.refetch()}
          openId={openId}
          onToggle={(jobId) =>
            void navigate({ to: '/queue', search: openId === jobId ? {} : { job: jobId } })
          }
          onCancel={(job) => void stopJob(job)}
          onRetry={(job) => void retryFailed(job)}
          onRetryAllFailed={() => void retryAllFailed()}
          onClearFinished={clearFinished}
          hasDismissed={dismissedIds.length > 0}
          onResetDismissed={dismissed.showAll}
          cancelling={cancelJob.isPending}
          retrying={retryJob.isPending}
          files={files}
          notice={
            <>
              {cancelJob.isError ? (
                <ErrorNotice
                  error={cancelJob.error}
                  title="Не удалось остановить"
                  onRetry={() => open && void stopJob(open)}
                />
              ) : null}
              {retryJob.isError ? (
                <ErrorNotice
                  error={retryError}
                  title="Не удалось повторить"
                  onRetry={() => open && void retryFailed(open)}
                />
              ) : null}
              {ingest.isError ? (
                <ErrorNotice error={ingest.error} title="Не удалось начать обработку" />
              ) : null}
            </>
          }
        />
      ) : null}

      {/* The screen exists to answer "is anything running?", and an empty queue where the
          list would be says nothing at all: a reader who has just added files cannot tell a
          finished queue from one that never loaded. The verdict stands on the page — an
          empty list is not a card — and only where the screen has other content, because
          the first run already answers it in the middle. */}
      {!showQueue && !firstRun ? (
        <p className="text-caption text-ink-faint">Очередь пуста: ничего не обрабатывается.</p>
      ) : null}

      {openId && !open && deepLinked.isPending ? <Spinner label="Загружаю сведения…" /> : null}
      {openId && !open && deepLinked.isError ? (
        missingJob ? (
          <div className="space-y-3">
            <ErrorNotice error={deepLinked.error} title="Задание не найдено" />
            <Button
              variant="secondary"
              size="sm"
              onClick={() => void navigate({ to: '/queue', search: {} })}
            >
              К очереди
            </Button>
          </div>
        ) : (
          <ErrorNotice
            error={deepLinked.error}
            title="Не удалось загрузить сведения"
            onRetry={() => void deepLinked.refetch()}
          />
        )
      ) : null}

      {dragging ? (
        <div className="pointer-events-none fixed inset-0 z-40 flex bg-paper/85 p-3">
          {/* The frame is the whole listening area, so the frame is the page: a dashed badge
              in the middle promised less than `usePageDrop` answers to. */}
          <div className="flex w-full flex-col items-center justify-center gap-2 rounded-panel border border-dashed border-marker/60 px-6 text-center">
            <p className="text-body font-medium text-ink">Отпустите файлы</p>
            <p className="text-caption text-ink-faint">
              Они встанут в очередь здесь, ничего не отправится без нажатия
            </p>
          </div>
        </div>
      ) : null}
    </div>
  )
}
