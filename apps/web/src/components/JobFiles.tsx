import { Link } from '@tanstack/react-router'
import { useState } from 'react'

import type { JobStatus } from '@/api/types'
import { fileLabel, jobStageLabel, pageLabel } from '@/lib/format'
import { type JobUnit, jobUnits, unitFailure, unitStanding } from '@/lib/jobUnits'
import { readingCountsLabel } from '@/lib/reading'
import { BOUNDS } from '@/lib/wire'

import { Button, CloseButton, ErrorNotice } from './ui'

/** What a card may do to one of its files; the screen owns the requests. */
export type JobFileActions = {
  skip: (jobId: string, index: number) => void
  retry: (jobId: string, index: number) => void
  /** Resolves to whether the name was saved, so the field closes only on success. */
  rename: (jobId: string, index: number, title: string) => Promise<boolean>
  /** The file a skip or a retry is in flight for. */
  busy: { jobId: string; index: number } | null
  renaming: boolean
  error: unknown
}

const TONE = {
  quiet: 'text-ink-faint',
  live: 'text-ink',
  good: 'text-jade',
  bad: 'text-rust',
} as const

/**
 * The files of one job, each with where it stands and the one thing that can be done to it.
 *
 * After «Загрузить» a mistake used to cost the whole job: stop it, add everything again,
 * type the names again. Here a file that has not started is taken back or renamed where it
 * stands, the one being read is skipped, and one that failed is read again alone (ADR-0092).
 * A file that was read is a document: it is opened here and removed in the corpus.
 */
export function JobFiles({ job, actions }: { job: JobStatus; actions?: JobFileActions }) {
  const units = jobUnits(job)
  const [editing, setEditing] = useState<number | null>(null)
  const kept = units.filter((unit) => unit.state !== 'skipped').length
  return (
    <div className="space-y-1.5 py-1">
      <p className="rule-label">
        Файлы ({kept}
        {kept < units.length ? `, убрано ${units.length - kept}` : ''})
      </p>
      <ul className="divide-y divide-rule/70">
        {units.map((unit) => (
          <FileRow
            key={unit.index}
            job={job}
            unit={unit}
            actions={actions}
            editing={editing === unit.index}
            onEdit={(on) => setEditing(on ? unit.index : null)}
          />
        ))}
      </ul>
      {actions?.error ? (
        <ErrorNotice error={fileError(actions.error)} title="Не получилось" />
      ) : null}
    </div>
  )
}

/** A 409 here always means one thing: the file moved on while the reader was deciding. */
function fileError(error: unknown): unknown {
  const status = (error as { status?: number } | null)?.status
  return status === 409
    ? 'Файл уже в работе или обработан — изменить его здесь нельзя. Обновите очередь.'
    : error
}

