import { useMemo } from 'react'

import type { LiveTurn, useSession } from '@/api/queries'
import { liveCitations, withoutLivePair } from '@/lib/session'

/**
 * The dialogue as the screen reads it: the journal's pages, the turn still arriving, and
 * the questions that make the index.
 *
 * The numbering comes from the dialogue, not from the page: `questions_before` on the oldest
 * loaded page says how many questions the dialogue asked before this window, so a question
 * keeps its number whether one page is loaded or four.
 */
export function useSessionTurns({
  detail,
  live,
}: {
  detail: ReturnType<typeof useSession>
  live: LiveTurn | null
}) {
  const pages = detail.data?.pages
  const messages = useMemo(
    () => (pages ? [...pages].reverse().flatMap((page) => page.messages) : []),
    [pages],
  )
  const session = pages?.[0]?.session
  const lastSeq = messages.at(-1)?.seq
  // A stopped turn is closed by the journal. Until that record arrives the screen keeps
  // the frozen preview - the question must not vanish under the reader's hands - and once
  // it does, the dialogue is the truth and the preview would be a second copy of the turn.
  const settled = live?.phase === 'stopped' && messages.at(-1)?.attrs?.error !== undefined
  const tail = settled ? null : live
  // The live turn takes the tail's place until the next question; see `withoutLivePair`.
  const shown = useMemo(() => withoutLivePair(messages, tail), [messages, tail])
  const fromLive = useMemo(() => liveCitations(tail), [tail])
  const questionsBefore = pages?.at(-1)?.questions_before ?? 0

  const outline = useMemo(
    () =>
      shown
        .filter((message) => message.role === 'user')
        .map((message, index) => ({
          seq: message.seq,
          text: message.text,
          number: questionsBefore + index + 1,
        })),
    [shown, questionsBefore],
  )

  // The dialogue, not the open tabs: a citation that exists is one the reader can open,
  // whether or not it is open now. The live turn counts too — a dock that cannot be opened
  // until the page is reloaded would be no dock at all.
  const citationsPresent =
    shown.some((message) => message.role === 'assistant' && message.citations.length > 0) ||
    (tail?.answer?.answer?.citations.length ?? 0) > 0

  return {
    pages,
    messages,
    session,
    lastSeq,
    shown,
    live: tail,
    fromLive,
    outline,
    citationsPresent,
  }
}
