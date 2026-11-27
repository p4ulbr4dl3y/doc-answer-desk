import type { JobStatus, JobsResponse } from '@/api/types'
import { getToken, subscribeToken } from '@/lib/token'

import { parseFrame } from './parse'
import type { RawEvent } from './parse'

export type JobUpdate = {
  list?: JobsResponse
  job?: JobStatus
}

function updateJobInList(
  current: JobsResponse | undefined,
  jobId: string,
  patch: (job: JobStatus) => JobStatus,
): JobUpdate {
  if (!current) return {}
  let changed: JobStatus | undefined
  const jobs = current.jobs.map((item) => {
    if (item.job_id !== jobId) return item
    changed = patch(item)
    return changed
  })
  if (!changed) return {}
  return { list: { jobs }, job: changed }
}

/** Apply one SSE frame from `/v1/jobs/stream` onto cached queue state. */
export function applyJobFrame(current: JobsResponse | undefined, frame: RawEvent): JobUpdate {
  let payload: unknown
  try {
    payload = JSON.parse(frame.data)
  } catch {
    return {}
  }
  if (!payload || typeof payload !== 'object') return {}
  switch (frame.event) {
    case 'snapshot': {
      const data = payload as Partial<JobsResponse>
      if (!Array.isArray(data.jobs)) return {}
      return { list: { jobs: data.jobs } }
    }
    case 'state': {
      const next = payload as JobStatus
      if (typeof next.job_id !== 'string') return {}
      const existing = current?.jobs ?? []
      const has = existing.some((item) => item.job_id === next.job_id)
      const jobs = has
        ? existing.map((item) => (item.job_id === next.job_id ? next : item))
        : [next, ...existing]
      return { list: { jobs }, job: next }
    }
    case 'stage': {
      const { job_id, stage } = payload as { job_id?: unknown; stage?: unknown }
      if (typeof job_id !== 'string' || typeof stage !== 'string') return {}
      return updateJobInList(current, job_id, (item) => ({ ...item, stage }))
    }
    case 'processed': {
      const { job_id, processed, total } = payload as {
        job_id?: unknown
        processed?: unknown
        total?: unknown
      }
      if (typeof job_id !== 'string' || typeof processed !== 'number') return {}
      return updateJobInList(current, job_id, (item) => ({
        ...item,
        processed,
        ...(typeof total === 'number' || total === null ? { total } : {}),
      }))
    }
    default:
      return {}
  }
}

/**
 * Open `/v1/jobs/stream` when the server responds with `text/event-stream`.
 *
 * Calls `onLive(true)` once a snapshot arrives and `onLive(false)` when closed or
 * unavailable (e.g. non-SSE mocks), allowing `useJobs` polling to act as a clean fallback.
 */
export function subscribeJobStream(
  onFrame: (frame: RawEvent) => void,
  onLive: (live: boolean) => void,
): () => void {
  const controller = new AbortController()
  let active = true
  const token = getToken()
  const unsubscribe = subscribeToken(() => {
    if (getToken() !== token) controller.abort()
  })

  async function run() {
    let response: Response
    try {
      const headers: Record<string, string> = { Accept: 'text/event-stream' }
      if (token) headers.Authorization = `Bearer ${token}`
      response = await fetch('/v1/jobs/stream', { headers, signal: controller.signal })
    } catch {
      onLive(false)
      return
    }
    const contentType = response.headers.get('content-type') ?? ''
    if (!response.ok || !contentType.includes('text/event-stream') || !response.body) {
      onLive(false)
      return
    }
    const reader = response.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    try {
      while (active) {
        const { value, done } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        while (true) {
          const match = /\r?\n\r?\n/.exec(buffer)
          if (!match) break
          const raw = buffer.slice(0, match.index)
          buffer = buffer.slice(match.index + match[0].length)
          const frame = parseFrame(raw)
          if (!frame) continue
          if (frame.event === 'snapshot') onLive(true)
          onFrame(frame)
        }
      }
      buffer += decoder.decode()
      if (active && buffer.trim()) {
        const frame = parseFrame(buffer)
        if (frame) {
          if (frame.event === 'snapshot') onLive(true)
          onFrame(frame)
        }
      }
    } catch {
      // Closed or aborted; caller keeps polling fallback if still mounted.
    } finally {
      onLive(false)
    }
  }

  void run()
  return () => {
    active = false
    unsubscribe()
    controller.abort()
  }
}