function FileRow({
  job,
  unit,
  actions,
  editing,
  onEdit,
}: {
  job: JobStatus
  unit: JobUnit
  actions?: JobFileActions
  editing: boolean
  onEdit: (on: boolean) => void
}) {
  const standing = unitStanding(job, unit)
  const file = fileLabel(unit.label)
  const name = unit.title || file
  const busy = actions?.busy?.jobId === job.job_id && actions.busy.index === unit.index
  const failure =
    unit.state === 'failed'
      ? unitFailure(unit.error ?? job.error, unit.error_code || job.error_code)
      : null
  const report = job.documents.find((each) => each.document_id === unit.document_id)
  const stage = unit.state === 'running' && job.state === 'running' ? jobStageLabel(job.stage) : ''
  const gone = unit.state === 'skipped'
  const read = readingCountsLabel(report?.read)

  return (
    <li className="space-y-1 py-1.5">
      <div className="flex min-h-11 flex-wrap items-center gap-x-2 gap-y-1 md:min-h-8">
        <span className="min-w-0 flex-1 basis-44">
          {unit.state === 'done' && unit.document_id ? (
            <Link
              to="/corpus/$documentId"
              params={{ documentId: unit.document_id }}
              title={name}
              className="block truncate text-small font-medium text-ink underline-offset-4 can-hover:underline can-hover:decoration-marker can-hover:decoration-2 focus-visible:underline focus-visible:decoration-marker focus-visible:decoration-2"
            >
              {name}
            </Link>
          ) : (
            <span
              title={name}
              className={`block truncate text-small ${unit.title ? 'font-medium' : 'font-mono'} ${
                gone ? 'text-ink-faint line-through' : 'text-ink'
              }`}
            >
              {name}
            </span>
          )}
          {/* A typed name replaces the file name in the row, so the file is said under it:
              it is the only thing that tells two «Договор» apart. */}
          {unit.title ? (
            <span
              className="block truncate font-mono text-caption text-ink-faint"
              title={unit.label}
            >
              {file}
            </span>
          ) : null}
        </span>
        <span className={`numeric shrink-0 text-caption ${TONE[standing.tone]}`}>
          {standing.word}
          {stage ? ` · ${stage}` : ''}
          {report ? ` · ${pageLabel(0, Math.max(0, report.pages - 1))}` : ''}
          {/* How the file was read (ADR-0094), in fainter ink than the verdict: a scan that
              went through the quick reading alone is noticed here, before it is opened. */}
          {read ? <span className="text-ink-faint"> · {read}</span> : null}
        </span>
        {actions && !editing ? (
          <span className="flex shrink-0 items-center gap-1">
            {standing.canRename ? (
              <Button variant="ghost" size="sm" onClick={() => onEdit(true)}>
                {unit.title ? 'Переименовать' : 'Назвать'}
              </Button>
            ) : null}
            {standing.canRetry ? (
              <Button
                variant="ghost"
                size="sm"
                disabled={busy}
                onClick={() => actions.retry(job.job_id, unit.index)}
              >
                {busy ? 'Запускаю…' : unit.state === 'failed' ? 'Повторить' : 'Прочитать'}
              </Button>
            ) : null}
            {standing.canSkip && unit.state === 'running' ? (
              <Button
                variant="quietDanger"
                size="sm"
                disabled={busy}
                onClick={() => actions.skip(job.job_id, unit.index)}
              >
                {busy ? 'Пропускаю…' : 'Пропустить'}
              </Button>
            ) : null}
            {standing.canSkip && unit.state === 'pending' ? (
              <CloseButton
                label={`Убрать ${name} из задания`}
                title="Убрать из задания"
                disabled={busy}
                onClick={() => actions.skip(job.job_id, unit.index)}
                className="-mr-2"
              />
            ) : null}
          </span>
        ) : null}
      </div>
      {actions && editing ? (
        <RenameForm
          initial={unit.title}
          file={file}
          saving={actions.renaming}
          onCancel={() => onEdit(false)}
          onSave={async (title) => {
            if (await actions.rename(job.job_id, unit.index, title)) onEdit(false)
          }}
        />
      ) : null}
      {failure ? (
        <div className="space-y-0.5">
          <p className="text-caption text-rust">{failure.text}</p>
          {failure.raw ? (
            <p className="break-all font-mono text-caption text-ink-faint">{failure.raw}</p>
          ) : null}
        </div>
      ) : null}
    </li>
  )
}

function RenameForm({
  initial,
  file,
  saving,
  onSave,
  onCancel,
}: {
  initial: string
  file: string
  saving: boolean
  onSave: (title: string) => void | Promise<void>
  onCancel: () => void
}) {
  const [title, setTitle] = useState(initial)
  return (
    <form
      className="flex flex-wrap items-center gap-2"
      onSubmit={(event) => {
        event.preventDefault()
        void onSave(title.trim())
      }}
      onKeyDown={(event) => {
        if (event.key === 'Escape') onCancel()
      }}
    >
      <label className="min-w-0 flex-1 basis-44">
        <span className="sr-only">Название для {file}</span>
        <input
          type="text"
          // The reader pressed «Назвать»: the field is where the next keystroke belongs.
          autoFocus
          value={title}
          maxLength={BOUNDS.maxTitleLength}
          disabled={saving}
          onChange={(event) => setTitle(event.target.value)}
          placeholder="Название (пусто — имя файла)"
          className="field max-w-md"
        />
      </label>
      <Button type="submit" variant="secondary" size="sm" disabled={saving}>
        {saving ? 'Сохраняю…' : 'Сохранить'}
      </Button>
      <Button variant="ghost" size="sm" onClick={onCancel} disabled={saving}>
        Отмена
      </Button>
    </form>
  )
}
