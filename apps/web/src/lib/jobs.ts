import type { JobState, JobStatus } from '@/api/types'

import { hasUnread } from './jobUnits'

/**
 * The badge already says «идёт»; the count is the only thing a reader watching a bar
 * needs. Both live in the row, so the queue reads as a log without being opened.
 */
export function jobTone(state: JobState) {
  switch (state) {
    case 'queued':
      return 'neutral' as const
    case 'running':
      // The badge already says «идёт»; a colour would make work look like a warning.
      return 'neutral' as const
    case 'done':
      return 'green' as const
    case 'partial':
      // A partly read document is a result that needs attention, not a neutral state.
      return 'red' as const
    case 'failed':
      return 'red' as const
    case 'cancelled':
      // Cancelled is a decision, not a failure: it gets no alarm colour.
      return 'neutral' as const
  }
}

/** "ещё около 2 минут" beats a spinner: the reader knows whether to wait. */
export function etaLabel(job: JobStatus): string | null {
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

export function isRunning(job: JobStatus): boolean {
  return job.state === 'queued' || job.state === 'running'
}

/**
 * A failed or partial job has files to read again; a cancelled one has files it never got
 * to — unless every one of them was taken back, and then there is nothing to continue.
 */
export function isRetryable(job: JobStatus): boolean {
  if (job.state === 'cancelled') return hasUnread(job)
  return job.state === 'failed' || job.state === 'partial'
}
