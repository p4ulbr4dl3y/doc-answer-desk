import type { LiveTurn } from '@/api/queries'
import type { Citation, SessionMessage } from '@/api/types'

/**
 * While a finished turn is still on screen, the server copy of the same pair is hidden.
 *
 * The stream is invalidated into the session immediately after the last event, so the
 * refetch carries the question and the answer that `LiveAnswer` already shows. The tail is
 * matched by text, not by position: an older refetch cannot hide an unrelated pair.
 */
export function withoutLivePair(
  messages: SessionMessage[],
  live: LiveTurn | null,
): SessionMessage[] {
  if (!live || live.phase !== 'done') return messages
  const answer = messages.at(-1)
  const question = messages.at(-2)
  if (answer?.role !== 'assistant' || question?.role !== 'user') return messages
  if (question.text !== live.query) return messages
  return messages.slice(0, -2)
}

/** Every fragment a live turn showed, so its citation numbers can open the source. */
export function liveCitations(live: LiveTurn | null): Citation[] {
  if (!live) return []
  const found = live.steps.flatMap((step) => step.hits)
  return [...found, ...(live.answer?.answer.citations ?? [])]
}
