import { describe, expect, it } from 'vitest'

import type { JobState } from '@/api/types'
import { JOB_STATES } from '@/lib/wire'

import { jobKindNote, jobTone } from './jobs'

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

describe('jobKindNote', () => {
  it('tells a re-read from the upload that shares its name, and a thorough one from both', () => {
    const reread = { kind: 'reread' as const, targets: ['Устав'] }
    expect(jobKindNote({ ...reread, reread_thorough: false })).toBe('перечитывание')
    expect(jobKindNote({ ...reread, reread_thorough: true })).toBe('точное перечитывание')
  })

  it('says a file came from the folder, and says nothing where the name already does', () => {
    expect(jobKindNote({ kind: 'sources', targets: ['a.pdf'], reread_thorough: false })).toBe(
      'из папки',
    )
    expect(jobKindNote({ kind: 'sources', targets: [], reread_thorough: false })).toBe('')
    expect(jobKindNote({ kind: 'upload', targets: ['a.pdf'], reread_thorough: false })).toBe('')
  })
})
