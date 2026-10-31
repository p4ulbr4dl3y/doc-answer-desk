import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { useMemo, useRef, useState } from 'react'
import type { FormEvent } from 'react'

import {
  can,
  useDeleteDocument,
  useIngest,
  useJob,
  useJobs,
  useMe,
  useScanSources,
  useSources,
  useUpload,
} from '@/api/queries'
import type { JobState, JobStatus, SourceChange } from '@/api/types'
import { Badge, Button, Card, EmptyState, ErrorNotice, Progress, Spinner } from '@/components/ui'
import {
  chunksLabel,
  documentName,
  fileName,
  formatDate,
  formatTime,
  jobStateLabel,
  plural,
  shortId,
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

type Item = { uri: string; name: string }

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

function ChangeRow({ change, tone }: { change: SourceChange; tone: string }) {
  const name = fileName(change.uri) || shortId(change.document_id)
  return (
    <li className="flex flex-wrap items-center justify-between gap-2 py-1">
      <span className="min-w-0 truncate" title={change.uri}>
        {change.document_id ? (
          <Link
            to="/corpus/$documentId"
            params={{ documentId: change.document_id }}
            className="text-sky-900 underline-offset-2 hover:underline"
          >
            {name}
          </Link>
        ) : (
          name
        )}
      </span>
      <span className={`text-xs ${tone}`}>
        {change.state === 'unchanged' ? 'уже в индексе' : ''}
      </span>
    </li>
  )
}

/**
 * Compare the connector with the index and act on the diff.
 *
 * Nothing changes until the operator submits uris; a scan only fetches and hashes. Missing
 * documents are connector entries the index still holds, so deleting them is offered as a
 * separate, confirmed action (ADR-0033).
 */
function ScanCard({ onIngest }: { onIngest: (uris: string[]) => void }) {
  const scan = useScanSources()
  const remove = useDeleteDocument()
  const [confirmRemove, setConfirmRemove] = useState(false)
  const report = scan.data
  const pending = report ? [...report.added, ...report.changed] : []
  const missing = report?.missing ?? []

  async function removeMissing() {
    try {
      for (const change of missing) {
        await remove.mutateAsync(change.document_id)
      }
      setConfirmRemove(false)
      await scan.mutateAsync()
    } catch {
      // Rendered below; the list stays so the rest can be retried.
    }
  }

  return (
    <Card
      title="Сверка с источником"
      actions={
        <Button
          variant="secondary"
          size="sm"
          onClick={() => void scan.mutateAsync()}
          disabled={scan.isPending}
        >
          {scan.isPending ? 'Проверяю…' : 'Проверить'}
        </Button>
      }
    >
      {scan.isError ? (
        <div className="px-4 py-4">
          <ErrorNotice error={scan.error} title="Сверка не удалась" />
        </div>
      ) : null}

      {report ? (
        <div className="space-y-3 px-4 py-3 text-sm">
          <div className="flex flex-wrap gap-2">
            <Badge tone="neutral">новых: {report.added.length}</Badge>
            <Badge tone="amber">изменено: {report.changed.length}</Badge>
            <Badge tone="green">без изменений: {report.unchanged.length}</Badge>
            {missing.length > 0 ? <Badge tone="red">пропало: {missing.length}</Badge> : null}
          </div>

          {pending.length > 0 ? (
            <>
              <ul className="divide-y divide-neutral-100">
                {pending.map((change) => (
                  <ChangeRow
                    key={`${change.state}:${change.uri}`}
                    change={change}
                    tone="text-neutral-500"
                  />
                ))}
              </ul>
              <Button
                onClick={() => onIngest(pending.map((change) => change.uri))}
                disabled={remove.isPending}
              >
                Индексировать новые и изменённые ({pending.length})
              </Button>
            </>
          ) : (
            <p className="text-neutral-600">Новых и изменённых файлов нет.</p>
          )}

          {missing.length > 0 ? (
            <div className="space-y-2 rounded-md border border-red-200 bg-red-50 px-3 py-2">
              <p className="text-xs text-red-800">
                Эти документы ещё в индексе, но коннектор их больше не находит.
              </p>
              <ul className="divide-y divide-red-100">
                {missing.map((change) => (
                  <ChangeRow key={`missing:${change.uri}`} change={change} tone="text-red-700" />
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
            </div>
          ) : null}

          {remove.isError ? (
            <ErrorNotice error={remove.error} title="Документ не удалился" />
          ) : null}
        </div>
      ) : (
        <p className="px-4 py-3 text-sm text-neutral-600">
          Проверка ничего не меняет: она сравнивает файлы коннектора с тем, что уже в индексе.
        </p>
      )}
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
  const [confirmAll, setConfirmAll] = useState(false)

  const available = useMemo(() => sources.data?.sources ?? [], [sources.data])

  // A connector source is a path: the list shows its file name and keeps the full path.
  const items = useMemo<Item[]>(
    () =>
      available.map((source) => ({ uri: source.uri, name: fileName(source.uri) || source.uri })),
    [available],
  )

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

      <UploadCard onAccepted={(jobId) => void navigate({ to: '/queue', search: { job: jobId } })} />

      <ScanCard onIngest={(uris) => void run(uris)} />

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
            <ul className="divide-y divide-neutral-100">
              {items.map(({ uri, name }) => (
                <li key={uri}>
                  <label className="flex min-h-12 cursor-pointer items-center gap-3 px-4 py-2 text-sm hover:bg-neutral-50">
                    <input
                      type="checkbox"
                      checked={picked.includes(uri)}
                      onChange={() => toggle(uri)}
                      aria-label={`${name}, ${uri}`}
                      className="size-5 shrink-0 rounded border-neutral-300"
                    />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate font-medium text-neutral-900">{name}</span>
                      <span className="block truncate font-mono text-[11px] text-neutral-400">
                        {uri}
                      </span>
                    </span>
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
