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
    default:
      // A state this build has not met yet: no colour is a better guess than none at all.
      return 'neutral' as const
  }
}

/**
 * What kind of work a row is, where its name alone does not say.
 *
 * A re-read is named by its document, exactly like the upload that first brought it in, so
 * the two rows were indistinguishable — and a thorough re-read, which runs many times
 * longer (ADR-0094), looked like an ordinary one that had hung. An upload from this
 * computer is the screen's default and gets no word.
 */
export function jobKindNote(job: Pick<JobStatus, 'kind' | 'reread_thorough' | 'targets'>): string {
  if (job.kind === 'reread') return job.reread_thorough ? 'точное перечитывание' : 'перечитывание'
  // «Все файлы из папки» already says it; a row named by a file does not.
  if (job.kind === 'sources' && job.targets.length > 0) return 'из папки'
  return ''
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
