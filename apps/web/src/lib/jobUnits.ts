import type { components } from '@/api/schema'
import type { JobErrorCode, JobStatus } from '@/api/types'

import { JOB_FAILURE } from './format'

export type JobUnit = components['schemas']['JobUnitStatus']

/** What the reader can do with one file of a job, given where the file and the job stand. */
export type UnitStanding = {
  /** The word printed next to the file. */
  word: 'ждёт' | 'читается' | 'готов' | 'ошибка' | 'убран' | 'не прочитан'
  tone: 'quiet' | 'live' | 'good' | 'bad'
  canSkip: boolean
  canRename: boolean
  canRetry: boolean
}

/** A server from before the per-file view sends no `units`; the card then draws as before. */
export function jobUnits(job: JobStatus): readonly JobUnit[] {
  return (job as { units?: readonly JobUnit[] }).units ?? []
}

/** Files are named by hand only where a person chose them: not paths, re-reads, batches. */
function takesTitle(job: JobStatus): boolean {
  return job.kind === 'upload' || job.kind === 'sources' || job.kind === 'corpus'
}

/** Whether the per-file list replaces the plain one: a batch keeps its own document list. */
export function listsFiles(job: JobStatus): boolean {
  return job.kind !== 'batch' && job.kind !== 'reread' && jobUnits(job).length > 0
}

export function unitStanding(job: JobStatus, unit: JobUnit): UnitStanding {
  const active = job.state === 'queued' || job.state === 'running'
  const none = { canSkip: false, canRename: false, canRetry: false }
  switch (unit.state) {
    case 'done':
      return { word: 'готов', tone: 'good', ...none }
    case 'skipped':
      return { word: 'убран', tone: 'quiet', ...none }
    case 'failed':
      return { word: 'ошибка', tone: 'bad', ...none, canRetry: !active }
    case 'running':
      if (active) return { word: 'читается', tone: 'live', ...none, canSkip: true }
      return { word: 'не прочитан', tone: 'quiet', ...none, canRetry: true }
    case 'pending':
      if (active) {
        return {
          word: 'ждёт',
          tone: 'quiet',
          canSkip: true,
          canRename: takesTitle(job),
          canRetry: false,
        }
      }
      // A finished job reads nothing more: what was waiting is simply unread.
      return { word: 'не прочитан', tone: 'quiet', ...none, canRetry: true }
  }
}

/** Whether a finished job has anything a retry would read. */
export function hasUnread(job: JobStatus): boolean {
  const units = jobUnits(job)
  if (units.length === 0) return true
  return units.some((unit) => unit.state !== 'done' && unit.state !== 'skipped')
}

export type UnitFailure = {
  /** What happened and what to do, for a person holding the file. */
  text: string
  /** The pipeline's own line, when the sentence could not say more than "it failed". */
  raw: string | null
}

const KNOWN: readonly [pattern: RegExp, text: string][] = [
  [/password|encrypted/i, 'Файл защищён паролем. Снимите защиту и загрузите его снова.'],
  [
    /unsupported|not supported|media type|unknown format/i,
    'Этот формат не читается. Сохраните файл как PDF или изображение и загрузите снова.',
  ],
  [
    /no pages|is empty|empty (file|document)/i,
    'В файле нет страниц. Проверьте, что он открывается.',
  ],
  [
    /too large|too many pages|exceeds/i,
    'Файл больше, чем можно прочитать за раз. Разделите его на части и загрузите их.',
  ],
  [/not found|no such file|is gone/i, 'Файла больше нет на месте. Добавьте его заново.'],
  [/^interrupted \d+ times/i, 'Чтение несколько раз прерывалось. Нажмите «Повторить».'],
]

const ERROR_CODE_TEXT: Partial<Record<Exclude<JobErrorCode, ''>, string>> = {
  password_protected: 'Файл защищён паролем. Снимите защиту и загрузите его снова.',
  unsupported_format:
    'Этот формат не читается. Сохраните файл как PDF или изображение и загрузите снова.',
  empty_document: 'В файле нет страниц. Проверьте, что он открывается.',
  too_large: 'Файл больше, чем можно прочитать за раз. Разделите его на части и загрузите их.',
  not_found: 'Файла больше нет на месте. Добавьте его заново.',
  interrupted: 'Чтение несколько раз прерывалось. Нажмите «Повторить».',
  transient: 'Сервис распознавания не ответил. Файл в порядке — нажмите «Повторить» чуть позже.',
  permanent:
    'Файл не удалось прочитать, и повтор не поможет. Проверьте, что он открывается, и загрузите заново.',
  internal: 'Внутренняя ошибка. Нажмите «Повторить»; если повторится — сообщите администратору.',
}

/**
 * A failed file, in the words of someone who has to decide what to do with it.
 *
 * Prefers server-classified `error_code`, falling back to pattern/prefix matching when an
 * older record omits it. A Russian message written by the server is shown verbatim.
 */
export function unitFailure(
  error: string | null | undefined,
  errorCode?: JobErrorCode,
): UnitFailure {
  const line = (error ?? '').trim()
  if (/^[А-ЯЁ]/.test(line)) return { text: line, raw: null }
  if (errorCode && errorCode !== 'unknown') {
    const mapped = ERROR_CODE_TEXT[errorCode]
    if (mapped) {
      return { text: mapped, raw: errorCode === 'transient' ? null : line || null }
    }
  }
  if (!line) return { text: JOB_FAILURE, raw: null }
  const known = KNOWN.find(([pattern]) => pattern.test(line))
  if (known) return { text: known[1], raw: line }
  const kind = line.split(':', 1)[0]?.trim()
  if (kind === 'TransientError') {
    return {
      text: 'Сервис распознавания не ответил. Файл в порядке — нажмите «Повторить» чуть позже.',
      raw: null,
    }
  }
  if (kind === 'PermanentError') {
    return {
      text: 'Файл не удалось прочитать, и повтор не поможет. Проверьте, что он открывается, и загрузите заново.',
      raw: line,
    }
  }
  if (line.startsWith('internal error')) {
    return {
      text: 'Внутренняя ошибка. Нажмите «Повторить»; если повторится — сообщите администратору.',
      raw: line,
    }
  }
  return { text: JOB_FAILURE, raw: line }
}
