import type { JobState, JobStatus } from '@/api/types'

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
    default:
      // `JOB_STATES` is a closed set from the server (`lib/wire.ts`); a state added there
      // without an answer here arrives at runtime before it reaches this line, and a badge
      // with no tone is a blank where a status belongs. Say the safest true thing instead.
      return assertNever(state)
  }
}

/**
 * A state this function has no branch for is a compile error, and at runtime a neutral
 * badge rather than `undefined`: the switch above must be exhaustive by construction.
 */
function assertNever(state: never): 'neutral' {
  void state
  return 'neutral'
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

export function isRetryable(job: JobStatus): boolean {
  return job.state === 'failed' || job.state === 'partial'
}
