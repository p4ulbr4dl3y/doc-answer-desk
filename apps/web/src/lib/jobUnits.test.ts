import { describe, expect, it } from 'vitest'

import type { JobStatus } from '@/api/types'

import { JOB_FAILURE } from './format'
import { isRetryable } from './jobs'
import {
  type JobUnit,
  hasUnread,
  jobUnits,
  listsFiles,
  unitFailure,
  unitStanding,
} from './jobUnits'

function unit(state: JobUnit['state'], overrides: Partial<JobUnit> = {}): JobUnit {
  return { index: 0, label: 'a.pdf', title: '', state, document_id: '', attempts: 0, ...overrides }
}

function job(state: JobStatus['state'], units: JobUnit[], kind: JobStatus['kind'] = 'upload') {
  return { job_id: 'j', state, kind, units, documents: [], targets: [] } as unknown as JobStatus
}

describe('unitStanding', () => {
  it('lets a waiting file of a live job be taken back and named', () => {
    const waiting = unit('pending')
    expect(unitStanding(job('running', [waiting]), waiting)).toEqual({
      word: 'ждёт',
      tone: 'quiet',
      canSkip: true,
      canRename: true,
      canRetry: false,
    })
    expect(unitStanding(job('queued', [waiting]), waiting).canSkip).toBe(true)
  })

  it('does not offer a name where files are not named by hand', () => {
    const waiting = unit('pending')
    expect(unitStanding(job('running', [waiting], 'paths'), waiting).canRename).toBe(false)
    expect(unitStanding(job('running', [waiting], 'corpus'), waiting).canRename).toBe(true)
  })

  it('lets the file being read be skipped, not renamed', () => {
    const reading = unit('running')
    const standing = unitStanding(job('running', [reading]), reading)
    expect(standing).toMatchObject({ word: 'читается', canSkip: true, canRename: false })
  })

  it('calls a waiting file of a finished job unread and offers to read it', () => {
    const left = unit('pending')
    expect(unitStanding(job('cancelled', [left]), left)).toMatchObject({
      word: 'не прочитан',
      canSkip: false,
      canRetry: true,
    })
  })

  it('offers a retry for a failed file only once the job has finished', () => {
    const failed = unit('failed')
    expect(unitStanding(job('running', [failed]), failed).canRetry).toBe(false)
    expect(unitStanding(job('partial', [failed]), failed).canRetry).toBe(true)
  })

  it('leaves a read file and a taken-back file alone', () => {
    for (const state of ['done', 'skipped'] as const) {
      const settled = unit(state)
      expect(unitStanding(job('running', [settled]), settled)).toMatchObject({
        canSkip: false,
        canRename: false,
        canRetry: false,
      })
    }
  })
})

describe('a job and its files', () => {
  it('reads a job from an older server as one without files', () => {
    const old = { job_id: 'j', state: 'done', kind: 'upload' } as unknown as JobStatus
    expect(jobUnits(old)).toEqual([])
    expect(listsFiles(old)).toBe(false)
  })

  it('keeps the batch and re-read cards as they were', () => {
    expect(listsFiles(job('done', [unit('done')], 'batch'))).toBe(false)
    expect(listsFiles(job('done', [unit('done')], 'reread'))).toBe(false)
    expect(listsFiles(job('done', [unit('done')]))).toBe(true)
  })

  it('continues a cancelled job only while something is left to read', () => {
    expect(isRetryable(job('cancelled', [unit('done'), unit('pending')]))).toBe(true)
    expect(isRetryable(job('cancelled', [unit('done'), unit('skipped')]))).toBe(false)
    expect(hasUnread(job('cancelled', []))).toBe(true)
    expect(isRetryable(job('partial', [unit('failed')]))).toBe(true)
    expect(isRetryable(job('done', [unit('done')]))).toBe(false)
  })
})

describe('unitFailure', () => {
  it('prints a sentence the server already wrote for a person as it is', () => {
    const line = 'Файл больше не хранится на сервере. Загрузите его заново.'
    expect(unitFailure(line)).toEqual({ text: line, raw: null })
  })

  it('says a transient failure is worth retrying and hides the machinery', () => {
    const failure = unitFailure('TransientError: OCR server unreachable')
    expect(failure.text).toContain('Повторить')
    expect(failure.raw).toBeNull()
  })

  it('says a permanent failure will not be fixed by a retry and keeps the cause', () => {
    const failure = unitFailure('PermanentError: scan is corrupt')
    expect(failure.text).toContain('повтор не поможет')
    expect(failure.raw).toBe('PermanentError: scan is corrupt')
  })

  it('names the action for a cause it recognises', () => {
    expect(unitFailure('PermanentError: PDF is password protected').text).toContain('паролем')
    expect(unitFailure('PermanentError: unsupported media type').text).toContain('формат')
    expect(unitFailure('interrupted 3 times, not retrying').text).toContain('прерывалось')
  })

  it('falls back to the plain sentence with the line under it', () => {
    expect(unitFailure('Weird: thing')).toEqual({ text: JOB_FAILURE, raw: 'Weird: thing' })
    expect(unitFailure(undefined)).toEqual({ text: JOB_FAILURE, raw: null })
  })

  it('prefers structured server error codes over raw strings when provided', () => {
    expect(unitFailure('raw server message', 'password_protected')).toEqual({
      text: 'Файл защищён паролем. Снимите защиту и загрузите его снова.',
      raw: 'raw server message',
    })
    expect(unitFailure('transient glitch', 'transient')).toEqual({
      text: 'Сервис распознавания не ответил. Файл в порядке — нажмите «Повторить» чуть позже.',
      raw: null,
    })
    expect(unitFailure('InternalFailure: oops', 'internal').text).toContain('Внутренняя ошибка')
  })
})
