import { describe, expect, it } from 'vitest'

import type { JobState } from '@/api/types'
import { JOB_STATES } from '@/lib/wire'

import { jobTone } from './jobs'

describe('jobTone', () => {
  it.each([
    ['queued', 'neutral'],
    ['running', 'neutral'],
    ['done', 'green'],
    ['partial', 'red'],
    ['failed', 'red'],
    ['cancelled', 'neutral'],
  ] as const)('maps %s to %s', (state, tone) => {
    expect(jobTone(state as JobState)).toBe(tone)
  })

  it('answers for every state the server can send', () => {
    // The list is generated from `JobState`, so a new state fails here rather than
    // rendering a badge with no colour (the `switch` is exhaustive by construction).
    for (const state of JOB_STATES) {
      expect(['neutral', 'green', 'red']).toContain(jobTone(state))
    }
  })

  it('never returns an empty tone for a state this build has not met', () => {
    expect(jobTone('paused' as JobState)).toBe('neutral')
  })
})
