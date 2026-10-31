import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { useMemo, useState } from 'react'

import { can, useIngest, useJob, useJobs, useMe, useSources } from '@/api/queries'
import type { JobState, JobStatus } from '@/api/types'
import { Badge, Button, Card, EmptyState, ErrorNotice, Progress, Spinner } from '@/components/ui'
import {
  chunksLabel,
  formatDate,
  formatTime,
  jobStateLabel,
  plural,
  sourceInfo,
} from '@/lib/format'
import type { SourceInfo as SourceName } from '@/lib/format'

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
              const info = sourceInfo(report.source, report.document_id)
              return (
                <li
                  key={report.document_id}
                  className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-sm"
                >
                  <Link
                    to="/corpus/$documentId"
                    params={{ documentId: report.document_id }}
                    className="min-w-0 truncate font-medium text-sky-900 underline-offset-2 hover:underline"
                    title={info.file}
                  >
                    {info.title}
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

type Item = { uri: string; info: SourceName }
type Group = { key: string; label: string; items: Item[] }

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
  const [confirmAll, setConfirmAll] = useState(false)

  const available = useMemo(() => sources.data?.sources ?? [], [sources.data])

  const groups = useMemo<Group[]>(() => {
    const map = new Map<string, Group>()
    for (const source of available) {
      const info = sourceInfo(source.uri, source.uri)
      const key = info.category || 'other'
      const group = map.get(key) ?? {
        key,
        label: info.categoryLabel || 'Другие документы',
        items: [],
      }
      group.items.push({ uri: source.uri, info })
      map.set(key, group)
    }
    return [...map.values()].sort((a, b) => a.label.localeCompare(b.label, 'ru'))
  }, [available])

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
      setConfirmAll(false)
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

      <Card
        title="Документы к индексации"
        actions={
          <span className="text-xs text-neutral-500">
            выбрано {picked.length} из {available.length}
          </span>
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

        {sources.data ? (
          available.length === 0 ? (
            <EmptyState title="Документов нет">
              Коннектор не нашёл ни одного файла для индексации.
            </EmptyState>
          ) : (
            <div className="divide-y divide-neutral-100">
              {groups.map((group) => (
                <section key={group.key} className="py-1">
                  <h3 className="px-4 pb-1 pt-2 text-xs font-medium uppercase tracking-wide text-neutral-500">
                    {group.label} <span className="text-neutral-400">{group.items.length}</span>
                  </h3>
                  <ul>
                    {group.items.map(({ uri, info }) => (
                      <li key={uri}>
                        <label className="flex min-h-12 cursor-pointer items-center gap-3 px-4 py-2 text-sm hover:bg-neutral-50">
                          <input
                            type="checkbox"
                            checked={picked.includes(uri)}
                            onChange={() => toggle(uri)}
                            aria-label={`${info.title}, ${info.file}`}
                            className="size-5 shrink-0 rounded border-neutral-300"
                          />
                          <span className="min-w-0 flex-1">
                            <span className="block truncate font-medium text-neutral-900">
                              {info.title}
                            </span>
                            <span className="block truncate font-mono text-[11px] text-neutral-400">
                              {info.file}
                            </span>
                          </span>
                        </label>
                      </li>
                    ))}
                  </ul>
                </section>
              ))}
            </div>
          )
        ) : null}

        <footer className="flex flex-wrap items-center gap-2 border-t border-neutral-200 px-4 py-3">
          <Button
            onClick={() => void run(picked)}
            disabled={picked.length === 0 || ingest.isPending}
          >
            {ingest.isPending ? 'Ставлю в очередь…' : `Индексировать выбранные (${picked.length})`}
          </Button>
          {confirmAll ? (
            <Button
              variant="danger"
              onClick={() => void run([])}
              disabled={ingest.isPending}
              onBlur={() => setConfirmAll(false)}
            >
              Точно всё? Нажмите ещё раз
            </Button>
          ) : (
            <Button
              variant="secondary"
              onClick={() => setConfirmAll(true)}
              disabled={ingest.isPending || available.length === 0}
            >
              Индексировать всё ({available.length})
            </Button>
          )}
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
