// @vitest-environment node
import { describe, expect, it } from 'vitest'

import type { JobStatus, JobsResponse } from '@/api/types'

import { applyJobFrame } from './jobs'

function makeJob(overrides: Partial<JobStatus> = {}): JobStatus {
  return {
    job_id: 'j-1',
    kind: 'upload',
    state: 'running',
    stage: 'ocr',
    current: '',
    processed: 0,
    total: 4,
    targets: ['a.pdf'],
    target_labels: ['a.pdf'],
    created_at: '2026-11-01T10:00:00Z',
    started_at: '2026-11-01T10:00:01Z',
    finished_at: null,
    error: null,
    error_code: '',
    failures: [],
    documents: [],
    retry_of: '',
    batch_action: '',
    batch_ids: [],
    reread_id: '',
    reread_thorough: false,
    units: [],
    ...overrides,
  }
}

describe('applyJobFrame', () => {
  it('replaces the list on a snapshot event', () => {
    const job = makeJob()
    const next = applyJobFrame(undefined, {
      event: 'snapshot',
      data: JSON.stringify({ jobs: [job] }),
    })
    expect(next.list).toEqual({ jobs: [job] })
  })

  it('inserts new jobs and updates existing jobs on state events', () => {
    const first = makeJob({ job_id: 'j-1', state: 'queued' })
    const second = makeJob({ job_id: 'j-2', state: 'running' })
    const initial: JobsResponse = { jobs: [first] }

    const inserted = applyJobFrame(initial, { event: 'state', data: JSON.stringify(second) })
    expect(inserted.list?.jobs.map((j) => j.job_id)).toEqual(['j-2', 'j-1'])
    expect(inserted.job).toEqual(second)

    const updated = applyJobFrame(inserted.list, {
      event: 'state',
      data: JSON.stringify({ ...first, state: 'done' }),
    })
    expect(updated.list?.jobs.find((j) => j.job_id === 'j-1')?.state).toBe('done')
  })

  it('patches stage and processed counts incrementally without rewriting unrelated jobs', () => {
    const current: JobsResponse = { jobs: [makeJob({ job_id: 'j-1' })] }
    const staged = applyJobFrame(current, {
      event: 'stage',
      data: JSON.stringify({ job_id: 'j-1', stage: 'embedding' }),
    })
    expect(staged.job?.stage).toBe('embedding')

    const progressed = applyJobFrame(staged.list, {
      event: 'processed',
      data: JSON.stringify({ job_id: 'j-1', processed: 3, total: 5 }),
    })
    expect(progressed.job?.processed).toBe(3)
    expect(progressed.job?.total).toBe(5)
  })
})
