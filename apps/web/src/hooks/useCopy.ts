import { useEffect, useRef, useState } from 'react'

import { copyText } from '@/lib/clipboard'

export type CopyState = 'idle' | 'copied' | 'failed'

/** How long the tick stays, and how long a refusal stays: a failure must be readable. */
const COPIED_MS = 1600
const FAILED_MS = 3200

/**
 * One copy, one feedback.
 *
 * Three surfaces copy something - an answer, a table, a secret - and the reader must not
 * learn three timings for the same act. The state machine lives here so a rapid second
 * click cannot leave an orphan timer behind that turns the label back to "idle" while the
 * reader is still reading "Скопировано".
 */
export function useCopy(resetKey?: string): {
  state: CopyState
  copy: (text: string) => Promise<void>
} {
  const [feedback, setFeedback] = useState<{ key: string | undefined; state: CopyState }>({
    key: resetKey,
    state: 'idle',
  })
  const timer = useRef<number | undefined>(undefined)
  const generation = useRef(0)

  useEffect(() => {
    generation.current += 1
    window.clearTimeout(timer.current)
    return () => window.clearTimeout(timer.current)
  }, [resetKey])

  // A new subject reads as idle immediately; the old tick never speaks for a new cell.
  const state = feedback.key === resetKey ? feedback.state : 'idle'

  async function copy(text: string): Promise<void> {
    const ticket = generation.current
    const done = await copyText(text)
    if (ticket !== generation.current) return
    setFeedback({ key: resetKey, state: done ? 'copied' : 'failed' })
    window.clearTimeout(timer.current)
    timer.current = window.setTimeout(
      () => setFeedback({ key: resetKey, state: 'idle' }),
      done ? COPIED_MS : FAILED_MS,
    )
  }

  return { state, copy }
}
