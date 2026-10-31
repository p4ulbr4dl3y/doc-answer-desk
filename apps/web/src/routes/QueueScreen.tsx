import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { useState } from 'react'

import { can, useIngest, useJob, useJobs, useMe, useSources } from '@/api/queries'
import type { JobState, JobStatus } from '@/api/types'
import { Badge, Button, Card, EmptyState, ErrorNotice, Progress, Spinner } from '@/components/ui'
import { chunksLabel, documentName, formatDate, jobStateLabel, shortId } from '@/lib/format'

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
  }
}

function JobCard({ job }: { job: JobStatus }) {
  return (
    <Card
      title={
        <span>
          Задание <span className="font-mono">{job.job_id}</span>
        </span>
      }
      actions={<Badge tone={jobTone(job.state)}>{jobStateLabel(job.state)}</Badge>}
    >
      <div className="space-y-3 px-4 py-3">
        <Progress done={job.processed} total={job.total} />
        <dl className="grid gap-1 text-xs text-neutral-600 sm:grid-cols-3">
          <div>
            <dt className="text-neutral-500">создано</dt>
            <dd>{formatDate(job.created_at)}</dd>
          </div>
          <div>
            <dt className="text-neutral-500">начато</dt>
            <dd>{formatDate(job.started_at)}</dd>
          </div>
          <div>
            <dt className="text-neutral-500">закончено</dt>
            <dd>{formatDate(job.finished_at)}</dd>
          </div>
        </dl>

        {job.error ? (
          <p className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
            {job.error}
          </p>
        ) : null}

        {job.documents.length > 0 ? (
          <ul className="divide-y divide-neutral-100 rounded-md border border-neutral-200">
            {job.documents.map((report) => (
              <li
                key={report.document_id}
                className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-sm"
              >
                <Link
                  to="/corpus/$documentId"
                  params={{ documentId: report.document_id }}
                  className="min-w-0 truncate font-medium text-sky-900 underline-offset-2 hover:underline"
                  title={documentName(report.source, report.document_id)}
                >
                  {documentName(report.source, report.document_id)}
                </Link>
                <span className="text-xs text-neutral-500">
                  {report.pages} стр. · {chunksLabel(report.chunks)}
                </span>
              </li>
            ))}
          </ul>
        ) : null}
      </div>
    </Card>
  )
}

export function QueueScreen() {
  const me = useMe()
  const search = useSearch({ from: '/queue' })
  const navigate = useNavigate()
  const allowed = can(me.data, 'ingest')

  const sources = useSources(allowed)
  const jobs = useJobs(allowed)
  const selectedJob = useJob(search.job, allowed)
  const ingest = useIngest()
  const [picked, setPicked] = useState<string[]>([])

  const available = sources.data?.sources ?? []

  function toggle(uri: string) {
    setPicked((current) =>
      current.includes(uri) ? current.filter((value) => value !== uri) : [...current, uri],
    )
  }

  async function run(uris: string[]) {
    if (ingest.isPending || !allowed) return
    try {
      const accepted = await ingest.mutateAsync(uris)
      setPicked([])
      await navigate({ to: '/queue', search: { job: accepted.job_id } })
    } catch {
      // Rendered below; the selection stays so it can be retried.
    }
  }

  if (!allowed) {
    return (
      <div className="space-y-4">
        <h1 className="text-2xl font-semibold tracking-tight">Индексация</h1>
        <Card>
          <EmptyState title="Нет права ingest">
            Этот токен не может запускать индексацию. Права перечислены в настройках.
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
          Запрос только ставит задание в очередь; страница опрашивает прогресс, пока задание не
          завершится.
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

      <Card title="Источники коннектора" actions={<Badge>{available.length}</Badge>}>
        {sources.isPending ? (
          <div className="px-4 py-6">
            <Spinner label="Загружаю источники…" />
          </div>
        ) : null}

        {sources.isError ? (
          <div className="px-4 py-4">
            <ErrorNotice
              error={sources.error}
              title="Источники не загрузились"
              onRetry={() => void sources.refetch()}
            />
          </div>
        ) : null}

        {sources.data ? (
          available.length === 0 ? (
            <EmptyState title="Коннектор ничего не нашёл">
              Индексировать нечего: коннектор не вернул ни одного источника.
            </EmptyState>
          ) : (
            <ul className="divide-y divide-neutral-100">
              {available.map((source) => (
                <li key={source.uri}>
                  <label className="flex cursor-pointer items-center gap-3 px-4 py-2.5 text-sm hover:bg-neutral-50">
                    <input
                      type="checkbox"
                      checked={picked.includes(source.uri)}
                      onChange={() => toggle(source.uri)}
                      className="size-4 rounded border-neutral-300"
                    />
                    <span className="min-w-0 break-all font-mono text-xs">{source.uri}</span>
                  </label>
                </li>
              ))}
            </ul>
          )
        ) : null}

        <footer className="flex flex-wrap items-center gap-2 border-t border-neutral-200 px-4 py-3">
          <Button
            onClick={() => void run(picked)}
            disabled={picked.length === 0 || ingest.isPending}
          >
            {ingest.isPending ? 'Ставлю в очередь…' : `Индексировать выбранные (${picked.length})`}
          </Button>
          <Button variant="secondary" onClick={() => void run([])} disabled={ingest.isPending}>
            Индексировать всё
          </Button>
          {available.length > 0 ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={() =>
                setPicked(
                  picked.length === available.length ? [] : available.map((source) => source.uri),
                )
              }
            >
              {picked.length === available.length ? 'Снять выбор' : 'Выбрать все'}
            </Button>
          ) : null}
        </footer>
      </Card>

      {ingest.isError ? <ErrorNotice error={ingest.error} title="Задание не создано" /> : null}

      <Card
        title="Задания"
        actions={jobs.isFetching && !jobs.isPending ? <Spinner label="Опрашиваю…" /> : null}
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
                      className={`flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 text-sm ${
                        active ? 'bg-amber-50' : 'hover:bg-neutral-50'
                      }`}
                    >
                      <span className="flex items-center gap-2">
                        <span className="font-mono text-xs">{shortId(job.job_id, 12)}</span>
                        <Badge tone={jobTone(job.state)}>{jobStateLabel(job.state)}</Badge>
                      </span>
                      <span className="text-xs text-neutral-500">
                        {job.total === null
                          ? `${job.processed} обработано`
                          : `${job.processed} из ${job.total}`}{' '}
                        · {formatDate(job.created_at)}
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
