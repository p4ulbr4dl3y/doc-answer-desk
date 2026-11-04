import { describe, expect, it } from 'vitest'

import type { JobState } from '@/api/types'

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
})
